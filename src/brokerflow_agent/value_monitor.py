from __future__ import annotations

from typing import Any


IGNORED_OPTION_TEXTS = {"", "select", "select...", "please select", "choose", "choose...", "--"}


async def check_select_value_drift(page, execution_mapping: dict[str, Any]) -> list[dict[str, Any]]:
    mapping_row = execution_mapping.get("mapping") if isinstance(execution_mapping, dict) else None
    mappings = mapping_row.get("mappings") if isinstance(mapping_row, dict) else None
    fields = mappings.get("fields") if isinstance(mappings, dict) else None
    if not isinstance(fields, list):
        return []

    drift: list[dict[str, Any]] = []
    for field in fields:
        if not isinstance(field, dict) or field.get("type") != "select":
            continue
        value_map = field.get("valueMap")
        if not isinstance(value_map, dict) or not value_map:
            continue

        selector = _first_selector(field.get("selectors"))
        if not selector:
            drift.append(_drift(field, None, [], ["approved selector missing"], []))
            continue

        locator = _locator_for(page, selector)
        try:
            if await locator.count() < 1:
                drift.append(_drift(field, selector, [], ["approved selector not found"], []))
                continue
            first = locator.first
            if await _is_native_select(first):
                options = await first.evaluate(
                    """el => Array.from(el.options || []).map(option => ({
                        value: String(option.value || '').trim(),
                        text: String(option.textContent || '').trim()
                    }))"""
                )
            else:
                options = await _custom_dropdown_options(page, first, field)
        except Exception as error:
            drift.append(_drift(field, selector, [], [str(error)[:200]], []))
            continue

        live_texts = {_clean_option(option.get("text")) for option in options if isinstance(option, dict)}
        live_values = {_clean_option(option.get("value")) for option in options if isinstance(option, dict)}
        live = {item for item in live_texts.union(live_values) if item.lower() not in IGNORED_OPTION_TEXTS}
        approved = {_clean_option(value) for value in value_map.values() if value is not None}
        approved = {item for item in approved if item.lower() not in IGNORED_OPTION_TEXTS}

        missing = sorted(approved - live)
        new_values = sorted(live - approved)
        if missing or new_values:
            drift.append(_drift(field, selector, sorted(live), missing, new_values))

    return drift


def _first_selector(selectors: Any) -> dict[str, Any] | None:
    if not isinstance(selectors, list):
        return None
    candidates = [selector for selector in selectors if isinstance(selector, dict) and selector.get("value")]
    if not candidates:
        return None
    return sorted(candidates, key=lambda selector: int(selector.get("priority") or 10))[0]


def _locator_for(page, selector: dict[str, Any]):
    strategy = str(selector.get("strategy") or "css")
    value = str(selector.get("value") or "")
    if strategy == "role":
        role, _, name = value.partition(":")
        return page.get_by_role(role or "textbox", name=name or None)
    if strategy == "label":
        return page.get_by_label(value, exact=True)
    return page.locator(value)


def _clean_option(value: Any) -> str:
    return str(value or "").replace("\u00a0", " ").strip()


async def _is_native_select(locator) -> bool:
    try:
        return bool(await locator.evaluate("el => el instanceof HTMLSelectElement"))
    except Exception:
        return False


async def _custom_dropdown_options(page, locator, field: dict[str, Any]) -> list[dict[str, str]]:
    await locator.click(timeout=2_000)
    await page.wait_for_timeout(250)
    collected: list[dict[str, str]] = []
    for selector in _custom_option_selectors(field):
        option_locator = page.locator(selector)
        try:
            count = min(await option_locator.count(), 150)
            for index in range(count):
                option = option_locator.nth(index)
                if not await option.is_visible(timeout=300):
                    continue
                text = _clean_option(await option.inner_text(timeout=500))
                value = _clean_option(await option.get_attribute("data-value") or await option.get_attribute("value") or text)
                if text or value:
                    collected.append({"text": text, "value": value})
        except Exception:
            continue
        if collected:
            break
    await page.keyboard.press("Escape")
    return collected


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


def _drift(field: dict[str, Any], selector: dict[str, Any] | None, live_values: list[str], missing: list[str], new_values: list[str]) -> dict[str, Any]:
    value_map = field.get("valueMap") if isinstance(field.get("valueMap"), dict) else {}
    return {
        "normalizedTarget": field.get("target"),
        "selector": selector,
        "approvedValueMap": value_map,
        "approvedPortalValues": sorted(str(value) for value in value_map.values()),
        "liveValues": live_values,
        "missingFromPortal": missing,
        "newOnPortal": new_values,
        "requiresHumanReview": True,
    }
