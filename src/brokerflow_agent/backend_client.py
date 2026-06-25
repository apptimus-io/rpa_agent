from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import AgentConfig
from .contracts import AgentActionLog, AgentQuoteResult, DomObservation, PortalCredentials, ScreenshotUploadContract


class BackendClient:
    def __init__(self, config: AgentConfig):
        self.config = config

    def read_portal_credentials(self, portal_id: str) -> PortalCredentials:
        payload = self._request("GET", f"/internal/portals/{portal_id}/credentials")
        data = payload.get("data", {})
        return PortalCredentials(
            username=_required(data, "username"),
            password=_required(data, "password"),
            totp_seed=data.get("totpSeed"),
        )

    def read_submission_data(self, submission_id: str) -> dict[str, Any] | None:
        try:
            payload = self._request("GET", f"/internal/submissions/{submission_id}/data")
            data = payload.get("data")
            return data if isinstance(data, dict) else None
        except RuntimeError as error:
            if "HTTP 404" in str(error):
                return None
            raise

    def read_job_member_data(self, job_id: str) -> dict[str, Any] | None:
        try:
            payload = self._request("GET", f"/internal/jobs/{job_id}/member-data")
            data = payload.get("data")
            return data if isinstance(data, dict) else None
        except RuntimeError as error:
            if "HTTP 404" in str(error):
                return None
            raise

    def read_execution_mapping(self, job_id: str, dom_snapshot_id: str) -> dict[str, Any] | None:
        try:
            payload = self._request("GET", f"/internal/jobs/{job_id}/execution-mapping?domSnapshotId={dom_snapshot_id}")
            data = payload.get("data")
            return data if isinstance(data, dict) else None
        except RuntimeError as error:
            if "HTTP 404" in str(error) or "HTTP 409" in str(error):
                return {"blocked": True, "reason": str(error)}
            raise

    def read_execution_template(self, job_id: str, dom_snapshot_id: str) -> dict[str, Any] | None:
        try:
            payload = self._request("GET", f"/internal/jobs/{job_id}/execution-template?domSnapshotId={dom_snapshot_id}")
            data = payload.get("data")
            return data if isinstance(data, dict) else None
        except RuntimeError as error:
            if "HTTP 404" in str(error) or "HTTP 409" in str(error):
                return {"blocked": True, "reason": str(error)}
            raise

    def read_portal_credentials_optional(self, portal_id: str) -> PortalCredentials | None:
        try:
            return self.read_portal_credentials(portal_id)
        except RuntimeError as error:
            if "HTTP 404" in str(error):
                return None
            raise

    def store_dom_snapshot(self, portal_id: str, job_id: str, observation: DomObservation) -> dict[str, Any]:
        return self._request("POST", "/internal/agent/dom-snapshots", {
            "portalId": portal_id,
            "jobId": job_id,
            "url": observation.url,
            "step": observation.step,
            "sanitizedDom": observation.sanitized_dom,
            "visibleLabels": observation.visible_labels,
            "frameCount": observation.frame_count,
            "frameMetadata": observation.frame_metadata or [],
        })

    def match_dom(self, portal_id: str, job_id: str, observation: DomObservation, reason: str) -> dict[str, Any]:
        return self._request("POST", "/internal/agent/dom-match", {
            "portalId": portal_id,
            "jobId": job_id,
            "url": observation.url,
            "step": observation.step,
            "currentSanitizedDom": observation.sanitized_dom,
            "visibleLabels": observation.visible_labels,
            "frameCount": observation.frame_count,
            "frameMetadata": observation.frame_metadata or [],
            "reason": reason,
        })

    def mark_job_failure(self, job_id: str, error: str, terminal: bool = False, status: str = "failed") -> dict[str, Any]:
        return self._request("POST", f"/internal/jobs/{job_id}/failure", {"error": error, "terminal": terminal, "status": status})

    def report_value_drift(self, job_id: str, drift_report: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/internal/jobs/{job_id}/value-drift", drift_report)

    def check_census_template(self, job_id: str, census_report: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = self._request("POST", f"/internal/jobs/{job_id}/census-template-check", census_report)
            data = payload.get("data")
            return data if isinstance(data, dict) else {}
        except RuntimeError as error:
            if "HTTP 409" in str(error):
                return {"blocked": True, "reason": str(error)}
            raise

    def report_dialog_detected(self, job_id: str, dialog_report: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = self._request("POST", f"/internal/jobs/{job_id}/dialog-detected", dialog_report)
            data = payload.get("data")
            return data if isinstance(data, dict) else {}
        except RuntimeError as error:
            if "HTTP 409" in str(error):
                return {"blocked": True, "reason": str(error)}
            raise

    def record_observation_events(self, session_id: str, events: list[dict[str, Any]]) -> dict[str, Any]:
        return self._request("POST", f"/agent/observation-sessions/{session_id}/events", {"events": events})

    def mark_job_started(self, job_id: str, step: str = "Agent started") -> dict[str, Any]:
        return self._request("POST", f"/internal/jobs/{job_id}/started", {"step": step})

    def record_agent_action(self, job_id: str, action: AgentActionLog) -> dict[str, Any]:
        return self._request("POST", f"/internal/jobs/{job_id}/actions", action.to_backend())

    def record_quote(self, job_id: str, quote: AgentQuoteResult) -> dict[str, Any]:
        return self._request("POST", f"/internal/jobs/{job_id}/quotes", quote.to_backend())

    def create_screenshot_upload_contract(self, job_id: str, stage: str, public_id: str | None = None) -> ScreenshotUploadContract:
        body: dict[str, Any] = {"stage": stage}
        if public_id:
            body["publicId"] = public_id
        payload = self._request("POST", f"/internal/jobs/{job_id}/screenshots/sign-upload", body)
        return ScreenshotUploadContract.from_backend(payload.get("data", {}))

    def create_quote_pdf_upload_contract(self, job_id: str, public_id: str | None = None, resource_type: str | None = None) -> ScreenshotUploadContract:
        body: dict[str, Any] = {}
        if public_id:
            body["publicId"] = public_id
        if resource_type:
            body["resourceType"] = resource_type
        payload = self._request("POST", f"/internal/jobs/{job_id}/quote-pdf/sign-upload", body)
        return ScreenshotUploadContract.from_backend(payload.get("data", {}))

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            f"{self.config.backend_api_base_url}{path}",
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self.config.internal_agent_token}",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8")
            raise RuntimeError(f"Backend request failed: {method} {path} HTTP {error.code} {detail}") from error


def _required(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"Backend credential response missing {key}.")
    return value
