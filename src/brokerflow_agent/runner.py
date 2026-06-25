from __future__ import annotations

from hashlib import sha256
from html import escape
from pathlib import Path
from zipfile import ZipFile

from .backend_client import BackendClient
from .browser import chromium_page
from .captcha import detect_captcha
from .confidence import confidence_for_dom_mode, should_escalate
from .config import AgentConfig
from .contracts import AgentActionLog, AgentQuoteResult, DomObservation, PortalCredentials, PortalJobPayload
from .dom import fingerprint, sanitize_dom, visible_labels_from_dom
from .deterministic_fill import DeterministicFillError, fill_with_published_mapping
from .portals.registry import resolve_portal_rules
from .screenshots import capture_page_screenshot, upload_file_to_cloudinary, upload_screenshot_to_cloudinary
from .value_monitor import check_select_value_drift


class AgentRunner:
    def __init__(self, config: AgentConfig, backend: BackendClient):
        self.config = config
        self.backend = backend

    async def run_job(self, raw_payload: dict) -> dict:
        payload = PortalJobPayload.from_backend(raw_payload)
        self.backend.mark_job_started(payload.portal_job_id, "Agent starting")
        submission_data = self.backend.read_submission_data(payload.submission_id)
        submission_data = _apply_quote_batch(submission_data, payload)
        member_context = self.backend.read_job_member_data(payload.portal_job_id) if payload.member_id else None
        if member_context:
            submission_data = {
                **(submission_data or {}),
                "memberContext": member_context,
                "activeMember": member_context.get("member"),
                "portalMapping": member_context.get("mapping"),
                "insurerWorkflow": member_context.get("workflow"),
            }
        rules = resolve_portal_rules(payload.portal_id)
        credentials = self.backend.read_portal_credentials_optional(payload.portal_id) if getattr(rules, "is_generic", False) else self.backend.read_portal_credentials(payload.portal_id)
        credentials = credentials or PortalCredentials(username="", password="")

        async with chromium_page(self.config) as page:
            await rules.login(page, credentials, payload.portal_login_url)
            observation = await observe(page, "post_login")
            login_capture, login_upload = await self._capture_and_upload(page, payload.portal_job_id, "after", "login")
            if self._pause_for_captcha(payload, observation):
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "captcha_detected"}
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="login_or_public_entry",
                confidence_score=100,
                status="success",
                after_screenshot_url=login_upload.secure_url,
                action_payload={
                    "step": observation.step,
                    "url": observation.url,
                    "fingerprint": observation.fingerprint,
                    "visibleLabelCount": len(observation.visible_labels),
                    "screenshot": login_capture.evidence_payload(),
                    "upload": login_upload.safe_metadata(),
                    "mode": "credentials_used" if credentials.username and credentials.password else "public_or_credentials_unavailable",
                },
            ))

            before_discovery, before_discovery_upload = await self._capture_and_upload(page, payload.portal_job_id, "before", "discover_submission_form")
            discover = await _discover_submission_form(rules, page, payload, submission_data, credentials)
            after_discovery, after_discovery_upload = await self._capture_and_upload(page, payload.portal_job_id, "after", "discover_submission_form")
            discovery_status = "success" if discover.get("status") == "found" else "escalated"
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="discover_submission_form",
                confidence_score=90 if discover.get("status") == "found" else 0,
                status=discovery_status,
                before_screenshot_url=before_discovery_upload.secure_url,
                after_screenshot_url=after_discovery_upload.secure_url,
                action_payload={
                    **discover,
                    "beforeScreenshot": before_discovery.evidence_payload(),
                    "afterScreenshot": after_discovery.evidence_payload(),
                    "beforeUpload": before_discovery_upload.safe_metadata(),
                    "afterUpload": after_discovery_upload.safe_metadata(),
                },
            ))
            if discovery_status == "escalated":
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "submission_form_not_found"}

            observation = await observe(page, "submission_form")
            if self._pause_for_captcha(payload, observation):
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "captcha_detected"}
            match = self.backend.match_dom(payload.portal_id, payload.portal_job_id, observation, "Submission form observation")
            match_mode = match.get("data", {}).get("mode", "unknown")
            match_confidence = confidence_for_dom_mode(str(match_mode))
            allowed_dom_modes = {"cache_hit", "approved_version", "first_observation_stored"}
            if str(match_mode) not in allowed_dom_modes or should_escalate(match_confidence):
                self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                    action_type="dom_match",
                    confidence_score=match_confidence,
                    status="escalated",
                    action_payload={
                        "step": observation.step,
                        "mode": match_mode,
                        "snapshotId": match.get("data", {}).get("snapshotId"),
                        "domVersion": match.get("data", {}).get("domVersion"),
                        "changeReport": match.get("data", {}).get("changeReport"),
                        "suggestedAction": "Review and approve the changed DOM version before portal form submission.",
                    },
                ))
                return {"status": "escalated", "jobId": payload.portal_job_id}
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="dom_match",
                confidence_score=match_confidence,
                status="success",
                action_payload={
                    "step": observation.step,
                    "mode": match_mode,
                    "snapshotId": match.get("data", {}).get("snapshotId"),
                    "domVersion": match.get("data", {}).get("domVersion"),
                    "adapter": "generic" if getattr(rules, "is_generic", False) else "registered",
                },
            ))

            dialog_status = await self._check_dialog_or_escalate(page, payload, "after_dom_match")
            if dialog_status.get("blocked"):
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "dialog_blocked"}
            before_fill, before_fill_result = await self._capture_and_upload(page, payload.portal_job_id, "before", "fill_submission")
            dom_snapshot_id = str(match.get("data", {}).get("snapshotId") or "")
            execution_template = self.backend.read_execution_template(payload.portal_job_id, dom_snapshot_id) if dom_snapshot_id else {"blocked": True, "reason": "DOM snapshot id missing from match response."}
            if not execution_template or execution_template.get("blocked"):
                reason = str((execution_template or {}).get("reason") or "Published execution template is required before portal submission.")
                self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                    action_type="template_required",
                    confidence_score=0,
                    status="escalated",
                    action_payload={"reason": reason, "domSnapshotId": dom_snapshot_id},
                ))
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "template_required"}
            census_status = await self._run_census_agent_if_required(page, payload, submission_data if isinstance(submission_data, dict) else {}, execution_template)
            if census_status.get("blocked"):
                self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                    action_type="census_template_check",
                    confidence_score=0,
                    status="escalated",
                    action_payload=census_status,
                ))
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "census_template_required"}
            execution_mapping = execution_template
            value_drift = await check_select_value_drift(page, execution_mapping)
            if value_drift:
                drift_report = {
                    "portalId": payload.portal_id,
                    "portalName": payload.portal_name,
                    "jobId": payload.portal_job_id,
                    "mappingVersion": (execution_mapping.get("mapping") or {}).get("mappingVersion") if isinstance(execution_mapping.get("mapping"), dict) else None,
                    "snapshotId": dom_snapshot_id,
                    "hasDrift": True,
                    "isBlocking": True,
                    "driftedFields": [
                        {**item, "fieldType": "select", "severity": "blocking"}
                        for item in value_drift
                    ],
                    "uncheckedFields": [],
                    "checkErrors": [],
                }
                self.backend.report_value_drift(payload.portal_job_id, drift_report)
                self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                    action_type="value_drift",
                    confidence_score=0,
                    status="escalated",
                    action_payload=drift_report,
                ))
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "value_drift", "drift": value_drift}
            if isinstance(submission_data, dict):
                submission_data = {**submission_data, "executionMapping": execution_mapping, "executionTemplate": execution_template}
            try:
                quote_pdf_target = _quote_pdf_target_path(self.config, payload.portal_job_id)
                custom_fill = getattr(rules, "fill_with_approved_mapping", None)
                if callable(custom_fill):
                    fill_result = await custom_fill(
                        page,
                        payload,
                        submission_data if isinstance(submission_data, dict) else {},
                        execution_mapping,
                        str(quote_pdf_target),
                    )
                else:
                    fill_result = await fill_with_published_mapping(page, submission_data if isinstance(submission_data, dict) else {}, execution_mapping, str(quote_pdf_target))
            except DeterministicFillError as error:
                self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                    action_type="fill_verification_failed",
                    confidence_score=0,
                    status="escalated",
                    action_payload={"reason": str(error), "domSnapshotId": dom_snapshot_id},
                ))
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": str(error)}
            after_fill, after_fill_result = await self._capture_and_upload(page, payload.portal_job_id, "after", "fill_submission")
            dialog_status = await self._check_dialog_or_escalate(page, payload, "after_fill_submission", after_fill_result.secure_url)
            if dialog_status.get("blocked"):
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "dialog_blocked"}
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="fill_submission",
                confidence_score=85,
                status="success",
                before_screenshot_url=before_fill_result.secure_url,
                after_screenshot_url=after_fill_result.secure_url,
                action_payload={
                    "portalId": payload.portal_id,
                    "submissionId": payload.submission_id,
                    "submissionDataId": payload.submission_data_id,
                    "memberId": payload.member_id,
                    "workflowMode": payload.workflow_mode,
                    "quoteBatch": payload.quote_batch,
                    "mappingVersion": payload.mapping_version,
                    "deterministicFill": fill_result,
                    "submissionDataSource": submission_data.get("source") if isinstance(submission_data, dict) else None,
                    "beforeScreenshot": before_fill.evidence_payload(),
                    "afterScreenshot": after_fill.evidence_payload(),
                    "beforeUpload": before_fill_result.safe_metadata(),
                    "afterUpload": after_fill_result.safe_metadata(),
                },
            ))
            before_upload, before_upload_result = await self._capture_and_upload(page, payload.portal_job_id, "before", "upload_documents")
            await rules.upload_documents(page, payload)
            after_upload, after_upload_result = await self._capture_and_upload(page, payload.portal_job_id, "after", "upload_documents")
            dialog_status = await self._check_dialog_or_escalate(page, payload, "after_upload_documents", after_upload_result.secure_url)
            if dialog_status.get("blocked"):
                return {"status": "escalated", "jobId": payload.portal_job_id, "reason": "dialog_blocked"}
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="upload_documents",
                confidence_score=85,
                status="success",
                before_screenshot_url=before_upload_result.secure_url,
                after_screenshot_url=after_upload_result.secure_url,
                action_payload={
                    "documentCount": len(payload.document_urls),
                    "beforeScreenshot": before_upload.evidence_payload(),
                    "afterScreenshot": after_upload.evidence_payload(),
                    "beforeUpload": before_upload_result.safe_metadata(),
                    "afterUpload": after_upload_result.safe_metadata(),
                },
              ))
            quote = await rules.extract_quote(page, payload)
            pdf_result = self._upload_fill_captured_quote_pdf(fill_result, payload)
            if not pdf_result.get("quotePdfUrl"):
                pdf_result = await self._download_and_upload_quote_pdf(page, payload)
            if pdf_result.get("quotePdfUrl"):
                quote = {
                    **quote,
                    "quotePdfUrl": pdf_result.get("quotePdfUrl"),
                    "quotePdfPublicId": pdf_result.get("quotePdfPublicId"),
                }
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="quote_pdf_capture",
                confidence_score=100 if pdf_result.get("quotePdfUrl") else 70,
                status="success" if pdf_result.get("quotePdfUrl") else "skipped",
                action_payload=pdf_result,
            ))
            quote_result = AgentQuoteResult.from_portal_result(quote)
            self.backend.record_quote(payload.portal_job_id, quote_result)
            self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
                action_type="extract_quote",
                confidence_score=85,
                status="success",
                action_payload={"quote": quote},
            ))
            return {"status": "completed", "jobId": payload.portal_job_id, "quote": quote}

    async def _capture_and_upload(self, page, job_id: str, stage: str, step: str):
        capture = await capture_page_screenshot(page, self.config, job_id, stage, step)
        contract = self.backend.create_screenshot_upload_contract(job_id, stage, capture.public_id)
        upload = upload_screenshot_to_cloudinary(capture, contract)
        return capture, upload

    async def _download_and_upload_quote_pdf(self, page, payload: PortalJobPayload) -> dict:
        download = await _download_quote_pdf(page, self.config, payload.portal_job_id)
        if not download.get("path"):
            return download
        return self._upload_quote_pdf_path(str(download["path"]), payload, download)

    def _upload_fill_captured_quote_pdf(self, fill_result: dict, payload: PortalJobPayload) -> dict:
        download = fill_result.get("quotePdfDownload") if isinstance(fill_result, dict) else None
        if not isinstance(download, dict) or not download.get("path"):
            return download if isinstance(download, dict) else {"status": "not_found", "method": "submit_download"}
        return self._upload_quote_pdf_path(str(download["path"]), payload, download)

    def _upload_quote_pdf_path(self, path: str, payload: PortalJobPayload, download: dict) -> dict:
        storage_public_id = f"{payload.portal_job_id}-quote-pdf"
        storage_contract = self.backend.create_quote_pdf_upload_contract(payload.portal_job_id, storage_public_id, "raw")
        storage_upload = upload_file_to_cloudinary(path, storage_contract, content_type="application/pdf")

        preview_public_id = f"{payload.portal_job_id}-quote-preview"
        preview_contract = self.backend.create_quote_pdf_upload_contract(payload.portal_job_id, preview_public_id, "image")
        preview_upload = upload_file_to_cloudinary(path, preview_contract, content_type="application/pdf")
        preview_url = _cloudinary_pdf_preview_url(preview_upload.secure_url)
        pdf_delivery_url = storage_upload.secure_url
        return {
            **download,
            "uploaded": storage_upload.uploaded or preview_upload.uploaded,
            "quotePdfUrl": preview_url or pdf_delivery_url,
            "quotePdfPublicId": storage_upload.public_id,
            "quotePdfStorageUrl": pdf_delivery_url,
            "quotePdfStoragePublicId": storage_upload.public_id,
            "quotePdfPreviewUrl": preview_url,
            "quotePdfPreviewPublicId": preview_upload.public_id,
            "upload": storage_upload.safe_metadata(),
            "previewUpload": preview_upload.safe_metadata(),
        }

    def _pause_for_captcha(self, payload: PortalJobPayload, observation: DomObservation) -> bool:
        captcha = detect_captcha(observation.sanitized_dom, observation.visible_labels)
        if not captcha.detected:
            return False

        self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
            action_type="captcha_detected",
            confidence_score=0,
            status="escalated",
            action_payload={
                "step": observation.step,
                "url": observation.url,
                "provider": captcha.provider,
                "evidence": captcha.evidence,
                "suggestedAction": "Route to human escalation; do not submit CAPTCHA tokens through automation.",
            },
        ))
        return True

    async def _run_census_agent_if_required(self, page, payload: PortalJobPayload, submission_data: dict, execution_template: dict) -> dict:
        template = execution_template.get("template") if isinstance(execution_template, dict) else {}
        workflow_type = str((template or {}).get("workflowType") or "").strip()
        census_mapping = (template or {}).get("censusMapping")
        if workflow_type not in {"census_upload", "hybrid"} or not isinstance(census_mapping, dict):
            return {"blocked": False, "skipped": True, "reason": "Template does not require census upload."}
        if census_mapping.get("preflightDownloadRequired") is False:
            return {
                "blocked": False,
                "skipped": True,
                "reason": "Template delegates census template handling to the approved portal adapter.",
                "mode": census_mapping.get("mode"),
            }

        download_result = await _download_portal_census_template(page, self.config, payload.portal_job_id)
        if not download_result.get("path"):
            return {"blocked": True, "reason": "Portal census template download was required but no template could be downloaded.", "download": download_result}

        headers = _extract_template_headers(str(download_result["path"]))
        file_hash = _file_sha256(str(download_result["path"]))
        check = self.backend.check_census_template(payload.portal_job_id, {
            "fileHash": file_hash,
            "filename": download_result.get("suggestedFilename"),
            "headers": headers,
            "sheetName": _xlsx_sheet_name(str(download_result["path"])) if str(download_result["path"]).lower().endswith(".xlsx") else None,
        })
        if check.get("blocked"):
            return {"blocked": True, "reason": check.get("reason") or "Census template check blocked the job.", "check": check, "download": download_result}

        return {
            "blocked": False,
            "download": download_result,
            "headers": headers,
            "memberCount": len(submission_data.get("censusMembers", [])) if isinstance(submission_data.get("censusMembers"), list) else 0,
            "check": check,
        }

    async def _check_dialog_or_escalate(self, page, payload: PortalJobPayload, step: str, screenshot_url: str | None = None) -> dict:
        dialog = await _detect_visible_dialog(page)
        if not dialog:
            return {"blocked": False, "dialog": None}
        report = {
            "portalId": payload.portal_id,
            "step": step,
            "text": dialog.get("text") or "",
            "buttons": dialog.get("buttons") or [],
            "screenshotUrl": screenshot_url,
        }
        if payload.portal_template_id:
            report["portalTemplateId"] = payload.portal_template_id
        result = self.backend.report_dialog_detected(payload.portal_job_id, report)
        self.backend.record_agent_action(payload.portal_job_id, AgentActionLog(
            action_type="dialog_detected",
            confidence_score=0 if result.get("blocked") else 80,
            status="escalated" if result.get("blocked") else "success",
            action_payload={**report, "result": result},
        ))
        return result


async def observe(page, step: str) -> DomObservation:
    url = page.url
    raw_dom = await _page_content_with_frames(page)
    sanitized_dom = sanitize_dom(raw_dom)
    labels = visible_labels_from_dom(sanitized_dom)
    frame_metadata = await _frame_metadata(page)
    return DomObservation(
        url=url,
        step=step,
        sanitized_dom=sanitized_dom,
        visible_labels=labels,
        fingerprint=fingerprint(sanitized_dom),
        frame_count=len(frame_metadata),
        frame_metadata=frame_metadata,
    )


async def _page_content_with_frames(page) -> str:
    main_frame = page.main_frame
    parts = [await page.content()]
    for index, frame in enumerate(page.frames):
        if frame == main_frame:
            continue
        try:
            content = await frame.content()
        except Exception:
            continue
        parts.append(
            "\n<brokerflow-frame "
            f"data-frame-index=\"{index}\" "
            f"data-frame-name=\"{escape(frame.name or '')}\" "
            f"data-frame-url=\"{escape(frame.url or '')}\">"
            f"{content}</brokerflow-frame>"
        )
    return "\n".join(parts)


async def _frame_metadata(page) -> list[dict]:
    main_frame = page.main_frame
    frames: list[dict] = []
    for index, frame in enumerate(page.frames):
        if frame == main_frame:
            continue
        frames.append({
            "frameIndex": index,
            "name": frame.name,
            "url": frame.url,
        })
    return frames


async def _discover_submission_form(rules, page, payload: PortalJobPayload, submission_data: dict | None, credentials: PortalCredentials) -> dict:
    discover = getattr(rules, "discover_submission_form", None)
    if callable(discover):
        try:
            return await discover(page, payload, submission_data, credentials)
        except TypeError:
            return await discover(page, payload, submission_data)
    return {"status": "found", "method": "adapter_without_discovery_hook", "url": page.url}


def _apply_quote_batch(submission_data: dict | None, payload: PortalJobPayload) -> dict | None:
    if not isinstance(submission_data, dict) or not isinstance(payload.quote_batch, dict):
        return submission_data

    group_by = str(payload.quote_batch.get("groupBy") or "location").strip()
    group_value = str(payload.quote_batch.get("groupValue") or payload.quote_batch.get("locationValue") or "").strip()
    if not group_value or group_value == "record":
        return {**submission_data, "quoteBatch": payload.quote_batch}

    members = submission_data.get("censusMembers")
    if not isinstance(members, list):
        return {**submission_data, "quoteBatch": payload.quote_batch}

    filtered_members = [
        member for member in members
        if isinstance(member, dict)
        and _member_group_value(member, group_by) == group_value
    ]
    return {
        **submission_data,
        "censusMembers": filtered_members,
        "quoteBatch": {
            **payload.quote_batch,
            "memberCount": len(filtered_members),
        },
      }


def _member_group_value(member: dict, group_by: str) -> str:
    if group_by == "category":
        return str(member.get("category") or "").strip() or "Unspecified category"
    if group_by == "salaryBand":
        return str(member.get("salaryBand") or "").strip() or "Unspecified salary band"
    if group_by == "nationality":
        return str(member.get("nationality") or "").strip() or "Unspecified nationality"
    return str(member.get("emiratesLocation") or member.get("visaIssuanceEmirate") or "").strip() or "Unspecified location"


def _quote_pdf_target_path(config: AgentConfig, job_id: str) -> Path:
    target_dir = Path(config.screenshot_dir) / job_id / "quotes"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / f"{job_id}-quote.pdf"


async def _download_portal_census_template(page, config: AgentConfig, job_id: str) -> dict:
    target_dir = Path(config.screenshot_dir) / job_id / "census"
    target_dir.mkdir(parents=True, exist_ok=True)
    selectors = [
        "button:has-text('Download Template')",
        "a:has-text('Download Template')",
        "button:has-text('Census Template')",
        "a:has-text('Census Template')",
        "button:has-text('Download Census')",
        "a:has-text('Download Census')",
    ]
    for selector in selectors:
        control = page.locator(selector).first
        try:
            if not await control.count() or not await control.is_visible(timeout=600):
                continue
            async with page.expect_download(timeout=10_000) as download_info:
                await control.click(timeout=3_000)
            download = await download_info.value
            filename = download.suggested_filename or f"{job_id}-census-template.xlsx"
            target_path = target_dir / filename
            await download.save_as(str(target_path))
            return {"status": "downloaded", "selector": selector, "suggestedFilename": filename, "path": str(target_path)}
        except Exception:
            continue
    return {"status": "not_found", "reason": "No approved/generic census template download button was found."}


def _file_sha256(path: str) -> str:
    digest = sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _extract_template_headers(path: str) -> list[str]:
    lower = path.lower()
    if lower.endswith(".csv"):
        text = Path(path).read_text(encoding="utf-8-sig", errors="ignore")
        first = text.splitlines()[0] if text.splitlines() else ""
        return [item.strip() for item in first.split(",") if item.strip()]
    if lower.endswith(".xlsx"):
        return _extract_xlsx_headers(path)
    return []


def _extract_xlsx_headers(path: str) -> list[str]:
    try:
        with ZipFile(path) as archive:
            shared_strings = _xlsx_shared_strings(archive)
            sheet_name = _first_sheet_name(archive)
            sheet_xml = archive.read("xl/worksheets/sheet1.xml").decode("utf-8", errors="ignore")
    except Exception:
        return []
    row_match = __import__("re").search(r"<row[^>]*r=[\"']1[\"'][^>]*>(.*?)</row>", sheet_xml, __import__("re").S)
    if not row_match:
        return []
    headers: list[str] = []
    for cell in __import__("re").finditer(r"<c\b([^>]*)>(.*?)</c>", row_match.group(1), __import__("re").S):
        attrs = cell.group(1)
        body = cell.group(2)
        value_match = __import__("re").search(r"<v>(.*?)</v>", body, __import__("re").S)
        inline_match = __import__("re").search(r"<t[^>]*>(.*?)</t>", body, __import__("re").S)
        value = ""
        if "t=\"s\"" in attrs and value_match:
            index = int(value_match.group(1))
            value = shared_strings[index] if index < len(shared_strings) else ""
        elif inline_match:
            value = inline_match.group(1)
        elif value_match:
            value = value_match.group(1)
        if value.strip():
            headers.append(value.strip())
    return headers or ([sheet_name] if sheet_name else [])


def _xlsx_shared_strings(archive: ZipFile) -> list[str]:
    try:
        xml = archive.read("xl/sharedStrings.xml").decode("utf-8", errors="ignore")
    except KeyError:
        return []
    return [__import__("html").unescape(match.group(1)) for match in __import__("re").finditer(r"<t[^>]*>(.*?)</t>", xml, __import__("re").S)]


def _first_sheet_name(archive: ZipFile) -> str | None:
    try:
        xml = archive.read("xl/workbook.xml").decode("utf-8", errors="ignore")
    except KeyError:
        return None
    match = __import__("re").search(r"<sheet\b[^>]*name=[\"']([^\"']+)[\"']", xml)
    return match.group(1) if match else None


def _xlsx_sheet_name(path: str) -> str | None:
    try:
        with ZipFile(path) as archive:
            return _first_sheet_name(archive)
    except Exception:
        return None


async def _detect_visible_dialog(page) -> dict | None:
    selectors = [
        "[role='dialog']",
        "[aria-modal='true']",
        ".modal",
        ".dialog",
        "[class*='modal']",
        "[class*='dialog']",
    ]
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if not await locator.count() or not await locator.is_visible(timeout=500):
                continue
            text = (await locator.inner_text(timeout=1_000)).strip()
            if not text:
                continue
            buttons = await locator.locator("button, [role='button']").evaluate_all("(nodes) => nodes.map((n) => (n.innerText || n.textContent || '').trim()).filter(Boolean)")
            return {"selector": selector, "text": text, "buttons": buttons}
        except Exception:
            continue
    return None


async def _download_quote_pdf(page, config: AgentConfig, job_id: str) -> dict:
    target_path = _quote_pdf_target_path(config, job_id)

    link = page.locator("a[href*='.pdf' i], a[href*='pdf' i]").first
    try:
        if await link.count():
            href = await link.evaluate("(node) => new URL(node.getAttribute('href') || node.href, document.baseURI).href")
            if href:
                response = await page.request.get(href)
                if response.ok:
                    body = await response.body()
                    if body.startswith(b"%PDF") or "pdf" in (response.headers.get("content-type") or "").lower():
                        target_path.write_bytes(body)
                        return {"status": "downloaded", "method": "pdf_link", "sourceUrl": href, "path": str(target_path)}
    except Exception as error:
        return {"status": "failed", "method": "pdf_link", "error": str(error)[:300]}

    for selector in _quote_pdf_download_selectors():
        button = page.locator(selector).first
        try:
            if not await button.count() or not await button.is_visible(timeout=600):
                continue
            async with page.expect_download(timeout=10_000) as download_info:
                await button.click(timeout=2_000)
            download = await download_info.value
            await download.save_as(str(target_path))
            return {
                "status": "downloaded",
                "method": "browser_download",
                "selector": selector,
                "suggestedFilename": download.suggested_filename,
                "path": str(target_path),
            }
        except Exception:
            continue

    return {"status": "not_found", "method": "quote_pdf_discovery", "reason": "No quote PDF link or download action found."}


def _quote_pdf_download_selectors() -> list[str]:
    return [
        "a:has-text('Download quote')",
        "button:has-text('Download quote')",
        "a:has-text('Download PDF')",
        "button:has-text('Download PDF')",
        "a:has-text('Quote PDF')",
        "button:has-text('Quote PDF')",
        "a:has-text('Quotation PDF')",
        "button:has-text('Quotation PDF')",
        "a:has-text('Generate Quotation PDF')",
        "button:has-text('Generate Quotation PDF')",
        "a[download]",
        "button[download]",
    ]


def _cloudinary_pdf_preview_url(url: str | None) -> str | None:
    if not url or "/image/upload/" not in url:
        return None
    base = url.replace("/image/upload/", "/image/upload/f_jpg/")
    if base.lower().endswith(".pdf"):
        return f"{base[:-4]}.jpg"
    return f"{base}.jpg"
