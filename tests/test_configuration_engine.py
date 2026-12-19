from __future__ import annotations

from pathlib import Path

import pytest

import configuration_engine.configuration_engine as engine_module
from configuration_engine.backend_configuration import BackendConfiguration
from configuration_engine.configuration import Configuration
from configuration_engine.configuration_engine import ConfigurationEngine
from configuration_engine.credentials import MqttCredentials
from configuration_engine.device_definition import DeviceDefinition
from configuration_engine.device_info import DeviceInfo
from configuration_engine.device_snapshot import DeviceSnapshot
from configuration_engine.device_summary import DeviceSummary
from configuration_engine.mqtt_configuration import MqttConfiguration


class FakeBackend:
    def __init__(self, device_lists: list[list[DeviceSummary]]) -> None:
        self._device_lists = iter(device_lists)
        self.device_calls = 0
        self.snapshot_calls: list[str] = []
        self.snapshot_vendors: list[str] = []
        self.snapshot_models: list[str] = []

    def devices(self, timeout: float = 45.0) -> list[DeviceSummary]:
        del timeout
        self.device_calls += 1
        return next(self._device_lists)

    def info(
        self,
        device: str,
        timeout: float = 45.0,
    ) -> DeviceInfo:
        del timeout
        return DeviceInfo(
            friendly_name=device,
            ieee_address="0x1234",
            manufacturer="Test",
            model_id="TEST",
            firmware="1.0",
            network_address=1234,
            power_source="Mains (single phase)",
            type="Router",
            supported=True,
            interview_state="SUCCESSFUL",
        )

    def definition(
        self,
        device: str,
        timeout: float = 45.0,
    ) -> DeviceDefinition:
        del device, timeout
        raise NotImplementedError

    def set_property(
        self,
        device: str,
        property_name: str,
        value: object,
        timeout: float = 45.0,
    ) -> None:
        del device, property_name, value, timeout
        raise NotImplementedError

    def snapshot(
        self,
        device_id: str,
        vendor: str,
        model: str,
        timeout: float = 45.0,
    ) -> DeviceSnapshot:
        del timeout
        self.snapshot_calls.append(device_id)
        self.snapshot_vendors.append(vendor)
        self.snapshot_models.append(model)
        return DeviceSnapshot(
            backend="zigbee2mqtt",
            device_id=device_id,
            model="",
            values={},
        )


def _device(name: str) -> DeviceSummary:
    return DeviceSummary(
        friendly_name=name,
        ieee_address="0x1234",
        manufacturer="Test",
        model_id="TEST",
        firmware=None,
    )


def test_from_configuration_rejects_unsupported_backend() -> None:
    configuration = Configuration(
        backend=BackendConfiguration(
            name="unsupported",
        ),
        mqtt=MqttConfiguration(
            host="localhost",
        ),
    )

    with pytest.raises(
        ValueError,
        match=r"Unsupported backend: unsupported",
    ):
        ConfigurationEngine.from_configuration(configuration)


def test_snapshot_uses_current_device_inventory() -> None:
    backend = FakeBackend([[_device("Theater Front")]])
    engine = ConfigurationEngine(backend)

    snapshot = engine.snapshot("Theater Front")
    snapshot = engine.snapshot("Theater Front")

    assert snapshot.device_id == "Theater Front"
    assert backend.device_calls == 1
    assert backend.snapshot_calls == [
        "Theater Front",
        "Theater Front",
    ]
    assert backend.snapshot_vendors == [
        "Test",
        "Test",
    ]
    assert backend.snapshot_models == [
        "TEST",
        "TEST",
    ]


def test_device_compliance_rejects_ambiguous_manufacturer() -> None:
    devices = [
        DeviceSummary(
            friendly_name="Device One",
            ieee_address="0x1234",
            manufacturer="Manufacturer A",
            model_id="SHARED_MODEL",
            firmware=None,
        ),
        DeviceSummary(
            friendly_name="Device Two",
            ieee_address="0x5678",
            manufacturer="Manufacturer B",
            model_id="SHARED_MODEL",
            firmware=None,
        ),
    ]

    engine = ConfigurationEngine(FakeBackend([devices]))

    engine.devices()

    compliance = engine.devices_compliant["SHARED_MODEL"]

    assert compliance.valid is False
    assert compliance.manufacturer == "Manufacturer A"


def test_info_returns_device_information() -> None:
    backend = FakeBackend([[_device("Theater Front")]])
    engine = ConfigurationEngine(backend)

    info = engine.info("Theater Front")

    assert info.friendly_name == "Theater Front"
    assert info.ieee_address == "0x1234"
    assert info.manufacturer == "Test"
    assert info.model_id == "TEST"
    assert info.firmware == "1.0"
    assert info.network_address == 1234
    assert info.power_source == "Mains (single phase)"
    assert info.type == "Router"
    assert info.supported is True
    assert info.interview_state == "SUCCESSFUL"


def test_snapshot_refreshes_inventory_when_device_is_missing() -> None:
    backend = FakeBackend(
        [
            [_device("Theater Back")],
            [_device("Theater Front"), _device("Theater Back")],
        ]
    )
    engine = ConfigurationEngine(backend)

    snapshot = engine.snapshot("Theater Front")

    assert snapshot.device_id == "Theater Front"
    assert backend.device_calls == 2
    assert backend.snapshot_calls == ["Theater Front"]
    assert backend.snapshot_vendors == ["Test"]
    assert backend.snapshot_models == ["TEST"]


def test_snapshot_reports_device_missing_after_refresh() -> None:
    backend = FakeBackend(
        [
            [_device("Theater Back")],
            [_device("Theater Back")],
        ]
    )
    engine = ConfigurationEngine(backend)

    with pytest.raises(
        ValueError,
        match=r'Device "Theater Front" was not found in the Zigbee2MQTT device list\.',
    ):
        engine.snapshot("Theater Front")

    assert backend.device_calls == 2
    assert backend.snapshot_calls == []


def test_devices_refreshes_cached_inventory() -> None:
    backend = FakeBackend(
        [
            [_device("Theater Front")],
            [_device("Theater Back")],
        ]
    )
    engine = ConfigurationEngine(backend)

    first = engine.devices()
    second = engine.devices()

    assert [device.friendly_name for device in first] == ["Theater Front"]
    assert [device.friendly_name for device in second] == ["Theater Back"]
    assert backend.device_calls == 2


def test_from_file_loads_credentials_separately(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configuration_path = tmp_path / "config.yaml"
    configuration_path.touch()

    credentials_path = tmp_path / "credentials.yaml"
    credentials_path.touch()

    configuration = Configuration(
        backend=BackendConfiguration(name="zigbee2mqtt"),
        mqtt=MqttConfiguration(host="192.168.1.24"),
    )
    credentials = MqttCredentials(
        username="mqtt_user",
        password="mqtt_password",
    )
    backend = FakeBackend([[]])
    received: dict[str, object] = {}

    monkeypatch.setattr(
        engine_module.ConfigurationLoader,
        "load",
        lambda path: configuration,
    )
    monkeypatch.setattr(
        engine_module,
        "credentials_file",
        lambda directory: credentials_path,
    )
    monkeypatch.setattr(
        engine_module.CredentialsLoader,
        "load",
        lambda path: credentials,
    )

    def fake_create_backend(
        config: Configuration,
        configuration_path: Path | None = None,
        *,
        credentials: MqttCredentials | None = None,
    ) -> FakeBackend:
        received["configuration"] = config
        received["configuration_path"] = configuration_path
        received["credentials"] = credentials
        return backend

    monkeypatch.setattr(engine_module, "create_backend", fake_create_backend)

    engine = ConfigurationEngine.from_file(configuration_path)

    assert engine is not None
    assert received["configuration"] is configuration
    assert received["configuration_path"] == configuration_path
    assert received["credentials"] == credentials
    assert configuration.mqtt.host == "192.168.1.24"
