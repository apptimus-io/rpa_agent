from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AgentConfig:
    backend_api_base_url: str
    internal_agent_token: str
    redis_url: str
    worker_concurrency: int
    max_job_attempts: int
    retry_backoff_base_seconds: float
    headless: bool
    screenshot_dir: str


def load_config() -> AgentConfig:
    return AgentConfig(
        backend_api_base_url=os.getenv("BACKEND_API_BASE_URL", "http://localhost:4000/api").rstrip("/"),
        internal_agent_token=os.getenv("INTERNAL_AGENT_TOKEN", ""),
        redis_url=os.getenv("REDIS_URL", "redis://localhost:6379"),
        worker_concurrency=int(os.getenv("AGENT_WORKER_CONCURRENCY", "1")),
        max_job_attempts=int(os.getenv("AGENT_MAX_JOB_ATTEMPTS", "3")),
        retry_backoff_base_seconds=float(os.getenv("AGENT_RETRY_BACKOFF_BASE_SECONDS", "2")),
        headless=_bool(os.getenv("AGENT_HEADLESS"), True),
        screenshot_dir=os.getenv("AGENT_SCREENSHOT_DIR", ".agent-artifacts/screenshots"),
    )
