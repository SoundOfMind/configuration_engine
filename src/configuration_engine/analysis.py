from __future__ import annotations

from dataclasses import dataclass

from configuration_engine.recommendation import Recommendation


@dataclass(frozen=True, slots=True)
class Analysis:
    """Analysis of a device."""

    device: str
    manufacturer: str
    model: str
    recommendations: list[Recommendation]
