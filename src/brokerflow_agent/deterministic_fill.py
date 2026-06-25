from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class DeterministicFillError(RuntimeError):
    pass


@dataclass
class FieldResult:
    target: str
    selector: dict[str, Any]
    status: str
    value_source: str


async def fill_with_published_mapping(page, submission_data: dict[str, Any] | None, execution_mapping: dict[str, Any], quote_pdf_path: str | None = None) -> dict[str, Any]:
    mapping_row = execution_mapping.get("mapping") if isinstance(execution_mapping, dict) else None
    mappings = mapping_row.get("mappings") if isinstance(mapping_row, dict) else None
    if not isinstance(mappings, dict):
        raise DeterministicFillError("Published execution mapping payload is missing mappings.")

    fields = mappings.get("fields")
    submit = mappings.get("submit")
    if not isinstance(fields, list) or not isinstance(submit, dict):
        raise DeterministicFillError("Published mapping requires fields[] and submit mapping.")

    results: list[FieldResult] = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        target = str(field.get("target") or "")
        required = bool(field.get("required"))
        value = _read_value(submission_data or {}, target)
        if value in (None, ""):
            if required:
                raise DeterministicFillError(f"Required mapped value is missing: {target}")
            continue
        locator, selector = await _resolve_locator(page, field.get("selectors"))
        if locator is None or selector is None:
            if required:
                raise DeterministicFillError(f"No approved selector resolved for required field: {target}")
            continue
        text_value = _mapped_select_value(value, field) if str(field.get("type") or "text") == "select" else _transform_value(value, field.get("transform"))
        await _fill_locator(page, locator, str(field.get("type") or "text"), text_value, field)
        if not await _verify_locator(locator, str(field.get("type") or "text"), text_value, field.get("verification")):
            raise DeterministicFillError(f"Verification failed for mapped field: {target}")
        results.append(FieldResult(target=target, selector=selector, status="verified", value_source=target))

    required_targets = [str(field.get("target") or "") for field in fields if isinstance(field, dict) and field.get("required")]
    verified_targets = {result.target for result in results}
    missing_verified = [target for target in required_targets if target not in verified_targets]
    if missing_verified:
        raise DeterministicFillError(f"Required mapped fields were not verified: {', '.join(missing_verified)}")

    submit_locator, submit_selector = await _resolve_locator(page, submit.get("selectors"))
    if submit_locator is None or submit_selector is None:
        raise DeterministicFillError("Approved submit/generate quote selector could not be resolved.")
    pdf_download = await _click_submit_and_capture_download(page, submit_locator, quote_pdf_path)
    try:
        await page.wait_for_load_state("networkidle", timeout=10_000)
    except Exception:
        pass
    await page.wait_for_timeout(1_000)

    return {
        "filled": [result.__dict__ for result in results],
        "submitSelector": submit_selector,
        "mappingVersion": mapping_row.get("mappingVersion") if isinstance(mapping_row, dict) else None,
        "quotePdfDownload": pdf_download,
    }


async def _click_submit_and_capture_download(page, submit_locator, quote_pdf_path: str | None) -> dict[str, Any]:
    if not quote_pdf_path:
        await submit_locator.click(timeout=3_000)
        return {"status": "not_configured", "method": "submit_click"}
    try:
        async with page.expect_download(timeout=10_000) as download_info:
            await submit_locator.click(timeout=3_000)
        download = await download_info.value
        await download.save_as(quote_pdf_path)
        return {
            "status": "downloaded",
            "method": "submit_download",
            "suggestedFilename": download.suggested_filename,
            "path": quote_pdf_path,
        }
    except Exception as error:
        return {
            "status": "not_found",
            "method": "submit_download",
            "reason": str(error)[:300],
        }


async def _resolve_locator(page, selectors: Any):
    if not isinstance(selectors, list):
        return None, None
    ordered = sorted([item for item in selectors if isinstance(item, dict)], key=lambda item: int(item.get("priority") or 10))
    for selector in ordered:
        strategy = selector.get("strategy")
        value = str(selector.get("value") or "")
        if not value:
            continue
        locator = _locator_for(page, str(strategy), value)
        try:
            if await locator.count() == 1 and await locator.first.is_visible(timeout=800):
                return locator.first, selector
        except Exception:
            continue
    return None, None


def _locator_for(page, strategy: str, value: str):
    if strategy == "role":
        role, _, name = value.partition(":")
        return page.get_by_role(role or "textbox", name=name or None)
    if strategy == "label":
        return page.get_by_label(value, exact=True)
    return page.locator(value)


async def _fill_locator(page, locator, field_type: str, value: str, field: dict[str, Any]) -> None:
    if field_type == "select":
        if await _is_native_select(locator):
            try:
                await locator.select_option(label=value, timeout=2_000)
                return
            except Exception:
                await locator.select_option(value=value, timeout=2_000)
                return
        await _fill_custom_dropdown(page, locator, value, field)
        return
    if field_type == "checkbox":
        desired = value.lower() in {"true", "yes", "1", "on"}
        checked = await locator.is_checked(timeout=1_000)
        if checked != desired:
            await locator.click(timeout=2_000)
        return
    await locator.fill(value, timeout=3_000)


async def _verify_locator(locator, field_type: str, expected: str, verification: Any) -> bool:
    rule = verification.get("rule") if isinstance(verification, dict) else "value_equals"
    try:
        if rule == "exists":
            return await locator.count() == 1
        if field_type == "checkbox":
            return bool(await locator.is_checked(timeout=1_000)) == (expected.lower() in {"true", "yes", "1", "on"})
        if field_type == "select":
            if not await _is_native_select(locator):
                visible = await locator.inner_text(timeout=1_000)
                return _normalize_text(expected) in _normalize_text(visible)
            if rule != "selected_label_equals":
                value = await locator.input_value(timeout=1_000)
                return str(value).strip() == expected.strip()
            selected = await locator.evaluate(
                """el => {
                    const option = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
                    return { value: String(el.value || '').trim(), text: String(option?.textContent || '').trim() };
                }"""
            )
            return str(selected.get("value", "")).strip() == expected.strip() or str(selected.get("text", "")).strip() == expected.strip()
        value = await locator.input_value(timeout=1_000)
        return str(value).strip() == expected.strip()
    except Exception:
        return False


def _read_value(data: dict[str, Any], target: str) -> Any:
    alias_target = _normalize_target_alias(target)
    if target == "census.memberCount":
        members = data.get("censusMembers")
        return len(members) if isinstance(members, list) else 0
    if target == "census.location":
        batch = data.get("quoteBatch")
        if isinstance(batch, dict):
            return batch.get("locationValue") or batch.get("label")
        members = data.get("censusMembers")
        if isinstance(members, list) and members and isinstance(members[0], dict):
            return members[0].get("emiratesLocation") or members[0].get("visaIssuanceEmirate")
    if target.startswith("census."):
        member = data.get("activeMember")
        if not isinstance(member, dict):
            members = data.get("censusMembers")
            member = members[0] if isinstance(members, list) and members and isinstance(members[0], dict) else None
        if isinstance(member, dict):
            member_key = target.split(".", 1)[1]
            aliases = {
                "nationality": ["nationality"],
                "gender": ["gender"],
                "category": ["category", "categoryName"],
                "salaryBand": ["salaryBand"],
                "relationship": ["relationship", "relation"],
                "dateOfBirth": ["dateOfBirth", "dob"],
                "employeeName": ["employeeName", "memberName", "name"],
                "emiratesLocation": ["emiratesLocation", "visaIssuanceEmirate", "location"],
            }
            for key in aliases.get(member_key, [member_key]):
                value = member.get(key)
                if value not in (None, ""):
                    return value
    current: Any = data
    for part in alias_target.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _normalize_target_alias(target: str) -> str:
    if target.startswith("company."):
        return "companyDetails." + target.split(".", 1)[1]
    if target.startswith("contact."):
        return "contactDetails." + target.split(".", 1)[1]
    if target.startswith("policy."):
        return "policyDetails." + target.split(".", 1)[1]
    return target


def _transform_value(value: Any, transform: Any) -> str:
    if not isinstance(transform, dict):
        return str(value)
    if transform.get("dateFormat") == "dd/mm/yyyy" and isinstance(value, str) and "-" in value:
        parts = value.split("-")
        if len(parts) == 3:
            return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return str(value)


def _mapped_select_value(value: Any, field: dict[str, Any]) -> str:
    raw = str(value)
    value_map = field.get("valueMap")
    if isinstance(value_map, dict):
        mapped = value_map.get(raw)
        if mapped not in (None, ""):
            return str(mapped)
    return _transform_value(value, field.get("transform"))


async def _is_native_select(locator) -> bool:
    try:
        return bool(await locator.evaluate("el => el instanceof HTMLSelectElement"))
    except Exception:
        return False


async def _fill_custom_dropdown(page, locator, value: str, field: dict[str, Any]) -> None:
    await locator.click(timeout=3_000)
    await page.wait_for_timeout(250)
    option = await _resolve_custom_option(page, value, field)
    if option is None:
        await page.keyboard.press("Escape")
        raise DeterministicFillError(f"Approved custom dropdown opened, but option was not found: {value}")
    await option.click(timeout=3_000)


async def _resolve_custom_option(page, value: str, field: dict[str, Any]):
    expected = _normalize_text(value)
    for selector in _custom_option_selectors(field):
        locator = page.locator(selector)
        try:
            count = min(await locator.count(), 100)
            for index in range(count):
                option = locator.nth(index)
                if not await option.is_visible(timeout=400):
                    continue
                text = _normalize_text(await option.inner_text(timeout=800))
                attr_value = _normalize_text(await option.get_attribute("data-value") or await option.get_attribute("value") or "")
                if text == expected or attr_value == expected:
                    return option
            for index in range(count):
                option = locator.nth(index)
                if not await option.is_visible(timeout=400):
                    continue
                text = _normalize_text(await option.inner_text(timeout=800))
                if expected and expected in text:
                    return option
        except Exception:
            continue
    return None


def _custom_option_selectors(field: dict[str, Any]) -> list[str]:
    transform = field.get("transform") if isinstance(field.get("transform"), dict) else {}
    configured = transform.get("optionSelectors") or transform.get("optionSelector")
    selectors: list[str] = []
    if isinstance(configured, list):
        selectors.extend(str(item) for item in configured if item)
    elif isinstance(configured, str) and configured:
        selectors.append(configured)
    selectors.extend([
        "[role='option']",
        "[role='menuitem']",
        "[data-radix-select-item]",
        "[data-headlessui-state]",
        ".select__option",
        ".dropdown-item",
        "[data-value]",
    ])
    return list(dict.fromkeys(selectors))


def _normalize_text(value: Any) -> str:
    return " ".join(str(value or "").replace("\u00a0", " ").strip().lower().split())
