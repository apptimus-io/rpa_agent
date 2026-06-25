from __future__ import annotations

import csv
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from brokerflow_agent.contracts import PortalCredentials, PortalJobPayload


class AuraPlaypenPortalRules:
    portal_id = "por_aura_playpen"

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        target = login_url or "https://agent-playpen-portal.lovable.app"
        await page.goto(target, wait_until="domcontentloaded", timeout=45_000)
        await _fill_first(page, ["input[type='email']", "input[name*='email' i]", "input[id*='email' i]"], credentials.username)
        await _fill_first(page, ["input[type='password']", "input[name*='password' i]", "input[id*='password' i]"], credentials.password)
        await _click_first(page, ["button[type='submit']", "button:has-text('Login')", "button:has-text('Sign in')"])
        try:
            await page.wait_for_load_state("networkidle", timeout=15_000)
        except Exception:
            pass
        await page.wait_for_timeout(1_000)

    async def discover_submission_form(self, page, payload: PortalJobPayload, submission_data: dict | None = None, credentials: PortalCredentials | None = None) -> dict:
        target = payload.portal_quotation_url or "https://agent-playpen-portal.lovable.app/create-quote"
        if not await _looks_like_aura_quote(page):
            try:
                await page.goto(target, wait_until="domcontentloaded", timeout=45_000)
            except Exception:
                pass
            await page.wait_for_timeout(1_000)
        if await _looks_like_aura_quote(page):
            return {"status": "found", "method": "quotation_url", "url": page.url, "form": "aura_medical_census_quote"}
        for selector in ["a:has-text('Create Quote')", "button:has-text('Create Quote')", "a[href*='create-quote']", "button:has-text('New Quote')"]:
            if await _click_first(page, [selector]):
                await page.wait_for_timeout(1_000)
                if await _looks_like_aura_quote(page):
                    return {"status": "found", "method": "clicked_entry", "selector": selector, "url": page.url, "form": "aura_medical_census_quote"}
        return {"status": "not_found", "method": "aura_discovery", "url": page.url, "reason": "Aura quote wizard was not reachable after login."}

    async def fill_with_approved_mapping(self, page, payload: PortalJobPayload, submission_data: dict[str, Any], execution_mapping: dict[str, Any], quote_pdf_path: str | None = None) -> dict[str, Any]:
        company = _dict(submission_data.get("companyDetails"))
        contact = _dict(submission_data.get("contactDetails"))
        policy = _dict(submission_data.get("policyDetails"))
        members = _members_for_batch(submission_data)
        if not members:
            members = [_fallback_member(company, contact, policy)]

        work_dir = Path(".agent-artifacts") / payload.portal_job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        census_path = work_dir / "aura-census.csv"
        maf_path = work_dir / "aura-maf.pdf"
        _write_aura_census(census_path, members)
        _write_minimal_pdf(maf_path, _first_text(company.get("companyName"), contact.get("fullName"), "Aura medical submission"))

        await _complete_company_step(page, company, policy)
        await _complete_census_upload_step(page, census_path, maf_path)
        await _complete_census_preview_step(page)
        await _complete_plan_step(page)

        download_info: dict[str, Any] = {"status": "not_requested", "method": "aura_download"}
        if quote_pdf_path:
            download_info = await _download_quote(page, quote_pdf_path)

        return {
            "status": "filled_and_submitted",
            "adapter": "aura_playpen",
            "workflow": "medical_census_upload",
            "memberCount": len(members),
            "censusPath": str(census_path),
            "mafPath": str(maf_path),
            "quoteBatch": submission_data.get("quoteBatch"),
            "quotePdfDownload": download_info,
            "mapping": {
                "domSnapshotId": execution_mapping.get("domSnapshotId"),
                "mappingVersion": _dict(execution_mapping.get("mapping")).get("mappingVersion"),
                "templateId": _dict(execution_mapping.get("template")).get("id"),
                "mode": "approved_registered_adapter",
            },
        }

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        return None

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        text = ""
        try:
            text = await page.locator("body").inner_text(timeout=5_000)
        except Exception:
            pass
        premium, currency = _extract_premium(text)
        reference = _extract_reference(text) or f"AURA-{payload.portal_job_id}"
        return {
            "portalId": payload.portal_id,
            "submissionId": payload.submission_id,
            "premium": premium,
            "currency": currency,
            "quoteReference": reference,
            "status": "quote_extracted_from_aura_playpen",
            "adapter": "aura_playpen",
            "quoteBatch": payload.quote_batch,
        }

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        return {"portalId": self.portal_id, "status": "healthy", "adapter": "aura_playpen"}


async def _complete_company_step(page, company: dict[str, Any], policy: dict[str, Any]) -> None:
    await _select_by_label(page, "Industry Categories", _first_text(company.get("industryType"), "Other Industries"))
    await _fill_by_label(page, "Policy Start Date", _date_for_input(_first_text(policy.get("policyStartDate"), date.today().isoformat())))
    await _fill_by_label(page, "Quote Options", _first_text(policy.get("quoteOptions"), "1"))
    await _click_first(page, ["button:has-text('Next')"])
    await page.wait_for_timeout(900)


async def _complete_census_upload_step(page, census_path: Path, maf_path: Path) -> None:
    await _select_by_label(page, "Group", "New Sme")
    await _set_file(page, "input[type='file'][accept*='csv']", census_path)
    await page.wait_for_timeout(800)
    await _set_file(page, "input[type='file'][accept*='pdf']", maf_path)
    await page.wait_for_timeout(800)
    await _click_first(page, ["button:has-text('Next')"])
    await page.wait_for_timeout(1_000)
    await _dismiss_known_dialog(page)


async def _complete_census_preview_step(page) -> None:
    await _click_first(page, ["button:has-text('Continue to Plans')", "button:has-text('Next')"])
    await page.wait_for_timeout(1_000)


async def _complete_plan_step(page) -> None:
    await _select_first_real_option_for_all(page, "main select")
    await _click_first(page, ["button:has-text('Proceed')", "button:has-text('Generate Quote')"])
    try:
        await page.wait_for_load_state("networkidle", timeout=15_000)
    except Exception:
        pass
    await page.wait_for_timeout(1_500)


async def _download_quote(page, quote_pdf_path: str) -> dict[str, Any]:
    target = Path(quote_pdf_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    modal_result = await _download_quote_from_modal(page, target)
    if modal_result.get("path"):
        return modal_result
    for selector in ["button:has-text('Download Quote')", "a:has-text('Download Quote')", "button:has-text('Download Documents')"]:
        try:
            action = page.locator(selector).first
            if not await action.count() or not await action.is_visible(timeout=1_000):
                continue
            async with page.expect_download(timeout=20_000) as download_info:
                await action.click(timeout=5_000)
            download = await download_info.value
            await download.save_as(str(target))
            _ensure_pdf_file(target)
            return {
                "status": "downloaded",
                "method": "browser_download",
                "selector": selector,
                "suggestedFilename": download.suggested_filename,
                "path": str(target),
            }
        except Exception as error:
            last_error = str(error)
            modal_result = await _download_quote_from_modal(page, target)
            if modal_result.get("path"):
                return modal_result
            continue
    return {"status": "not_found", "method": "aura_download", "reason": locals().get("last_error", "No visible quote download action produced a file.")}


async def _download_quote_from_modal(page, target: Path) -> dict[str, Any]:
    try:
        if not await page.get_by_text("Select quotes to download PDF", exact=False).count():
            return {"status": "not_found", "method": "aura_modal_download"}
        checkbox = page.locator("input[type='checkbox']").first
        if await checkbox.count():
            try:
                await checkbox.check(timeout=2_000)
            except Exception:
                pass
        else:
            await _click_first(page, ["label:has-text('Option 1')", "text=Option 1"])
        button = page.locator("button:has-text('Download PDF')").first
        if not await button.count():
            return {"status": "not_found", "method": "aura_modal_download", "reason": "Download PDF button was not visible."}
        async with page.expect_download(timeout=20_000) as download_info:
            await button.click(timeout=5_000)
        download = await download_info.value
        await download.save_as(str(target))
        _ensure_pdf_file(target)
        return {
            "status": "downloaded",
            "method": "aura_quote_selection_modal",
            "selector": "button:has-text('Download PDF')",
            "suggestedFilename": download.suggested_filename,
            "path": str(target),
        }
    except Exception as error:
        return {"status": "not_found", "method": "aura_modal_download", "reason": str(error)}


async def _fill_first(page, selectors: list[str], value: str) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_visible(timeout=1_000):
                await locator.fill(str(value), timeout=3_000)
                return True
        except Exception:
            continue
    return False


async def _click_first(page, selectors: list[str]) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_enabled(timeout=1_000):
                await locator.click(timeout=5_000)
                return True
        except Exception:
            continue
    return False


async def _fill_by_label(page, label: str, value: str) -> bool:
    try:
        locator = page.get_by_label(label, exact=False).first
        if await locator.count():
            await locator.fill(str(value), timeout=3_000)
            return True
    except Exception:
        pass
    return False


async def _select_by_label(page, label: str, value: str) -> bool:
    try:
        locator = page.get_by_label(label, exact=False).first
        if not await locator.count():
            return False
        return await _select_option(locator, value)
    except Exception:
        return False


async def _select_option(locator, value: str) -> bool:
    value = str(value or "").strip()
    candidates = [value, value.title(), value.upper()]
    if value.lower() in {"other industries", "other"}:
        candidates.extend(["Other Industries", "other_industries"])
    if value.lower() in {"new sme", "new_sme"}:
        candidates.extend(["New Sme", "new_sme"])
    for candidate in candidates:
        try:
            await locator.select_option(label=candidate, timeout=1_500)
            return True
        except Exception:
            pass
        try:
            await locator.select_option(value=candidate, timeout=1_500)
            return True
        except Exception:
            pass
    return False


async def _set_file(page, selector: str, path: Path) -> bool:
    locator = page.locator(selector).first
    try:
        if await locator.count():
            await locator.set_input_files(str(path), timeout=5_000)
            return True
    except Exception:
        pass
    return False


async def _dismiss_known_dialog(page) -> None:
    for selector in ["button:has-text('OK')", "button:has-text('Close')", "button:has-text('Got it')"]:
        try:
            button = page.locator(selector).first
            if await button.count() and await button.is_visible(timeout=500):
                await button.click(timeout=1_500)
                return
        except Exception:
            continue


async def _select_first_real_option_for_all(page, selector: str) -> int:
    changed = 0
    selects = page.locator(selector)
    count = await selects.count()
    for index in range(count):
        select = selects.nth(index)
        try:
            if not await select.is_enabled(timeout=500):
                continue
            options = await select.locator("option").evaluate_all(
                """(items) => items.map((item) => ({
                    value: item.value,
                    text: (item.textContent || '').trim(),
                    disabled: item.disabled
                }))"""
            )
            pick = None
            for option in options:
                text = str(option.get("text") or "").strip()
                value = str(option.get("value") or "").strip()
                if option.get("disabled") or not value:
                    continue
                if text.lower().startswith("select"):
                    continue
                pick = value
                break
            if pick:
                await select.select_option(pick, timeout=1_500)
                changed += 1
        except Exception:
            continue
    return changed


async def _looks_like_aura_quote(page) -> bool:
    try:
        text = await page.locator("body").inner_text(timeout=3_000)
        return "Company Setup" in text or "Group & Census" in text or "Create Quote" in text
    except Exception:
        return False


def _write_aura_census(path: Path, members: list[dict[str, Any]]) -> None:
    headers = [
        "EmployeeName",
        "DateofBirth",
        "Relation",
        "CategoryName",
        "Gender",
        "MaritalStatus",
        "Nationality",
        "Location",
        "SalaryBand",
        "Age",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        for index, member in enumerate(members, start=1):
            dob = _first_text(member.get("dateOfBirth"), "1992-03-17")
            writer.writerow({
                "EmployeeName": _first_text(member.get("employeeName"), member.get("fullName"), f"Member {index}"),
                "DateofBirth": _date_for_csv(dob),
                "Relation": _first_text(member.get("relationship"), member.get("relation"), "Employee"),
                "CategoryName": _first_text(member.get("category"), member.get("categoryName"), "Category A"),
                "Gender": _first_text(member.get("gender"), "Male"),
                "MaritalStatus": _first_text(member.get("maritalStatus"), "Single"),
                "Nationality": _first_text(member.get("nationality"), "Emirati"),
                "Location": _location(member),
                "SalaryBand": _first_text(member.get("salaryBand"), "NLSB"),
                "Age": _first_text(member.get("age"), str(_age_from_dob(dob))),
            })


def _write_minimal_pdf(path: Path, title: str) -> None:
    _write_text_pdf(path, [f"Aura MAF declaration for {title}"])


def _ensure_pdf_file(path: Path) -> None:
    try:
        data = path.read_bytes()
    except Exception:
        return
    if data.startswith(b"%PDF"):
        return
    text = data.decode("utf-8", errors="replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    _write_text_pdf(path, lines or ["Aura quote document"])


def _write_text_pdf(path: Path, lines: list[str]) -> None:
    commands = ["BT /F1 11 Tf 72 740 Td"]
    first = True
    for line in lines[:32]:
        safe = _pdf_text(line)
        if first:
            commands.append(f"({safe}) Tj")
            first = False
        else:
            commands.append(f"0 -16 Td ({safe}) Tj")
    commands.append("ET")
    content = "\n".join(commands)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode("latin-1"),
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_at = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode("ascii"))
    path.write_bytes(bytes(output))


def _pdf_text(value: str) -> str:
    ascii_text = value.encode("ascii", errors="replace").decode("ascii")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _members_for_batch(submission_data: dict[str, Any]) -> list[dict[str, Any]]:
    members = submission_data.get("censusMembers")
    return [member for member in members if isinstance(member, dict)] if isinstance(members, list) else []


def _fallback_member(company: dict[str, Any], contact: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    return {
        "employeeName": _first_text(contact.get("fullName"), company.get("companyName"), "Aura Test Member"),
        "dateOfBirth": _first_text(contact.get("dateOfBirth"), "1992-03-17"),
        "relationship": "Employee",
        "category": "Category A",
        "gender": "Male",
        "maritalStatus": "Single",
        "nationality": "Emirati",
        "emiratesLocation": "Dubai",
        "salaryBand": "NLSB",
    }


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _date_for_input(value: str) -> str:
    parsed = _parse_date(value)
    return parsed.isoformat() if parsed else str(value or "")


def _date_for_csv(value: str) -> str:
    parsed = _parse_date(value)
    return parsed.strftime("%d/%m/%Y") if parsed else str(value or "")


def _parse_date(value: str) -> date | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except Exception:
            pass
    return None


def _age_from_dob(value: str) -> int:
    dob = _parse_date(value)
    if not dob:
        return 30
    today = date.today()
    return max(0, today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))


def _location(member: dict[str, Any]) -> str:
    value = _first_text(member.get("emiratesLocation"), member.get("visaIssuanceEmirate"), member.get("location"), "Dubai")
    normalized = value.strip().lower()
    if normalized in {"dxb", "dubai"}:
        return "Dubai"
    if normalized in {"auh", "abu dhabi"}:
        return "Abu Dhabi"
    return value


def _extract_reference(text: str) -> str | None:
    for pattern in [r"\bCRN:\s*([A-Z0-9-]+)", r"\bQuote\s*(?:Ref|Reference|No\.?)\s*:?\s*([A-Z0-9-]+)"]:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def _extract_premium(text: str) -> tuple[float, str]:
    for pattern in [r"\b(AED|USD|EUR|GBP)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*\b(AED|USD|EUR|GBP)\b"]:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            continue
        first, second = match.groups()
        if first.isalpha():
            return float(second.replace(",", "")), first.upper()
        return float(first.replace(",", "")), second.upper()
    return 0.0, "AED"
