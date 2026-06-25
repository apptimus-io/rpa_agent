from __future__ import annotations

from dataclasses import dataclass
from math import sqrt


@dataclass(frozen=True)
class QuoteAnomalyResult:
    is_anomaly: bool
    z_score: float
    mean: float
    standard_deviation: float
    sample_size: int


def quote_anomaly(premium: float, portal_premiums: list[float], threshold: float = 3.0) -> QuoteAnomalyResult:
    clean_samples = [float(value) for value in portal_premiums if float(value) >= 0]
    if len(clean_samples) < 2:
        return QuoteAnomalyResult(
            is_anomaly=False,
            z_score=0.0,
            mean=clean_samples[0] if clean_samples else 0.0,
            standard_deviation=0.0,
            sample_size=len(clean_samples),
        )

    mean = sum(clean_samples) / len(clean_samples)
    variance = sum((value - mean) ** 2 for value in clean_samples) / len(clean_samples)
    standard_deviation = sqrt(variance)
    if standard_deviation == 0:
        return QuoteAnomalyResult(
            is_anomaly=False,
            z_score=0.0,
            mean=mean,
            standard_deviation=0.0,
            sample_size=len(clean_samples),
        )

    z_score = abs((float(premium) - mean) / standard_deviation)
    return QuoteAnomalyResult(
        is_anomaly=z_score > threshold,
        z_score=z_score,
        mean=mean,
        standard_deviation=standard_deviation,
        sample_size=len(clean_samples),
    )
