from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from configuration_engine.adapters.zigbee2mqtt.zigbee2mqtt_backend import (
    Zigbee2MqttBackend,
)
from configuration_engine.backend import Backend
from configuration_engine.configuration import Configuration
from configuration_engine.configuration_loader import ConfigurationLoader
from configuration_engine.credentials import MqttCredentials
from configuration_engine.mqtt import Zigbee2MqttClient


def create_backend(
    configuration: Configuration,
    configuration_path: Path | None = None,
    *,
    credentials: MqttCredentials | None = None,
) -> Backend:
    """Create the configured backend."""

    if configuration.backend.name != "zigbee2mqtt":
        raise ValueError(
            f"Unsupported backend: {configuration.backend.name}",
        )

    client = Zigbee2MqttClient(
        host=configuration.mqtt.host,
        port=configuration.mqtt.port,
        username=credentials.username if credentials is not None else None,
        password=credentials.password if credentials is not None else None,
    )

    try:
        client.connect()
    except (OSError, TimeoutError) as exc:
        raise RuntimeError(
            f"Unable to connect to the MQTT broker at "
            f"{configuration.mqtt.host}:{configuration.mqtt.port}. "
            "Check the MQTT settings in your configuration."
        ) from exc

    on_mqtt_get_property_discovered: Callable[[str, str, str], None] | None = None

    if configuration_path is not None:

        def persist_mqtt_get_property(
            vendor: str,
            model: str,
            property_name: str,
        ) -> None:
            ConfigurationLoader.update_mqtt_get_property(
                configuration_path,
                vendor,
                model,
                property_name,
            )

        on_mqtt_get_property_discovered = persist_mqtt_get_property

    return Zigbee2MqttBackend(
        client,
        configuration.mqtt_get_properties,
        on_mqtt_get_property_discovered,
    )
