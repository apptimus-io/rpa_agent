from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RetryDecision:
    attempt: int
    should_retry: bool
    exhausted: bool
    delay_seconds: float


def retry_decision(attempt: int, max_attempts: int, base_delay_seconds: float) -> RetryDecision:
    if attempt < 1:
        raise ValueError("attempt must be at least 1.")
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")
    if base_delay_seconds < 0:
        raise ValueError("base_delay_seconds must not be negative.")

    exhausted = attempt >= max_attempts
    return RetryDecision(
        attempt=attempt,
        should_retry=not exhausted,
        exhausted=exhausted,
        delay_seconds=0 if exhausted else base_delay_seconds * (2 ** (attempt - 1)),
    )


def safe_failure_message(error: Exception) -> str:
    return str(error).replace("\n", " ")[:500]
