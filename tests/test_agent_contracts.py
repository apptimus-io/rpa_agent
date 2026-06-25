import unittest
import asyncio
import inspect
import tempfile
import urllib.error
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from brokerflow_agent.config import AgentConfig
from brokerflow_agent.anomaly import quote_anomaly
from brokerflow_agent.captcha import detect_captcha
from brokerflow_agent.confidence import ESCALATION_THRESHOLD, confidence_for_dom_mode, should_escalate
from brokerflow_agent.contracts import AgentActionLog, AgentQuoteResult, PortalJobPayload, ScreenshotUploadContract
from brokerflow_agent.dom import fingerprint, sanitize_dom, visible_labels_from_dom
from brokerflow_agent.portals.registry import resolve_portal_rules
from brokerflow_agent.portals.template import NewPortalTemplate
from brokerflow_agent.retry import retry_decision, safe_failure_message
from brokerflow_agent.screenshots import ScreenshotCapture, screenshot_path, screenshot_public_id, upload_screenshot_to_cloudinary
from brokerflow_agent.worker import run_many


class AgentContractTests(unittest.TestCase):
    def test_portal_job_payload_parses_backend_shape(self):
        payload = PortalJobPayload.from_backend({
            "payloadVersion": "v1",
            "portalJobId": "JOB-1",
            "submissionId": "SUB-1",
            "portalId": "por_seed_motor",
            "portalName": "Motor Portal",
            "portalLoginUrl": "https://portal.example.test/login",
            "customerId": "cus_1",
            "documentUrls": ["https://example.test/document.pdf"],
        })

        self.assertEqual(payload.payload_version, "v1")
        self.assertEqual(payload.portal_login_url, "https://portal.example.test/login")
        self.assertEqual(payload.to_backend()["documentUrls"], ["https://example.test/document.pdf"])

    def test_payload_rejects_missing_document_urls(self):
        with self.assertRaises(ValueError):
            PortalJobPayload.from_backend({
                "payloadVersion": "v1",
                "portalJobId": "JOB-1",
                "submissionId": "SUB-1",
                "portalId": "por_seed_motor",
                "customerId": "cus_1",
            })

    def test_dom_sanitizer_redacts_password_and_email(self):
        raw = '<form><input type="password" value="secret" /><label>Email</label>user@example.test</form>'
        sanitized = sanitize_dom(raw)

        self.assertNotIn("secret", sanitized)
        self.assertNotIn("user@example.test", sanitized)
        self.assertIn("[email-redacted]", sanitized)

    def test_dom_labels_and_fingerprint(self):
        sanitized = "<form><label>Vehicle count</label><input /></form>"

        self.assertEqual(visible_labels_from_dom(sanitized), ["Vehicle count"])
        self.assertTrue(fingerprint(sanitized).startswith("sha256:"))

    def test_pilot_portal_rules_registered(self):
        self.assertEqual(resolve_portal_rules("por_seed_motor").portal_id, "por_seed_motor")
        self.assertEqual(resolve_portal_rules("por_seed_property").portal_id, "por_seed_property")

    def test_unknown_portal_uses_generic_rules(self):
        rules = resolve_portal_rules("por_custom")

        self.assertEqual(rules.portal_id, "por_custom")
        self.assertTrue(inspect.iscoroutinefunction(rules.login))

    def test_pilot_portal_rules_expose_health_checks(self):
        self.assertTrue(inspect.iscoroutinefunction(resolve_portal_rules("por_seed_motor").health_check))
        self.assertTrue(inspect.iscoroutinefunction(resolve_portal_rules("por_seed_property").health_check))

    def test_new_portal_template_exposes_required_rule_methods(self):
        template = NewPortalTemplate()

        self.assertEqual(template.portal_id, "replace_with_portal_id")
        self.assertTrue(inspect.iscoroutinefunction(template.login))
        self.assertTrue(inspect.iscoroutinefunction(template.fill_submission))
        self.assertTrue(inspect.iscoroutinefunction(template.upload_documents))
        self.assertTrue(inspect.iscoroutinefunction(template.extract_quote))
        self.assertTrue(inspect.iscoroutinefunction(template.health_check))

    def test_confidence_threshold_escalates_below_70(self):
        self.assertEqual(ESCALATION_THRESHOLD, 70.0)
        self.assertFalse(should_escalate(70.0))
        self.assertTrue(should_escalate(69.9))
        self.assertEqual(confidence_for_dom_mode("cache_hit"), 98.0)
        self.assertEqual(confidence_for_dom_mode("approved_version"), 100.0)
        self.assertEqual(confidence_for_dom_mode("first_observation_stored"), 100.0)
        self.assertEqual(confidence_for_dom_mode("changed_pending_review"), 0.0)
        self.assertEqual(confidence_for_dom_mode("escalation_required"), 0.0)
        self.assertTrue(should_escalate(confidence_for_dom_mode("unknown")))

    def test_agent_action_log_serializes_backend_shape(self):
        action = AgentActionLog(
            action_type="dom_match",
            confidence_score=88.5,
            status="success",
            action_payload={"mode": "cache_hit"},
        )

        payload = action.to_backend()

        self.assertEqual(payload["actionType"], "dom_match")
        self.assertEqual(payload["confidenceScore"], 88.5)
        self.assertEqual(payload["actionPayload"], {"mode": "cache_hit"})
        self.assertIsNone(payload["beforeScreenshotUrl"])

    def test_agent_quote_result_serializes_backend_shape(self):
        quote = AgentQuoteResult.from_portal_result({
            "premium": 1250,
            "currency": "usd",
            "quoteReference": "MOTOR-JOB-1",
        })

        payload = quote.to_backend()

        self.assertEqual(payload["premium"], 1250.0)
        self.assertEqual(payload["currency"], "USD")
        self.assertEqual(payload["quoteReference"], "MOTOR-JOB-1")

    def test_agent_quote_rejects_incomplete_result(self):
        with self.assertRaises(ValueError):
            AgentQuoteResult.from_portal_result({"currency": "USD"})

    def test_screenshot_path_sanitizes_job_and_step(self):
        config = AgentConfig(
            backend_api_base_url="http://localhost:4000/api",
            internal_agent_token="token",
            redis_url="redis://localhost:6379",
            worker_concurrency=1,
            max_job_attempts=3,
            retry_backoff_base_seconds=2,
            headless=True,
            screenshot_dir=".agent-artifacts/screenshots",
        )

        path = screenshot_path(config, "../JOB 1", "before", "fill/customer form")

        self.assertEqual(screenshot_public_id("../JOB 1", "before", "fill/customer form"), "JOB-1-before-fill-customer-form")
        self.assertNotIn("..", str(path))
        self.assertTrue(str(path).endswith("JOB-1-before-fill-customer-form.png"))

    def test_screenshot_upload_contract_exposes_safe_metadata(self):
        contract = ScreenshotUploadContract.from_backend({
            "configured": True,
            "cloudName": "demo-cloud",
            "apiKey": "api-key",
            "uploadPreset": "preset",
            "folder": "jobs/JOB-1/screenshots/before",
            "publicId": "JOB-1-before-fill",
            "timestamp": 123,
            "signature": "signature-secret",
            "resourceType": "image",
        })

        safe = contract.safe_metadata()

        self.assertEqual(safe["publicId"], "JOB-1-before-fill")
        self.assertNotIn("apiKey", safe)
        self.assertNotIn("signature", safe)

    def test_unconfigured_screenshot_upload_is_safe_noop(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shot.png"
            path.write_bytes(b"fake-png")
            capture = ScreenshotCapture(stage="before", path=str(path), public_id="JOB-1-before-fill")
            contract = ScreenshotUploadContract.from_backend({
                "configured": False,
                "folder": "jobs/JOB-1/screenshots/before",
                "publicId": "JOB-1-before-fill",
                "timestamp": 123,
                "signature": "placeholder-signature",
                "resourceType": "image",
            })

            result = upload_screenshot_to_cloudinary(capture, contract)

            self.assertFalse(result.uploaded)
            self.assertEqual(result.status, "not_configured")
            self.assertNotIn("signature", result.safe_metadata())

    def test_cloudinary_screenshot_upload_400_is_safe_noop(self):
        class FakeHttpError(urllib.error.HTTPError):
            def read(self):
                return b'{"error":{"message":"Bad request"}}'

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shot.png"
            path.write_bytes(b"fake-png")
            capture = ScreenshotCapture(stage="before", path=str(path), public_id="JOB-1-before-fill")
            contract = ScreenshotUploadContract.from_backend({
                "configured": True,
                "cloudName": "demo-cloud",
                "apiKey": "api-key",
                "folder": "jobs/JOB-1/screenshots/before",
                "publicId": "JOB-1-before-fill",
                "timestamp": 123,
                "signature": "signature-secret",
                "resourceType": "image",
            })

            with patch("urllib.request.urlopen", side_effect=FakeHttpError("https://example.test", 400, "Bad Request", {}, None)):
                result = upload_screenshot_to_cloudinary(capture, contract)

            self.assertFalse(result.uploaded)
            self.assertTrue(result.status.startswith("upload_failed_400"))

    def test_retry_policy_uses_exponential_backoff_until_exhausted(self):
        first = retry_decision(attempt=1, max_attempts=3, base_delay_seconds=2)
        second = retry_decision(attempt=2, max_attempts=3, base_delay_seconds=2)
        final = retry_decision(attempt=3, max_attempts=3, base_delay_seconds=2)

        self.assertTrue(first.should_retry)
        self.assertEqual(first.delay_seconds, 2)
        self.assertTrue(second.should_retry)
        self.assertEqual(second.delay_seconds, 4)
        self.assertFalse(final.should_retry)
        self.assertTrue(final.exhausted)
        self.assertEqual(final.delay_seconds, 0)

    def test_failure_message_is_single_line_and_limited(self):
        message = safe_failure_message(RuntimeError("failed\n" + ("x" * 600)))

        self.assertNotIn("\n", message)
        self.assertLessEqual(len(message), 500)

    def test_run_many_respects_concurrency_limit(self):
        active = 0
        max_active = 0

        async def fake_runner(payload):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return {"jobId": payload["portalJobId"], "status": "completed"}

        payloads = [
            {
                "payloadVersion": "v1",
                "portalJobId": f"JOB-{index}",
                "submissionId": "SUB-1",
                "portalId": "por_seed_motor",
                "customerId": "cus_1",
                "documentUrls": [],
            }
            for index in range(5)
        ]

        results = asyncio.run(run_many(payloads, runner=fake_runner, concurrency=2))

        self.assertEqual(len(results), 5)
        self.assertLessEqual(max_active, 2)

    def test_quote_anomaly_flags_three_standard_deviations(self):
        normal = quote_anomaly(1030, [980, 1000, 1020, 1040, 1060])
        outlier = quote_anomaly(1500, [980, 1000, 1020, 1040, 1060])
        too_few = quote_anomaly(1500, [1000])

        self.assertFalse(normal.is_anomaly)
        self.assertTrue(outlier.is_anomaly)
        self.assertGreater(outlier.z_score, 3)
        self.assertFalse(too_few.is_anomaly)

    def test_captcha_detection_routes_to_human_escalation(self):
        recaptcha = detect_captcha('<div class="g-recaptcha"></div>', ["I'm not a robot"])
        normal = detect_captcha("<form><label>Vehicle count</label></form>", ["Vehicle count"])

        self.assertTrue(recaptcha.detected)
        self.assertEqual(recaptcha.provider, "recaptcha")
        self.assertFalse(normal.detected)


if __name__ == "__main__":
    unittest.main()
