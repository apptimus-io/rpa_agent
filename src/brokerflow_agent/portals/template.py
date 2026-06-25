from __future__ import annotations

from brokerflow_agent.contracts import DomObservation, PortalCredentials, PortalJobPayload


class NewPortalTemplate:
    portal_id = "replace_with_portal_id"

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        await page.goto("https://replace-with-portal-login.example.test")
        await page.get_by_label("Username").fill(credentials.username)
        await page.get_by_label("Password").fill(credentials.password)
        await page.get_by_role("button", name="Sign in").click()

    async def fill_submission(self, page, payload: PortalJobPayload, observation: DomObservation, submission_data: dict | None = None) -> None:
        await page.get_by_label("Customer reference").fill(payload.customer_id)
        await page.get_by_label("Submission reference").fill(payload.submission_id)

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        for document_url in payload.document_urls:
            await page.get_by_label("Attachment URL").fill(document_url)
            await page.get_by_role("button", name="Add attachment").click()

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        return {
            "portalId": payload.portal_id,
            "submissionId": payload.submission_id,
            "premium": 0.0,
            "currency": "USD",
            "quoteReference": f"QUOTE-{payload.portal_job_id}",
            "status": "template",
        }

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        await page.goto("https://replace-with-portal-login.example.test")
        login_visible = await page.get_by_label("Username").is_visible()
        return {
            "portalId": self.portal_id,
            "status": "healthy" if login_visible else "degraded",
            "loginFormVisible": login_visible,
            "credentialUsernamePresent": bool(credentials.username),
        }
