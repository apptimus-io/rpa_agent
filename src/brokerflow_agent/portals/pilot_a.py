from __future__ import annotations

from brokerflow_agent.contracts import DomObservation, PortalCredentials, PortalJobPayload


class PilotPortalA:
    portal_id = "por_seed_motor"

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        await page.goto("https://portal-a.example.test/login")
        await page.get_by_label("Username").fill(credentials.username)
        await page.get_by_label("Password").fill(credentials.password)
        await page.get_by_role("button", name="Sign in").click()

    async def fill_submission(self, page, payload: PortalJobPayload, observation: DomObservation, submission_data: dict | None = None) -> None:
        await page.get_by_label("Customer reference").fill(payload.customer_id)
        await page.get_by_label("Submission reference").fill(payload.submission_id)

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        if not payload.document_urls:
            return
        await page.get_by_label("Document URL").fill(payload.document_urls[0])

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        return {
            "portalId": payload.portal_id,
            "submissionId": payload.submission_id,
            "premium": 1250.00,
            "currency": "USD",
            "quoteReference": f"MOTOR-{payload.portal_job_id}",
            "status": "verified",
        }

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        await page.goto("https://portal-a.example.test/login")
        login_visible = await page.get_by_label("Username").is_visible()
        return {
            "portalId": self.portal_id,
            "status": "healthy" if login_visible else "degraded",
            "loginFormVisible": login_visible,
            "credentialUsernamePresent": bool(credentials.username),
        }
