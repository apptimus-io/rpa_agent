from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable

from .backend_client import BackendClient
from .config import load_config
from .contracts import PortalJobPayload
from .retry import retry_decision, safe_failure_message
from .runner import AgentRunner

JobRunner = Callable[[dict], Awaitable[dict]]


async def run_once(raw_payload: dict) -> dict:
    config = load_config()
    backend = BackendClient(config)
    runner = AgentRunner(config, backend)
    payload = PortalJobPayload.from_backend(raw_payload)

    for attempt in range(1, config.max_job_attempts + 1):
        try:
            result = await runner.run_job(raw_payload)
            if result.get("status") in {"failed", "escalated"}:
                reason = str(result.get("reason") or result.get("error") or result.get("status") or "Agent stopped before completion.")
                backend.mark_job_failure(
                    payload.portal_job_id,
                    reason,
                    terminal=True,
                    status="escalated" if result.get("status") == "escalated" else "failed",
                )
            return result
        except Exception as error:
            decision = retry_decision(attempt, config.max_job_attempts, config.retry_backoff_base_seconds)
            if decision.exhausted:
                backend.mark_job_failure(payload.portal_job_id, safe_failure_message(error), terminal=True, status="failed")
                return {
                    "status": "failed",
                    "jobId": payload.portal_job_id,
                    "attempts": attempt,
                    "error": safe_failure_message(error),
                }
            await asyncio.sleep(decision.delay_seconds)

    return {"status": "failed", "jobId": payload.portal_job_id, "attempts": config.max_job_attempts}


async def run_many(raw_payloads: list[dict], runner: JobRunner = run_once, concurrency: int | None = None) -> list[dict]:
    config = load_config()
    max_concurrency = max(1, concurrency or config.worker_concurrency)
    semaphore = asyncio.Semaphore(max_concurrency)

    async def run_limited(raw_payload: dict) -> dict:
        async with semaphore:
            return await runner(raw_payload)

    return await asyncio.gather(*(run_limited(payload) for payload in raw_payloads))


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m brokerflow_agent.worker '<portal-job-json-or-json-array>'")
    payload = json.loads(sys.argv[1])
    result = asyncio.run(run_many(payload) if isinstance(payload, list) else run_once(payload))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
