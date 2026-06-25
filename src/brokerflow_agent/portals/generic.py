from __future__ import annotations

import re

from brokerflow_agent.contracts import DomObservation, PortalCredentials, PortalJobPayload


class GenericPortalRules:
    portal_id = "generic"
    is_generic = True

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        if not login_url:
            raise RuntimeError("Generic portal rules require portalLoginUrl in the job payload.")

        await page.goto(login_url, wait_until="commit", timeout=30_000)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except Exception:
            pass
        await page.wait_for_timeout(1_000)
        await _perform_login(page, credentials)

    async def discover_submission_form(self, page, payload: PortalJobPayload, submission_data: dict | None = None, credentials: PortalCredentials | None = None) -> dict:
        initial_url = page.url
        if await _looks_like_login_form(page):
            if not credentials or not credentials.username or not credentials.password:
                return {
                    "status": "not_found",
                    "method": "login_required_before_form_discovery",
                    "fromUrl": initial_url,
                    "url": page.url,
                    "reason": "Portal is still showing a login form and stored credentials were not available to the agent.",
                }
            login_attempt = await _perform_login(page, credentials)
            if not login_attempt.get("submitted"):
                return {
                    "status": "not_found",
                    "method": "login_before_form_discovery",
                    "fromUrl": initial_url,
                    "url": page.url,
                    "reason": login_attempt.get("reason", "Login form could not be completed with stored portal credentials."),
                }
            if await _looks_like_login_form(page):
                return {
                    "status": "not_found",
                    "method": "login_before_form_discovery",
                    "fromUrl": initial_url,
                    "url": page.url,
                    "reason": "Login was submitted but the portal still appears to be on the login page. Credentials, MFA, or portal login flow may need review.",
                }

        if await _looks_like_submission_form(page):
            return {"status": "found", "method": "current_page", "fromUrl": initial_url, "url": page.url}

        for selector in _quote_entry_selectors():
            clicked = await _click_first_available(page, [selector])
            if not clicked:
                continue
            try:
                await page.wait_for_load_state("networkidle", timeout=8_000)
            except Exception:
                pass
            await page.wait_for_timeout(1_000)
            if await _looks_like_submission_form(page):
                return {"status": "found", "method": "clicked_entry", "selector": selector, "fromUrl": initial_url, "url": page.url}

        return {
            "status": "not_found",
            "method": "generic_discovery",
            "fromUrl": initial_url,
            "url": page.url,
            "reason": "No non-login quotation/submission form or obvious quote navigation action was found.",
        }

    async def fill_submission(self, page, payload: PortalJobPayload, observation: DomObservation, submission_data: dict | None = None) -> None:
        self._last_submission_data = submission_data if isinstance(submission_data, dict) else {}
        company = (submission_data or {}).get("companyDetails") if isinstance(submission_data, dict) else {}
        contact = (submission_data or {}).get("contactDetails") if isinstance(submission_data, dict) else {}
        policy = (submission_data or {}).get("policyDetails") if isinstance(submission_data, dict) else {}
        members = (submission_data or {}).get("censusMembers") if isinstance(submission_data, dict) else []
        active_member = (submission_data or {}).get("activeMember") if isinstance(submission_data, dict) else {}
        first_member = active_member if isinstance(active_member, dict) else members[0] if isinstance(members, list) and members and isinstance(members[0], dict) else {}
        is_batch_quote = isinstance(members, list) and len(members) > 1 and not active_member

        applicant_name = str(
            (company or {}).get("companyName")
            or (contact or {}).get("fullName")
            or first_member.get("employeeName")
            or (company or {}).get("companyName")
            or ""
        )
        email = str(first_member.get("email") or (contact or {}).get("email") or (company or {}).get("email") or "")
        phone = str(first_member.get("mobileNumber") or (contact or {}).get("phone") or (company or {}).get("mobileNumber") or "")
        dob = str(first_member.get("dateOfBirth") or "")
        gender = str(first_member.get("gender") or "")
        nationality = str(first_member.get("nationality") or "")
        emirate = str(first_member.get("emiratesLocation") or first_member.get("visaIssuanceEmirate") or "Dubai")
        relationship = str(first_member.get("relationship") or "")
        coverage_type = str((policy or {}).get("coverageType") or ("Group" if is_batch_quote else first_member.get("memberType") or "Individual"))

        await _fill_by_label_or_selector(page, ["Full Name", "Applicant Name", "Customer Name", "Member Name", "Company Name"], applicant_name, _company_name_selectors())
        await _fill_by_label_or_selector(page, ["Email", "E-mail"], email, _email_selectors())
        await _fill_by_label_or_selector(page, ["Phone", "Mobile", "Mobile Number"], phone, _phone_selectors())
        await _fill_by_label_or_selector(page, ["Date of Birth", "DOB", "Birth Date"], dob, _member_dob_selectors())
        await _fill_or_select_by_label(page, ["Gender"], gender)
        await _fill_by_label_or_selector(page, ["Nationality"], nationality, [])
        await _fill_or_select_by_label(page, ["Emirate of Residence", "Visa Issuance Emirate", "Location", "Emirate"], emirate)
        await _fill_or_select_by_label(page, ["Coverage Type", "Policy Type"], coverage_type)
        await _fill_or_select_by_label(page, ["Plan Type", "Plan"], str((policy or {}).get("planType") or "Standard"))
        await _fill_by_label_or_selector(page, ["Members Covered", "No. of Members", "Number of Members"], str(max(1, len(members) if isinstance(members, list) and members else 1)), [])
        await _fill_or_select_by_label(page, ["Sum Insured", "Sum Insured (AED)", "Insured Amount"], str((policy or {}).get("sumInsured") or "500000"))
        await _fill_or_select_by_label(page, ["Pre-existing Conditions"], str((policy or {}).get("preExistingConditions") or "No"))
        await _fill_or_select_by_label(page, ["Smoker"], str((policy or {}).get("smoker") or "No"))
        await _fill_or_select_by_label(page, ["Relationship"], relationship)

        await _fill_first_available(page, _policy_start_selectors(), str((policy or {}).get("policyStartDate") or ""))
        await _fill_first_available(page, _policy_end_selectors(), str((policy or {}).get("policyEndDate") or ""))
        await _fill_first_available(page, _customer_selectors(), payload.customer_id)
        await _fill_first_available(page, _submission_selectors(), payload.submission_id)
        await _click_first_available(page, _generate_quote_selectors())
        try:
            await page.wait_for_load_state("networkidle", timeout=10_000)
        except Exception:
            pass
        await page.wait_for_timeout(1_000)

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        if not payload.document_urls:
            return
        for document_url in payload.document_urls[:5]:
            await _fill_first_available(page, _document_url_selectors(), document_url)
            await _click_first_available(page, _add_document_selectors())

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        text = ""
        try:
            text = await page.locator("body").inner_text(timeout=2_000)
        except Exception:
            pass
        premium, currency = _extract_premium(text)
        submission_data = getattr(self, "_last_submission_data", None)
        members = submission_data.get("censusMembers") if isinstance(submission_data, dict) else []
        return {
            "portalId": payload.portal_id,
            "submissionId": payload.submission_id,
            "premium": premium,
            "currency": currency,
            "quoteReference": f"GENERIC-{payload.portal_job_id}",
            "status": "quote_extracted_from_visible_page",
            "adapter": "generic",
            "quoteBatch": submission_data.get("quoteBatch") if isinstance(submission_data, dict) else payload.quote_batch,
            "quoteScope": "provider_census_batch" if isinstance(members, list) and len(members) > 1 else "provider_record",
            "memberCount": len(members) if isinstance(members, list) else 0,
            "censusSummary": _summarize_census(members if isinstance(members, list) else []),
        }

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        return {
            "portalId": self.portal_id,
            "status": "healthy",
            "credentialUsernamePresent": bool(credentials.username),
            "adapter": "generic",
        }


def generic_portal_rules_for(portal_id: str) -> GenericPortalRules:
    rules = GenericPortalRules()
    rules.portal_id = portal_id
    return rules


async def _fill_first_available(page, selectors: list[str], value: str) -> bool:
    if not value:
        return False
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_visible(timeout=600):
                await locator.fill(value, timeout=2_000)
                return True
        except Exception:
            continue
    return False


async def _fill_by_label_or_selector(page, labels: list[str], value: str, selectors: list[str]) -> bool:
    if not value:
        return False
    for label in labels:
        try:
            locator = page.get_by_label(label, exact=False).first
            if await locator.count() and await locator.is_visible(timeout=600):
                await locator.fill(value, timeout=2_000)
                return True
        except Exception:
            continue
    return await _fill_first_available(page, selectors, value)


async def _fill_or_select_by_label(page, labels: list[str], value: str) -> bool:
    if not value:
        return False
    for label in labels:
        try:
            locator = page.get_by_label(label, exact=False).first
            if not await locator.count() or not await locator.is_visible(timeout=600):
                continue
            tag_name = await locator.evaluate("node => node.tagName.toLowerCase()")
            if tag_name == "select":
                if await _select_option(locator, value):
                    return True
            else:
                await locator.fill(value, timeout=2_000)
                return True
        except Exception:
            continue
    return False


async def _select_option(locator, value: str) -> bool:
    for candidate in [value, value.title(), value.capitalize()]:
        try:
            await locator.select_option(label=candidate, timeout=1_000)
            return True
        except Exception:
            pass
        try:
            await locator.select_option(value=candidate, timeout=1_000)
            return True
        except Exception:
            pass
    return False


async def _click_first_available(page, selectors: list[str]) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_visible(timeout=600):
                await locator.click(timeout=2_000)
                return True
        except Exception:
            continue
    return False


async def _perform_login(page, credentials: PortalCredentials) -> dict:
    if not credentials.username or not credentials.password:
        return {"submitted": False, "reason": "Stored portal credentials are empty."}

    username_filled = await _fill_first_available(page, _username_selectors(), credentials.username)
    password_filled = await _fill_first_available(page, _password_selectors(), credentials.password)

    if not username_filled or not password_filled:
        return {
            "submitted": False,
            "reason": "Could not locate visible username/password inputs on the portal login page.",
            "usernameFilled": username_filled,
            "passwordFilled": password_filled,
        }

    clicked = await _click_first_available(page, _submit_selectors())
    if clicked:
        try:
            await page.wait_for_load_state("networkidle", timeout=8_000)
        except Exception:
            pass
        await page.wait_for_timeout(1_000)
    return {"submitted": clicked, "usernameFilled": username_filled, "passwordFilled": password_filled}


def _username_selectors() -> list[str]:
    return [
        "input[type='email']",
        "input[name*='name' i]",
        "input[id*='name' i]",
        "input[name*='email' i]",
        "input[id*='email' i]",
        "input[name*='user' i]",
        "input[id*='user' i]",
        "input[autocomplete='username']",
        "input[type='text']",
    ]


def _password_selectors() -> list[str]:
    return [
        "input[type='password']",
        "input[name*='password' i]",
        "input[id*='password' i]",
        "input[autocomplete='current-password']",
    ]


def _submit_selectors() -> list[str]:
    return [
        "button[type='submit']",
        "input[type='submit']",
        "button:has-text('Sign in')",
        "button:has-text('Log in')",
        "button:has-text('Login')",
        "button:has-text('Continue')",
    ]


def _customer_selectors() -> list[str]:
    return [
        "input[name*='customer' i]",
        "input[id*='customer' i]",
        "input[name*='client' i]",
        "input[id*='client' i]",
    ]


def _company_name_selectors() -> list[str]:
    return [
        "input[name*='company' i]",
        "input[id*='company' i]",
        "input[name*='business' i]",
        "input[id*='business' i]",
        "input[name*='customer' i]",
        "input[id*='customer' i]",
    ]


def _email_selectors() -> list[str]:
    return [
        "input[type='email']",
        "input[name*='email' i]",
        "input[id*='email' i]",
    ]


def _phone_selectors() -> list[str]:
    return [
        "input[type='tel']",
        "input[name*='mobile' i]",
        "input[id*='mobile' i]",
        "input[name*='phone' i]",
        "input[id*='phone' i]",
    ]


def _policy_start_selectors() -> list[str]:
    return [
        "input[name*='start' i]",
        "input[id*='start' i]",
        "input[name*='from' i]",
        "input[id*='from' i]",
    ]


def _policy_end_selectors() -> list[str]:
    return [
        "input[name*='end' i]",
        "input[id*='end' i]",
        "input[name*='expiry' i]",
        "input[id*='expiry' i]",
        "input[name*='to' i]",
        "input[id*='to' i]",
    ]


def _member_name_selectors() -> list[str]:
    return [
        "input[name*='employee' i]",
        "input[id*='employee' i]",
        "input[name*='member' i]",
        "input[id*='member' i]",
    ]


def _member_dob_selectors() -> list[str]:
    return [
        "input[name*='birth' i]",
        "input[id*='birth' i]",
        "input[name*='dob' i]",
        "input[id*='dob' i]",
    ]


def _submission_selectors() -> list[str]:
    return [
        "input[name*='submission' i]",
        "input[id*='submission' i]",
        "input[name*='reference' i]",
        "input[id*='reference' i]",
    ]


def _document_url_selectors() -> list[str]:
    return [
        "input[name*='document' i]",
        "input[id*='document' i]",
        "input[name*='attachment' i]",
        "input[id*='attachment' i]",
        "input[type='url']",
    ]


def _add_document_selectors() -> list[str]:
    return [
        "button:has-text('Add document')",
        "button:has-text('Add attachment')",
        "button:has-text('Upload')",
    ]


def _generate_quote_selectors() -> list[str]:
    return [
        "button:has-text('Generate Quotation PDF')",
        "button:has-text('Generate Quote')",
        "button:has-text('Get Quote')",
        "button:has-text('Submit')",
        "button:has-text('Proceed')",
        "input[type='submit']",
    ]


def _quote_entry_selectors() -> list[str]:
    return [
        "a:has-text('New quote')",
        "button:has-text('New quote')",
        "a:has-text('Create quote')",
        "button:has-text('Create quote')",
        "a:has-text('Get quote')",
        "button:has-text('Get quote')",
        "a:has-text('Start quote')",
        "button:has-text('Start quote')",
        "a:has-text('New submission')",
        "button:has-text('New submission')",
        "a:has-text('Create submission')",
        "button:has-text('Create submission')",
        "a:has-text('Application')",
        "button:has-text('Application')",
        "a[href*='quote' i]",
        "a[href*='submission' i]",
        "a[href*='application' i]",
    ]


async def _looks_like_submission_form(page) -> bool:
    try:
        password_count = await page.locator("input[type='password']").count()
        field_count = await page.locator("input:visible, select:visible, textarea:visible").count()
        quote_label_count = await page.locator(
            "text=/company|customer|member|employee|date of birth|nationality|quote|policy|premium|category/i"
        ).count()
        return password_count == 0 and field_count >= 3 and quote_label_count >= 1
    except Exception:
        return False


async def _looks_like_login_form(page) -> bool:
    try:
        password_count = await page.locator("input[type='password']").count()
        login_text_count = await page.locator("text=/login|log in|sign in|password/i").count()
        return password_count > 0 and login_text_count > 0
    except Exception:
        return False


def _extract_premium(text: str) -> tuple[float, str]:
    patterns = [
        r"\b(AED|USD|EUR|GBP)\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*\b(AED|USD|EUR|GBP)\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            continue
        first, second = match.groups()
        if first.isalpha():
            return float(second.replace(",", "")), first.upper()
            return float(first.replace(",", "")), second.upper()
    return 0.0, "USD"


def _summarize_census(members: list[dict]) -> dict:
    return {
        "memberCount": len(members),
        "byCategory": _count_by(members, "category"),
        "bySalaryBand": _count_by(members, "salaryBand"),
        "byNationality": _count_by(members, "nationality"),
        "byEmirate": _count_by_multi_key(members, ["emiratesLocation", "visaIssuanceEmirate"]),
        "byRelationship": _count_by(members, "relationship"),
        "byGender": _count_by(members, "gender"),
    }


def _count_by(members: list[dict], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for member in members:
        value = str(member.get(key) or "Unspecified").strip() or "Unspecified"
        counts[value] = counts.get(value, 0) + 1
    return counts


def _count_by_multi_key(members: list[dict], keys: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for member in members:
        value = "Unspecified"
        for key in keys:
            candidate = str(member.get(key) or "").strip()
            if candidate:
                value = candidate
                break
        counts[value] = counts.get(value, 0) + 1
    return counts
