from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from configuration_engine.analysis import Analysis
from configuration_engine.backend import Backend
from configuration_engine.backend_factory import create_backend
from configuration_engine.configuration import Configuration
from configuration_engine.configuration_loader import ConfigurationLoader
from configuration_engine.configuration_paths import credentials_file
from configuration_engine.credentials import MqttCredentials
from configuration_engine.credentials_loader import CredentialsLoader
from configuration_engine.device_compliance import DeviceCompliance
from configuration_engine.device_definition import DeviceDefinition
from configuration_engine.device_info import DeviceInfo
from configuration_engine.device_snapshot import DeviceSnapshot
from configuration_engine.device_summary import DeviceSummary
from configuration_engine.profile import Profile
from configuration_engine.profile_applier import ProfileApplier
from configuration_engine.profile_difference import (
    ProfileApplyResult,
    ProfileDifference,
)
from configuration_engine.profile_filter import ProfileFilter
from configuration_engine.property_filter import PropertyFilter


class ConfigurationEngine:
    """High-level interface to the Configuration Engine."""

    @classmethod
    def from_file(
        cls,
        path: str | Path,
    ) -> ConfigurationEngine:
        """Create an engine from a configuration file."""

        configuration_path = Path(path)
        configuration = ConfigurationLoader.load(configuration_path)

        credentials_path = credentials_file(configuration_path.parent)
        credentials = MqttCredentials()

        if credentials_path.is_file():
            credentials = CredentialsLoader.load(credentials_path)

        return cls.from_configuration(
            configuration,
            credentials=credentials,
            configuration_path=configuration_path,
        )

    @classmethod
    def from_configuration(
        cls,
        configuration: Configuration,
        credentials: MqttCredentials | None = None,
        configuration_path: str | Path | None = None,
    ) -> ConfigurationEngine:
        """Create an engine from an existing Configuration object."""

        backend = create_backend(
            configuration,
            configuration_path=(
                Path(configuration_path) if configuration_path is not None else None
            ),
            credentials=credentials,
        )

        return cls(backend)

    def __init__(
        self,
        _backend: Backend,
    ) -> None:
        self._backend = _backend
        self._profile_applier = ProfileApplier(_backend)
        self._devices: list[DeviceSummary] | None = None
        self._devices_compliant: dict[str, DeviceCompliance] = {}

    def snapshot(
        self,
        device_id: str,
        timeout: float = 45.0,
    ) -> DeviceSnapshot:
        """Return the current state of a device."""

        _, snapshot = self.snapshot_with_info(device_id, timeout)
        return snapshot

    def snapshot_with_info(
        self,
        device_id: str,
        timeout: float = 45.0,
    ) -> tuple[DeviceInfo, DeviceSnapshot]:
        """Return device information and its current state."""

        info = self.info(device_id, timeout)

        snapshot = self._backend.snapshot(
            device_id,
            info.manufacturer,
            info.model_id,
            timeout,
        )

        return info, snapshot

    def capture(
        self,
        device_id: str,
        timeout: float = 45.0,
    ) -> Profile:
        """Capture a device configuration as a profile."""

        info = self.info(
            device_id,
            timeout,
        )

        snapshot = self._backend.snapshot(
            device_id,
            info.manufacturer,
            info.model_id,
            timeout,
        )

        definition = self.definition(
            device_id,
            timeout,
        )

        values = PropertyFilter().filter(
            definition,
            snapshot,
        )

        filtered_snapshot = DeviceSnapshot(
            backend=snapshot.backend,
            device_id=snapshot.device_id,
            model=snapshot.model,
            values=values,
        )

        return Profile.from_snapshot(
            filtered_snapshot,
            vendor=info.manufacturer,
            model=info.model_id,
        )

    def compare(
        self,
        device: str,
        profile: Profile,
        timeout: float = 45.0,
    ) -> ProfileDifference:
        """Compare a device with a profile."""

        current = Profile.from_snapshot(
            self.snapshot(
                device,
                timeout,
            )
        )

        return current.compare(profile)

    def apply(
        self,
        device: str,
        profile: Profile,
        timeout: float = 45.0,
        on_progress: Callable[[str], None] | None = None,
    ) -> ProfileApplyResult:
        """Apply a profile to a device."""

        current = self.capture(
            device,
            timeout,
        )

        info = self.info(
            device,
            timeout,
        )

        definition = self.definition(
            device,
            timeout,
        )

        if profile.version not in (0, 1):
            raise ValueError(
                f"Cannot apply profile: unsupported profile version {profile.version}."
            )

        if profile.vendor is None:
            raise ValueError("Cannot apply profile: profile vendor is unknown.")

        if profile.model is None:
            raise ValueError("Cannot apply profile: profile model is unknown.")

        if profile.model != info.model_id:
            raise ValueError(
                "Cannot apply profile: model mismatch: "
                f"profile={profile.model!r}, "
                f"device={info.model_id!r}."
            )

        if profile.version == 1 and profile.vendor != info.manufacturer:
            raise ValueError(
                "Cannot apply profile: vendor mismatch: "
                f"profile={profile.vendor!r}, "
                f"device={info.manufacturer!r}."
            )

        desired = ProfileFilter().filter(
            profile,
            definition,
        )

        return self._profile_applier.apply(
            device,
            current,
            desired,
            timeout,
            on_progress,
        )

    def info(
        self,
        device: str,
        timeout: float = 45.0,
    ) -> DeviceInfo:
        """Return information about a device."""

        self._require_device(
            device,
            timeout,
        )

        return self._backend.info(
            device,
            timeout,
        )

    @property
    def devices_available(self) -> tuple[DeviceSummary, ...]:
        """Return the current discovered-device inventory."""

        if self._devices is None:
            return ()

        return tuple(self._devices)

    @property
    def devices_compliant(self) -> Mapping[str, DeviceCompliance]:
        """Return manufacturer compliance by model ID."""

        return MappingProxyType(self._devices_compliant)

    def devices(
        self,
        timeout: float = 45.0,
    ) -> list[DeviceSummary]:
        """Refresh and return the available devices."""

        self._devices = sorted(
            self._backend.devices(timeout),
            key=lambda device: (device.friendly_name or device.ieee_address).casefold(),
        )

        self._refresh_devices_compliance()

        return self._devices

    def _refresh_devices_compliance(self) -> None:
        """Validate manufacturer consistency for each discovered model."""

        self._devices_compliant.clear()

        if self._devices is None:
            return

        for device in self._devices:
            if device.model_id in self._devices_compliant:
                compliance = self._devices_compliant[device.model_id]

                if compliance.valid and compliance.manufacturer != device.manufacturer:
                    self._devices_compliant[device.model_id] = DeviceCompliance(
                        manufacturer=compliance.manufacturer,
                        valid=False,
                    )
            else:
                self._devices_compliant[device.model_id] = DeviceCompliance(
                    manufacturer=device.manufacturer,
                    valid=True,
                )

    def definition(
        self,
        device: str,
        timeout: float = 45.0,
    ) -> DeviceDefinition:
        """Return the metadata for a device."""

        device_summary = self._require_device(
            device,
            timeout,
        )

        return self._backend.definition(
            device_summary.friendly_name,
            timeout,
        )

    def analyze(
        self,
        device_id: str,
        timeout: float = 45.0,
    ) -> Analysis:
        """Analyze a device."""

        definition = self.definition(
            device_id,
            timeout,
        )

        info, snapshot = self.snapshot_with_info(
            device_id,
            timeout,
        )

        recommendations = PropertyFilter().decisions(
            definition,
            snapshot,
        )

        return Analysis(
            device=device_id,
            manufacturer=info.manufacturer,
            model=info.model_id,
            recommendations=recommendations,
        )

    def _require_device(
        self,
        device_id: str,
        timeout: float,
    ) -> DeviceSummary:
        """Return a device from the current inventory, refreshing if necessary."""

        if self._devices is None:
            devices = self.devices(timeout)
        else:
            devices = self._devices

        for device in devices:
            if device.friendly_name == device_id:
                return device

        devices = self.devices(timeout)

        for device in devices:
            if device.friendly_name == device_id:
                return device

        raise ValueError(f'Device "{device_id}" was not found in the Zigbee2MQTT device list.')
