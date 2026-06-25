from __future__ import annotations

from brokerflow_agent.contracts import DomObservation, PortalCredentials, PortalJobPayload


class PilotPortalB:
    portal_id = "por_seed_property"

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        await page.goto("https://portal-b.example.test/login")
        await page.get_by_label("Email").fill(credentials.username)
        await page.get_by_label("Password").fill(credentials.password)
        await page.get_by_role("button", name="Continue").click()

    async def fill_submission(self, page, payload: PortalJobPayload, observation: DomObservation, submission_data: dict | None = None) -> None:
        await page.get_by_label("Customer ID").fill(payload.customer_id)
        await page.get_by_label("Job ID").fill(payload.portal_job_id)

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        for document_url in payload.document_urls:
            await page.get_by_label("Attachment URL").fill(document_url)
            await page.get_by_role("button", name="Add attachment").click()

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        return {
            "portalId": payload.portal_id,
            "submissionId": payload.submission_id,
            "premium": 1840.00,
            "currency": "USD",
            "quoteReference": f"PROPERTY-{payload.portal_job_id}",
            "status": "verified",
        }

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        await page.goto("https://portal-b.example.test/login")
        login_visible = await page.get_by_label("Email").is_visible()
        return {
            "portalId": self.portal_id,
            "status": "healthy" if login_visible else "degraded",
            "loginFormVisible": login_visible,
            "credentialUsernamePresent": bool(credentials.username),
        }
