from __future__ import annotations

import re
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .config import AgentConfig
from .contracts import ScreenshotUploadContract


ScreenshotStage = Literal["before", "after"]


@dataclass(frozen=True)
class ScreenshotCapture:
    stage: ScreenshotStage
    path: str
    public_id: str

    def evidence_payload(self) -> dict:
        return {
            "stage": self.stage,
            "publicId": self.public_id,
        }


@dataclass(frozen=True)
class ScreenshotUploadResult:
    uploaded: bool
    public_id: str
    secure_url: str | None
    folder: str
    status: str

    def safe_metadata(self) -> dict:
        return {
            "uploaded": self.uploaded,
            "publicId": self.public_id,
            "secureUrl": self.secure_url,
            "folder": self.folder,
            "status": self.status,
        }


def screenshot_public_id(job_id: str, stage: ScreenshotStage, step: str) -> str:
    safe_job_id = _safe_segment(job_id)
    safe_step = _safe_segment(step)
    return f"{safe_job_id}-{stage}-{safe_step}"


def screenshot_path(config: AgentConfig, job_id: str, stage: ScreenshotStage, step: str) -> Path:
    base_dir = Path(config.screenshot_dir)
    return base_dir / _safe_segment(job_id) / stage / f"{screenshot_public_id(job_id, stage, step)}.png"


async def capture_page_screenshot(page, config: AgentConfig, job_id: str, stage: ScreenshotStage, step: str) -> ScreenshotCapture:
    path = screenshot_path(config, job_id, stage, step)
    path.parent.mkdir(parents=True, exist_ok=True)
    await page.screenshot(path=str(path), full_page=True)
    return ScreenshotCapture(stage=stage, path=str(path), public_id=screenshot_public_id(job_id, stage, step))


def upload_screenshot_to_cloudinary(capture: ScreenshotCapture, contract: ScreenshotUploadContract) -> ScreenshotUploadResult:
    return upload_file_to_cloudinary(capture.path, contract, content_type="image/png")


def upload_file_to_cloudinary(path: str, contract: ScreenshotUploadContract, content_type: str = "application/octet-stream") -> ScreenshotUploadResult:
    if not contract.configured or not contract.cloud_name:
        return ScreenshotUploadResult(
            uploaded=False,
            public_id=contract.public_id,
            secure_url=None,
            folder=contract.folder,
            status="not_configured",
        )

    file_path = Path(path)
    if not file_path.exists():
        return ScreenshotUploadResult(
            uploaded=False,
            public_id=contract.public_id,
            secure_url=None,
            folder=contract.folder,
            status="file_missing",
        )

    body, content_type = _multipart_body(
        {
            "api_key": contract.api_key or "",
            "timestamp": str(contract.timestamp),
            "signature": contract.signature,
            "folder": contract.folder,
            "public_id": contract.public_id,
        },
        field_name="file",
        filename=file_path.name,
        file_bytes=file_path.read_bytes(),
        content_type=content_type,
    )
    request = urllib.request.Request(
        f"https://api.cloudinary.com/v1_1/{contract.cloud_name}/{contract.resource_type}/upload",
        data=body,
        method="POST",
        headers={"Content-Type": content_type, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            import json

            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        return ScreenshotUploadResult(
            uploaded=False,
            public_id=contract.public_id,
            secure_url=None,
            folder=contract.folder,
            status=f"upload_failed_{error.code}:{_safe_status_detail(detail)}",
        )
    except urllib.error.URLError as error:
        return ScreenshotUploadResult(
            uploaded=False,
            public_id=contract.public_id,
            secure_url=None,
            folder=contract.folder,
            status=f"upload_unreachable:{_safe_status_detail(str(error.reason))}",
        )
    return ScreenshotUploadResult(
        uploaded=True,
        public_id=str(payload.get("public_id", contract.public_id)),
        secure_url=payload.get("secure_url"),
        folder=contract.folder,
        status="uploaded",
    )


def _safe_segment(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip(".-")
    return cleaned[:80] or "item"


def _safe_status_detail(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()[:180] or "unknown"


def _multipart_body(fields: dict[str, str], field_name: str, filename: str, file_bytes: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = f"----brokerflow-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode("utf-8"),
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"),
            str(value).encode("utf-8"),
            b"\r\n",
        ])
    chunks.extend([
        f"--{boundary}\r\n".encode("utf-8"),
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8"),
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
        file_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ])
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"
