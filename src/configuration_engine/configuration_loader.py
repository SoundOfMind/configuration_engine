from __future__ import annotations

import os
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import yaml

from configuration_engine.backend_configuration import BackendConfiguration
from configuration_engine.configuration import Configuration
from configuration_engine.file_utils import (
    make_read_only,
    require_read_only,
    write_atomic,
    write_backup,
)
from configuration_engine.homeassistant_configuration import (
    HomeAssistantConfiguration,
)
from configuration_engine.locks import FileLock
from configuration_engine.mqtt_configuration import MqttConfiguration

CURRENT_CONFIG_VERSION = 1


class ConfigurationLoader:
    """Loads and persists application configuration."""

    @staticmethod
    def load(path: str | Path) -> Configuration:
        """Load application configuration, migrating older versions if needed."""

        configuration_path = Path(path)

        with FileLock(ConfigurationLoader._lock_path(configuration_path)):
            document = ConfigurationLoader._read_document(configuration_path)
            document = ConfigurationLoader._migrate_document(
                configuration_path,
                document,
            )

        return ConfigurationLoader._from_document(document)

    @staticmethod
    def _migrate_document(
        path: Path,
        document: dict[str, Any],
    ) -> dict[str, Any]:
        """Add the current version to legacy configuration documents."""

        version = document.get("config_version", 1)

        if isinstance(version, bool) or not isinstance(version, int):
            raise TypeError("'config_version' must be an integer.")

        if version > CURRENT_CONFIG_VERSION:
            raise ValueError(
                f"Configuration version {version} is newer than "
                f"supported version {CURRENT_CONFIG_VERSION}."
            )

        if version < 1:
            raise ValueError(f"Unsupported configuration version: {version}.")

        if "config_version" in document:
            return document

        migrated = {
            "config_version": CURRENT_CONFIG_VERSION,
            **document,
        }

        migrated.setdefault(
            "homeassistant",
            {
                "auto": True,
                "host": "",
                "port": 80,
            },
        )

        ConfigurationLoader._validate_document(migrated)
        ConfigurationLoader._write_backup(path)
        ConfigurationLoader._write_document(path, migrated)

        return migrated

    @staticmethod
    def create(
        path: str | Path,
        configuration: Configuration,
    ) -> None:
        """Create a new application configuration."""

        configuration_path = Path(path)

        if configuration_path.exists():
            raise FileExistsError(configuration_path)

        configuration_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        document = ConfigurationLoader._to_document(configuration)

        with FileLock(
            ConfigurationLoader._lock_path(configuration_path),
        ):
            if configuration_path.exists():
                raise FileExistsError(configuration_path)

            ConfigurationLoader._write_document(
                configuration_path,
                document,
            )

    @staticmethod
    def save(
        path: str | Path,
        configuration: Configuration,
    ) -> None:
        """Persist application configuration as an atomic, protected write."""

        configuration_path = Path(path)
        require_read_only(configuration_path)

        document = ConfigurationLoader._to_document(configuration)

        with FileLock(ConfigurationLoader._lock_path(configuration_path)):
            require_read_only(configuration_path)
            current_document = ConfigurationLoader._read_document(configuration_path)
            ConfigurationLoader._validate_document(current_document)

            ConfigurationLoader._write_backup(configuration_path)
            ConfigurationLoader._write_document(configuration_path, document)

    @staticmethod
    def update_mqtt_get_property(
        path: str | Path,
        vendor: str,
        model: str,
        property_name: str,
    ) -> bool:
        """Persist a newly discovered MQTT GET property.

        Returns True when the configuration file was changed and False when the
        requested mapping was already present with the same value.
        """

        configuration_path = Path(path)
        require_read_only(configuration_path)

        with FileLock(ConfigurationLoader._lock_path(configuration_path)):
            require_read_only(configuration_path)
            document = ConfigurationLoader._read_document(configuration_path)

            needs_migration = "config_version" not in document

            document = ConfigurationLoader._migrate_document(
                configuration_path,
                document,
            )

            ConfigurationLoader._validate_document(document)

            properties = document.setdefault("mqtt_get_properties", {})
            if not isinstance(properties, dict):
                raise TypeError("'mqtt_get_properties' must be a mapping.")

            vendor_properties = properties.setdefault(vendor, {})
            if not isinstance(vendor_properties, dict):
                raise TypeError(f"MQTT GET properties for vendor {vendor!r} must be a mapping.")

            current = vendor_properties.get(model)
            if current == property_name:
                return needs_migration

            if not needs_migration:
                ConfigurationLoader._write_backup(configuration_path)

            vendor_properties[model] = property_name
            ConfigurationLoader._write_document(configuration_path, document)

            return True

    @staticmethod
    def _read_document(path: Path) -> dict[str, Any]:
        with path.open(encoding="utf-8") as stream:
            document = yaml.safe_load(stream)

        if not isinstance(document, dict):
            raise TypeError("Configuration document must be a YAML mapping.")

        return document

    @staticmethod
    def _from_document(document: dict[str, Any]) -> Configuration:
        ConfigurationLoader._validate_document(document)

        backend = document["backend"]
        mqtt = document["mqtt"]
        homeassistant = document.get(
            "homeassistant",
            {
                "auto": True,
                "host": "",
                "port": 80,
            },
        )

        defaults = document.get("defaults", {})
        mqtt_get_properties = document.get("mqtt_get_properties", {})

        if not isinstance(defaults, dict):
            raise TypeError("'defaults' must be a mapping.")
        if not isinstance(mqtt_get_properties, dict):
            raise TypeError("'mqtt_get_properties' must be a mapping.")
        if not isinstance(homeassistant, dict):
            raise TypeError("'homeassistant' must be a mapping.")

        return Configuration(
            backend=BackendConfiguration(
                name=backend["name"],
            ),
            mqtt=MqttConfiguration(
                host=mqtt["host"],
                port=mqtt.get("port", 1883),
            ),
            homeassistant=HomeAssistantConfiguration(
                auto=homeassistant.get("auto", True),
                host=homeassistant.get("host", ""),
                port=homeassistant.get("port", 80),
            ),
            mqtt_get_properties=mqtt_get_properties,
            timeout=defaults.get("timeout", 45.0),
        )

    @staticmethod
    def _to_document(configuration: Configuration) -> dict[str, Any]:
        return {
            "config_version": CURRENT_CONFIG_VERSION,
            "backend": {
                "name": configuration.backend.name,
            },
            "mqtt": {
                "host": configuration.mqtt.host,
                "port": configuration.mqtt.port,
            },
            "homeassistant": {
                "auto": configuration.homeassistant.auto,
                "host": configuration.homeassistant.host,
                "port": configuration.homeassistant.port,
            },
            "defaults": {
                "timeout": configuration.timeout,
            },
            "mqtt_get_properties": configuration.mqtt_get_properties,
        }

    @staticmethod
    def _validate_document(document: dict[str, Any]) -> None:
        version = document.get("config_version", 1)

        if isinstance(version, bool) or not isinstance(version, int):
            raise TypeError("'config_version' must be an integer.")

        if version < 1 or version > CURRENT_CONFIG_VERSION:
            raise ValueError(f"Unsupported configuration version: {version}.")

        backend = document.get("backend")
        mqtt = document.get("mqtt")

        if not isinstance(backend, dict) or "name" not in backend:
            raise ValueError("Configuration is missing 'backend.name'.")

        if not isinstance(mqtt, dict) or "host" not in mqtt:
            raise ValueError("Configuration is missing 'mqtt.host'.")

        homeassistant = document.get("homeassistant")

        if not isinstance(homeassistant, dict):
            raise TypeError("'homeassistant' must be a mapping.")

        auto = homeassistant.get("auto")
        host = homeassistant.get("host")
        port = homeassistant.get("port")

        if not isinstance(auto, bool):
            raise TypeError("'homeassistant.auto' must be a boolean.")

        if not isinstance(host, str):
            raise TypeError("'homeassistant.host' must be a string.")

        if isinstance(port, bool) or not isinstance(port, int):
            raise TypeError("'homeassistant.port' must be an integer.")

        if not 1 <= port <= 65535:
            raise ValueError("'homeassistant.port' must be between 1 and 65535.")

        if not auto:
            if not host:
                raise ValueError("Manual Home Assistant configuration requires an IP address.")

            try:
                ip_address(host)
            except ValueError as exc:
                raise ValueError(
                    "'homeassistant.host' must be a valid IPv4 or IPv6 address."
                ) from exc

    @staticmethod
    def _lock_path(path: Path) -> Path:
        return path.with_name(f"{path.name}.lock")

    @staticmethod
    def _backup_path(path: Path) -> Path:
        return path.with_name(f"{path.name}.bak")

    @staticmethod
    def ensure_read_only(path: str | Path) -> None:
        """Ensure an existing configuration file is read-only."""

        configuration_path = Path(path)

        if not configuration_path.is_file():
            return

        make_read_only(configuration_path)

    @staticmethod
    def _write_backup(path: Path) -> None:
        """Create a read-only backup of the configuration file."""

        write_backup(path)

    @staticmethod
    def _write_document(path: Path, document: dict[str, Any]) -> None:
        """Atomically write a validated, read-only configuration document."""

        def writer(temporary: Path) -> None:
            with temporary.open("w", encoding="utf-8", newline="") as stream:
                yaml.safe_dump(document, stream, sort_keys=False)
                stream.flush()
                os.fsync(stream.fileno())

        def validator(temporary: Path) -> None:
            written_document = ConfigurationLoader._read_document(temporary)
            ConfigurationLoader._validate_document(written_document)

        write_atomic(path, "config", writer, validator)

        require_read_only(path)
