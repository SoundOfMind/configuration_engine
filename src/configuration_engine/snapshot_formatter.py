from __future__ import annotations

from configuration_engine.device_info import DeviceInfo
from configuration_engine.device_snapshot import DeviceSnapshot


class SnapshotFormatter:
    """Formats device snapshots for display."""

    @staticmethod
    def format(
        info: DeviceInfo,
        snapshot: DeviceSnapshot,
    ) -> str:
        lines: list[str] = []

        lines.append(f"Backend      : {snapshot.backend}")
        lines.append(f"Device       : {snapshot.device_id}")
        lines.append(f"Manufacturer : {info.manufacturer}")
        lines.append(f"Model        : {info.model_id}")

        lines.append("")
        lines.append("Properties")
        lines.append("----------")

        for name in sorted(snapshot.values):
            value = snapshot.values[name]
            lines.append(f"{name:<35} {value}")

        return "\n".join(lines)
