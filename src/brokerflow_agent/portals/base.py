from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from brokerflow_agent.contracts import DomObservation, PortalCredentials, PortalJobPayload


class PortalRules(Protocol):
    portal_id: str

    async def login(self, page, credentials: PortalCredentials, login_url: str | None = None) -> None:
        ...

    async def discover_submission_form(self, page, payload: PortalJobPayload, submission_data: dict | None = None, credentials: PortalCredentials | None = None) -> dict:
        ...

    async def fill_submission(self, page, payload: PortalJobPayload, observation: DomObservation, submission_data: dict | None = None) -> None:
        ...

    async def upload_documents(self, page, payload: PortalJobPayload) -> None:
        ...

    async def extract_quote(self, page, payload: PortalJobPayload) -> dict:
        ...

    async def health_check(self, page, credentials: PortalCredentials) -> dict:
        ...


@dataclass(frozen=True)
class RuleSelector:
    label: str
    selector: str
    required: bool = True
