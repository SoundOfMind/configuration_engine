from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from configuration_engine.configuration_paths import (
    default_configuration_directory,
    location_file,
)
from configuration_engine.mqtt.zigbee2mqtt_client import Zigbee2MqttClient


@dataclass(frozen=True, slots=True)
class MqttSettings:
    """Validated MQTT connection settings."""

    host: str
    port: int
    username: str
    password: str


def validate_mqtt_settings(
    host: str,
    port: str,
    username: str,
    password: str,
) -> MqttSettings:
    """Validate MQTT settings and return them as a typed value."""

    if not host.strip():
        raise ValueError("MQTT host is required.")

    try:
        port_number = int(port)
    except ValueError as exc:
        raise ValueError("MQTT port must be a number.") from exc

    if not 1 <= port_number <= 65535:
        raise ValueError("MQTT port must be between 1 and 65535.")

    if not username.strip():
        raise ValueError("MQTT username is required.")

    if not password:
        raise ValueError("MQTT password is required.")

    return MqttSettings(
        host=host,
        port=port_number,
        username=username,
        password=password,
    )


def test_mqtt_connection(
    host: str,
    port: int,
    username: str,
    password: str,
) -> None:
    """Test the MQTT connection using the supplied settings."""

    client = Zigbee2MqttClient(
        host=host,
        port=port,
        username=username,
        password=password,
    )

    try:
        client.connect()
    except (OSError, TimeoutError) as exc:
        raise RuntimeError(
            f"Unable to connect to the MQTT broker at {host}:{port}. Check the MQTT settings."
        ) from exc
    finally:
        if client.is_connected:
            client.disconnect()


def test_zigbee2mqtt_connection(
    host: str,
    port: int,
    username: str,
    password: str,
    timeout: float = 5.0,
) -> None:
    """Test whether Zigbee2MQTT is responding through the MQTT broker."""

    client = Zigbee2MqttClient(
        host=host,
        port=port,
        username=username,
        password=password,
    )

    try:
        client.connect()

        try:
            payload = client.wait_for_message(
                "zigbee2mqtt/bridge/state",
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise RuntimeError(
                "Connected to the MQTT broker, but Zigbee2MQTT did not respond."
            ) from exc

        try:
            response = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Zigbee2MQTT returned an invalid bridge status response.") from exc

        if not isinstance(response, dict) or response.get("state") != "online":
            raise RuntimeError("Zigbee2MQTT responded, but its bridge status is not online.")

    except ConnectionError as exc:
        raise RuntimeError(str(exc)) from exc

    except (OSError, TimeoutError) as exc:
        raise RuntimeError(
            f"Unable to connect to the MQTT broker at {host}:{port}. Check the MQTT settings."
        ) from exc

    finally:
        if client.is_connected:
            client.disconnect()


def write_location_pointer(directory: Path) -> None:
    """Make the selected configuration directory active."""

    pointer = location_file()
    default_directory = default_configuration_directory()

    if directory == default_directory:
        if pointer.exists():
            pointer.unlink()
        return

    pointer.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temporary = pointer.with_suffix(f"{pointer.suffix}.tmp")

    try:
        with temporary.open(
            "w",
            encoding="utf-8",
        ) as file:
            yaml.safe_dump(
                {"configuration_directory": str(directory)},
                file,
                sort_keys=False,
            )

        temporary.replace(pointer)

    finally:
        if temporary.exists():
            temporary.unlink()
