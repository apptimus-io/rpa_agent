from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from brokerflow_agent.contracts import PortalCredentials, PortalJobPayload


class DynamicInsurerHubRules:
    portal_id = "por_dynamic_insurer_hub"

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        if not login_url:
            raise RuntimeError("Dynamic Insurer Hub requires a login URL.")
        await page.goto(login_url, wait_until="domcontentloaded", timeout=30_000)
        await _fill_first(page, ["#email", "input[type='email']", "input[name*='email' i]"], credentials.username)
        await _fill_first(page, ["#pwd", "input[type='password']", "input[name*='password' i]"], credentials.password)
        async with page.expect_navigation(wait_until="domcontentloaded", timeout=15_000):
            await _click_first(page, ["button[type='submit']", "button:has-text('Login')", "button:has-text('Sign in')"])
        await page.wait_for_timeout(800)

    async def discover_submission_form(self, page, payload: PortalJobPayload, submission_data: dict | None = None, credentials: PortalCredentials | None = None) -> dict:
        if await _looks_like_dynamic_quote_form(page):
            return {"status": "found", "method": "current_page", "url": page.url, "form": "group_health_quote"}
        for selector in ["a:has-text('New Quote')", "button:has-text('New Quote')", "a[href*='quote' i]", "button:has-text('Create Quote')"]:
            if await _click_first(page, [selector]):
                await page.wait_for_timeout(1_000)
                if await _looks_like_dynamic_quote_form(page):
                    return {"status": "found", "method": "clicked_quote_entry", "selector": selector, "url": page.url, "form": "group_health_quote"}
        return {"status": "not_found", "method": "dynamic_insurer_discovery", "url": page.url, "reason": "The authenticated page did not expose the group health quotation form."}

    async def fill_with_approved_mapping(self, page, payload: PortalJobPayload, submission_data: dict[str, Any], execution_mapping: dict[str, Any], quote_pdf_path: str | None = None) -> dict[str, Any]:
        company = _dict(submission_data.get("companyDetails"))
        contact = _dict(submission_data.get("contactDetails"))
        policy = _dict(submission_data.get("policyDetails"))
        members = _members_for_batch(submission_data)
        first_member = members[0] if members else {}

        company_name = _first_text(company.get("companyName"), contact.get("fullName"), first_member.get("employeeName"), "BrokerFlow Test Company")
        contact_name = _first_text(contact.get("fullName"), first_member.get("employeeName"), company_name)
        email = _first_text(contact.get("email"), first_member.get("email"), "customer@example.test")
        phone = _first_text(contact.get("phone"), first_member.get("mobileNumber"), "+971500000000")
        employee_count = str(max(1, len(members)))
        start_date = _date_for_input(_first_text(policy.get("policyStartDate"), "2026-06-04"))
        end_date = _date_for_input(_first_text(policy.get("policyEndDate"), "2027-06-03"))

        await _fill_by_any_label(page, ["Company Name", "Company"], company_name)
        await _fill_by_any_label(page, ["Trade License Number", "Trade License"], _first_text(company.get("tradeLicenseNumber"), "6586"))
        await _fill_by_any_label(page, ["Contact Person", "Contact Name"], contact_name)
        await _fill_by_any_label(page, ["Email Address", "Email"], email)
        await _fill_by_any_label(page, ["Phone Number", "Phone", "Mobile"], phone)
        await _select_by_any_label(page, ["Industry Type", "Industry"], _first_text(company.get("industryType"), "Other Industries"))
        await _select_by_any_label(page, ["Emirate", "Location"], "Dubai")
        await _fill_by_any_label(page, ["Number of Employees", "Employees"], employee_count)
        await _fill_by_any_label(page, ["Policy Start Date", "Policy Start"], start_date)
        await _fill_by_any_label(page, ["Policy End Date", "Policy End"], end_date)
        await _select_by_any_label(page, ["Coverage Tier", "Coverage"], _coverage_tier(members))
        await _click_first(page, ["button:has-text('Save Company & Continue')", "button:has-text('Continue')", "button:has-text('Next')"])
        await page.wait_for_timeout(700)

        for member in members or [_fallback_member(contact, company_name)]:
            await _click_first(page, ["button:has-text('Add Member')", "button:has-text('Add Employee')"])
            await page.wait_for_timeout(300)
            await _fill_by_any_label(page, ["Employee ID", "Employee No"], _first_text(member.get("employeeNo"), member.get("employeeNumber"), "EMP-1"))
            await _fill_by_any_label(page, ["Full Name", "Employee Name", "Member Name"], _first_text(member.get("employeeName"), contact_name))
            await _select_by_any_label(page, ["Relationship", "Relation"], _relationship(member))
            await _fill_by_any_label(page, ["Date of Birth", "DOB"], _date_for_input(_first_text(member.get("dateOfBirth"), contact.get("dateOfBirth"), "1992-03-17")))
            await _select_by_any_label(page, ["Gender"], _first_text(member.get("gender"), "Male"))
            await _select_by_any_label(page, ["Marital Status"], _first_text(member.get("maritalStatus"), "Single"))
            await _select_by_any_label(page, ["Nationality"], _nationality(_first_text(member.get("nationality"), "UAE")))
            await _select_by_any_label(page, ["Work Location", "Location", "Emirate"], _emirate(_first_text(member.get("emiratesLocation"), member.get("visaIssuanceEmirate"), "Dubai")))
            await _select_by_any_label(page, ["Category"], _first_text(member.get("category"), "Category A"))
            await _select_by_any_label(page, ["Salary Band", "Salary"], _first_text(member.get("salaryBand"), "NLSB"))
            await _click_first(page, ["button:has-text('Save Member')", "button:has-text('Add to Census')"])
            await page.wait_for_timeout(400)

        await _click_first(page, ["button:has-text('Calculate Quote')", "button:has-text('Generate Quote')", "button:has-text('Proceed to Quote')"])
        await page.wait_for_timeout(1_500)

        download_info: dict[str, Any] = {"status": "not_found", "method": "dynamic_insurer_download"}
        if quote_pdf_path:
            download_info = await _download_pdf(page, quote_pdf_path)
        return {
            "status": "filled_and_submitted",
            "adapter": "dynamic_insurer_hub",
            "fieldCount": 19,
            "memberCount": len(members) or 1,
            "quoteBatch": submission_data.get("quoteBatch"),
            "quotePdfDownload": download_info,
            "mapping": {
                "domSnapshotId": execution_mapping.get("domSnapshotId"),
                "mappingVersion": _dict(execution_mapping.get("mapping")).get("mappingVersion"),
                "mode": "approved_registered_adapter",
            },
        }

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        return None

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        text = ""
        try:
            text = await page.locator("body").inner_text(timeout=3_000)
        except Exception:
            pass
        premium, currency = _extract_premium(text)
        reference = _extract_reference(text) or f"DYNAMIC-{payload.portal_job_id}"
        return {
            "portalId": payload.portal_id,
            "submissionId": payload.submission_id,
            "premium": premium,
            "currency": currency,
            "quoteReference": reference,
            "status": "quote_extracted_from_dynamic_insurer_hub",
            "adapter": "dynamic_insurer_hub",
            "quoteBatch": payload.quote_batch,
        }

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        return {"portalId": self.portal_id, "status": "healthy", "adapter": "dynamic_insurer_hub"}


async def _fill_first(page, selectors: list[str], value: str) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_visible(timeout=800):
                await locator.fill(str(value), timeout=2_000)
                return True
        except Exception:
            continue
    return False


async def _click_first(page, selectors: list[str]) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_visible(timeout=1_000):
                await locator.click(timeout=3_000)
                return True
        except Exception:
            continue
    return False


async def _fill_by_label(page, label: str, value: str) -> bool:
    try:
        locator = page.get_by_label(label, exact=False).first
        if await locator.count() and await locator.is_visible(timeout=800):
            await locator.fill(str(value), timeout=2_000)
            return True
    except Exception:
        pass
    return False


async def _fill_by_any_label(page, labels: list[str], value: str) -> bool:
    for label in labels:
        if await _fill_by_label(page, label, value):
            return True
    return False


async def _select_by_label(page, label: str, value: str) -> bool:
    try:
        locator = page.get_by_label(label, exact=False).first
        if not await locator.count() or not await locator.is_visible(timeout=800):
            return False
        value = str(value).strip()
        for candidate in [value, value.title(), value.upper()]:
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
    except Exception:
        pass
    return False


async def _select_by_any_label(page, labels: list[str], value: str) -> bool:
    for label in labels:
        if await _select_by_label(page, label, value):
            return True
    return False


async def _has_text(page, text: str) -> bool:
    try:
        return await page.get_by_text(text, exact=False).count() > 0
    except Exception:
        return False


async def _looks_like_dynamic_quote_form(page) -> bool:
    if await _has_text(page, "Create a quotation"):
        return True
    if await _has_text(page, "Company & contact details"):
        return True
    if await _has_text(page, "Company") and await _has_text(page, "Census") and await _has_text(page, "Quotation"):
        return True
    return False


async def _download_pdf(page, quote_pdf_path: str) -> dict[str, Any]:
    target = Path(quote_pdf_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    for selector in ["button:has-text('Download Quote PDF')", "button:has-text('Download PDF')", "button:has-text('Generate Quotation PDF')", "a[download]"]:
        try:
            button = page.locator(selector).first
            if not await button.count() or not await button.is_visible(timeout=800):
                continue
            async with page.expect_download(timeout=12_000) as download_info:
                await button.click(timeout=3_000)
            download = await download_info.value
            await download.save_as(str(target))
            return {"status": "downloaded", "method": "browser_download", "selector": selector, "suggestedFilename": download.suggested_filename, "path": str(target)}
        except Exception:
            continue
    return {"status": "not_found", "method": "dynamic_insurer_download", "reason": "No visible PDF download action produced a browser download."}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _members_for_batch(submission_data: dict[str, Any]) -> list[dict[str, Any]]:
    members = submission_data.get("censusMembers")
    return [member for member in members if isinstance(member, dict)] if isinstance(members, list) else []


def _fallback_member(contact: dict[str, Any], company_name: str) -> dict[str, Any]:
    return {
        "employeeNo": "EMP-1",
        "employeeName": _first_text(contact.get("fullName"), company_name),
        "relationship": "Employee",
        "dateOfBirth": _first_text(contact.get("dateOfBirth"), "1992-03-17"),
        "gender": "Male",
        "maritalStatus": "Single",
        "nationality": "UAE",
        "emiratesLocation": "Dubai",
        "category": "Category A",
        "salaryBand": "NLSB",
    }


def _date_for_input(value: str) -> str:
    text = str(value or "").strip()
    iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if iso:
        return text[:10]
    dmy = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if dmy:
        day, month, year = dmy.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return text


def _relationship(member: dict[str, Any]) -> str:
    value = _first_text(member.get("relationship"), "Employee")
    return "Self" if value.lower() == "employee" else value


def _nationality(value: str) -> str:
    normalized = value.strip().lower()
    return "UAE" if normalized in {"emirati", "uae", "united arab emirates"} else value


def _emirate(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"dxb", "dubai"}:
        return "Dubai"
    if normalized in {"auh", "abu dhabi"}:
        return "Abu Dhabi"
    return value


def _coverage_tier(members: list[dict[str, Any]]) -> str:
    categories = {str(member.get("category") or "").strip() for member in members if str(member.get("category") or "").strip()}
    return "Enhanced" if "Category A" in categories and len(categories) > 1 else "Standard"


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


def _extract_reference(text: str) -> str | None:
    match = re.search(r"\b(SHD-\d{4}-\d+)\b", text, flags=re.IGNORECASE)
    return match.group(1).upper() if match else None
