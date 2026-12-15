from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DeviceCompliance:
    """Manufacturer consistency information for a discovered device model."""

    manufacturer: str
    valid: bool
