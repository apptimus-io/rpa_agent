from __future__ import annotations


ESCALATION_THRESHOLD = 70.0


def should_escalate(confidence_score: float, threshold: float = ESCALATION_THRESHOLD) -> bool:
    return confidence_score < threshold


def confidence_for_dom_mode(mode: str) -> float:
    if mode == "cache_hit":
        return 98.0
    if mode == "approved_version":
        return 100.0
    if mode == "first_observation_stored":
        return 100.0
    if mode in {"changed_pending_review", "escalation_required"}:
        return 0.0
    return 50.0
