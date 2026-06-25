from __future__ import annotations

import hashlib
import re


SECRET_PATTERNS = [
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
    re.compile(r"(password|token|secret|authorization)\s*=\s*['\"][^'\"]*['\"]", re.IGNORECASE),
    re.compile(r"(<input[^>]+type=['\"]password['\"][^>]*value=)['\"][^'\"]*['\"]", re.IGNORECASE),
]


def sanitize_dom(raw_dom: str, max_length: int = 20_000) -> str:
    sanitized = _focus_interactive_dom(raw_dom)
    sanitized = SECRET_PATTERNS[0].sub("[email-redacted]", sanitized)
    sanitized = SECRET_PATTERNS[1].sub(lambda match: f"{match.group(1)}=\"[redacted]\"", sanitized)
    sanitized = SECRET_PATTERNS[2].sub(lambda match: f"{match.group(1)}\"[redacted]\"", sanitized)
    return sanitized[:max_length]


def _focus_interactive_dom(raw_dom: str) -> str:
    cleaned = re.sub(r"<script\b[^>]*>.*?</script>", " ", raw_dom, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<style\b[^>]*>.*?</style>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    forms = re.findall(r"<form\b[^>]*>.*?</form>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if forms:
        return "\n".join(forms)
    main = re.search(r"<main\b[^>]*>.*?</main>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if main:
        return main.group(0)
    body = re.search(r"<body\b[^>]*>.*?</body>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    return body.group(0) if body else cleaned


def fingerprint(value: str) -> str:
    return f"sha256:{hashlib.sha256(value.encode('utf-8')).hexdigest()[:8]}"


def visible_labels_from_dom(sanitized_dom: str) -> list[str]:
    labels = re.findall(r"<label[^>]*>(.*?)</label>", sanitized_dom, flags=re.IGNORECASE | re.DOTALL)
    return [" ".join(label.split()) for label in labels if " ".join(label.split())]
