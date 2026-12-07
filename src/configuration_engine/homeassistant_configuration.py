from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HomeAssistantConfiguration:
    """Home Assistant connection configuration."""

    auto: bool = True
    host: str = ""
    port: int = 80
