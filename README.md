# BrokerFlow Agent

Python agent scaffold for rule-based Playwright portal automation.

Current boundary:

- Consume backend `PortalJobPayload` jobs.
- Request credentials only through `GET /api/internal/portals/:id/credentials`.
- Extract and sanitize DOM before acting.
- Run deterministic portal rules before Gemini fallback.
- Store sanitized DOM snapshots through backend internal DOM endpoints.
- Escalate when confidence is below 70.
- Detect CAPTCHA/security challenge DOM signals and route to human escalation instead of attempting automated bypass.
- Retry transient job failures with exponential backoff before reporting exhausted failures to the backend dead-letter hook.
- Do not use VLM-first automation.

## Local Setup

```powershell
cd C:\path\to\browser-agent-agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
```

Copy env values:

```powershell
Copy-Item .env.example .env
```

## Smoke Test

This uses only Python standard library modules.

```powershell
python -m unittest discover -s tests
```
