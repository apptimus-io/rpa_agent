from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CaptchaDetection:
    detected: bool
    provider: str
    evidence: list[str]


CAPTCHA_PATTERNS = [
    ("recaptcha", re.compile(r"\b(g-recaptcha|recaptcha|google\.com/recaptcha)\b", re.IGNORECASE)),
    ("hcaptcha", re.compile(r"\b(hcaptcha|h-captcha|hcaptcha\.com)\b", re.IGNORECASE)),
    ("turnstile", re.compile(r"\b(cf-turnstile|challenges\.cloudflare|turnstile)\b", re.IGNORECASE)),
    ("generic", re.compile(r"\b(captcha|verify you are human|human verification|i'?m not a robot|security challenge)\b", re.IGNORECASE)),
]


def detect_captcha(sanitized_dom: str, visible_labels: list[str] | None = None) -> CaptchaDetection:
    source = "\n".join([sanitized_dom, *(visible_labels or [])])
    evidence: list[str] = []

    for provider, pattern in CAPTCHA_PATTERNS:
        match = pattern.search(source)
        if match:
            evidence.append(match.group(0)[:80])
            return CaptchaDetection(detected=True, provider=provider, evidence=evidence)

    return CaptchaDetection(detected=False, provider="none", evidence=[])
