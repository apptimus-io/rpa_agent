from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


PayloadVersion = Literal["v1"]


@dataclass(frozen=True)
class PortalJobPayload:
    payload_version: PayloadVersion
    portal_job_id: str
    submission_id: str
    portal_id: str
    portal_name: str | None
    portal_login_url: str | None
    portal_quotation_url: str | None
    customer_id: str
    submission_data_id: str | None
    customer_data_id: str | None
    member_id: str | None
    coverage_type: str | None
    coverage_type_code: str | None
    portal_template_id: str | None
    census_template_id: str | None
    workflow_mode: str | None
    mapping_version: int | None
    quote_batch: dict[str, Any] | None
    document_urls: list[str]

    @staticmethod
    def from_backend(payload: dict[str, Any]) -> "PortalJobPayload":
        document_urls = payload.get("documentUrls")
        if not isinstance(document_urls, list) or not all(isinstance(item, str) for item in document_urls):
            raise ValueError("Portal job payload requires documentUrls.")

        parsed = PortalJobPayload(
            payload_version=payload.get("payloadVersion", "v1"),
            portal_job_id=_required_string(payload, "portalJobId"),
            submission_id=_required_string(payload, "submissionId"),
            portal_id=_required_string(payload, "portalId"),
            portal_name=_optional_string(payload, "portalName"),
            portal_login_url=_optional_http_url(payload, "portalLoginUrl"),
            portal_quotation_url=_optional_http_url(payload, "portalQuotationUrl"),
            customer_id=_required_string(payload, "customerId"),
            submission_data_id=_optional_string(payload, "submissionDataId"),
            customer_data_id=_optional_string(payload, "customerDataId"),
            member_id=_optional_string(payload, "memberId"),
            coverage_type=_optional_string(payload, "coverageType"),
            coverage_type_code=_optional_string(payload, "coverageTypeCode"),
            portal_template_id=_optional_string(payload, "portalTemplateId"),
            census_template_id=_optional_string(payload, "censusTemplateId"),
            workflow_mode=_optional_string(payload, "workflowMode"),
            mapping_version=payload.get("mappingVersion") if isinstance(payload.get("mappingVersion"), int) else None,
            quote_batch=payload.get("quoteBatch") if isinstance(payload.get("quoteBatch"), dict) else None,
            document_urls=document_urls,
        )
        if parsed.payload_version != "v1":
            raise ValueError(f"Unsupported portal job payload version: {parsed.payload_version}")
        return parsed

    def to_backend(self) -> dict[str, Any]:
        return {
            "payloadVersion": self.payload_version,
            "portalJobId": self.portal_job_id,
            "submissionId": self.submission_id,
            "portalId": self.portal_id,
            "portalName": self.portal_name,
            "portalLoginUrl": self.portal_login_url,
            "portalQuotationUrl": self.portal_quotation_url,
            "customerId": self.customer_id,
            "submissionDataId": self.submission_data_id,
            "customerDataId": self.customer_data_id,
            "memberId": self.member_id,
            "coverageType": self.coverage_type,
            "coverageTypeCode": self.coverage_type_code,
            "portalTemplateId": self.portal_template_id,
            "censusTemplateId": self.census_template_id,
            "workflowMode": self.workflow_mode,
            "mappingVersion": self.mapping_version,
            "quoteBatch": self.quote_batch,
            "documentUrls": self.document_urls,
        }


@dataclass(frozen=True)
class PortalCredentials:
    username: str
    password: str
    totp_seed: str | None = None


@dataclass(frozen=True)
class DomObservation:
    url: str
    step: str
    sanitized_dom: str
    visible_labels: list[str]
    fingerprint: str
    frame_count: int = 0
    frame_metadata: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class AgentActionLog:
    action_type: str
    confidence_score: float
    status: Literal["success", "failed", "escalated", "processing", "skipped"]
    action_payload: dict[str, Any]
    before_screenshot_url: str | None = None
    after_screenshot_url: str | None = None

    def to_backend(self) -> dict[str, Any]:
        return {
            "actionType": self.action_type,
            "confidenceScore": self.confidence_score,
            "status": self.status,
            "actionPayload": self.action_payload,
            "beforeScreenshotUrl": self.before_screenshot_url,
            "afterScreenshotUrl": self.after_screenshot_url,
        }


@dataclass(frozen=True)
class AgentQuoteResult:
    premium: float
    currency: str
    quote_reference: str | None
    quote_payload: dict[str, Any]
    quote_pdf_url: str | None = None
    quote_pdf_public_id: str | None = None
    member_id: str | None = None

    @staticmethod
    def from_portal_result(result: dict[str, Any]) -> "AgentQuoteResult":
        premium = result.get("premium")
        currency = result.get("currency")
        if not isinstance(premium, (int, float)):
            raise ValueError("Quote result requires numeric premium.")
        if not isinstance(currency, str) or len(currency) != 3:
            raise ValueError("Quote result requires a 3-letter currency.")
        quote_reference = result.get("quoteReference")
        if quote_reference is not None and not isinstance(quote_reference, str):
            raise ValueError("Quote result quoteReference must be a string when present.")
        return AgentQuoteResult(
            premium=float(premium),
            currency=currency.upper(),
            quote_reference=quote_reference,
            quote_payload=result,
            quote_pdf_url=result.get("quotePdfUrl") if isinstance(result.get("quotePdfUrl"), str) else None,
            quote_pdf_public_id=result.get("quotePdfPublicId") if isinstance(result.get("quotePdfPublicId"), str) else None,
            member_id=result.get("memberId") if isinstance(result.get("memberId"), str) else None,
        )

    def to_backend(self) -> dict[str, Any]:
        return {
            "premium": self.premium,
            "currency": self.currency,
            "quoteReference": self.quote_reference,
            "quotePayload": self.quote_payload,
            "quotePdfUrl": self.quote_pdf_url,
            "quotePdfPublicId": self.quote_pdf_public_id,
            "memberId": self.member_id,
        }


@dataclass(frozen=True)
class ScreenshotUploadContract:
    configured: bool
    cloud_name: str | None
    api_key: str | None
    upload_preset: str | None
    folder: str
    public_id: str
    timestamp: int
    signature: str
    resource_type: str

    @staticmethod
    def from_backend(payload: dict[str, Any]) -> "ScreenshotUploadContract":
        return ScreenshotUploadContract(
            configured=bool(payload.get("configured")),
            cloud_name=_optional_string(payload, "cloudName"),
            api_key=_optional_string(payload, "apiKey"),
            upload_preset=_optional_string(payload, "uploadPreset"),
            folder=_required_string(payload, "folder"),
            public_id=_required_string(payload, "publicId"),
            timestamp=int(payload.get("timestamp", 0)),
            signature=_required_string(payload, "signature"),
            resource_type=_required_string(payload, "resourceType"),
        )

    def safe_metadata(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "cloudName": self.cloud_name,
            "folder": self.folder,
            "publicId": self.public_id,
            "timestamp": self.timestamp,
            "resourceType": self.resource_type,
        }


def _required_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Portal job payload requires {key}.")
    return value


def _optional_string(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Expected {key} to be a string when present.")
    return value


def _optional_http_url(payload: dict[str, Any], key: str) -> str | None:
    value = _optional_string(payload, key)
    if value is None:
        return None
    if not value.startswith(("http://", "https://")):
        raise ValueError(f"Expected {key} to be an HTTP URL when present.")
    return value
