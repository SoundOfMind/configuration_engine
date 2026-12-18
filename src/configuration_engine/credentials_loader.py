from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import yaml

from configuration_engine.credentials import MqttCredentials
from configuration_engine.file_utils import (
    make_read_only,
    write_atomic,
    write_backup,
)

CURRENT_CREDENTIALS_VERSION = 1


class CredentialsLoader:
    """Loads and persists private MQTT credentials."""

    @staticmethod
    def _validate_document(document: dict[str, Any]) -> None:
        """Validate the credentials document structure."""

        mqtt = document.get("mqtt", {})

        if not isinstance(mqtt, dict):
            raise TypeError("'mqtt' must be a mapping.")

    @staticmethod
    def _migrate_document(
        path: Path,
        document: dict[str, Any],
    ) -> dict[str, Any]:
        """Add the current version to legacy credentials documents."""

        version = document.get("credentials_version", 1)

        if isinstance(version, bool) or not isinstance(version, int):
            raise TypeError("'credentials_version' must be an integer.")

        if version > CURRENT_CREDENTIALS_VERSION:
            raise ValueError(
                f"Credentials version {version} is newer than "
                f"supported version {CURRENT_CREDENTIALS_VERSION}."
            )

        if version < 1:
            raise ValueError(f"Unsupported credentials version: {version}.")

        if "credentials_version" in document:
            return document

        migrated = {
            "credentials_version": CURRENT_CREDENTIALS_VERSION,
            **document,
        }

        CredentialsLoader._validate_document(migrated)
        CredentialsLoader._write_backup(path)
        CredentialsLoader._write_document(path, migrated)

        return migrated

    @staticmethod
    def _write_backup(path: Path) -> None:
        """Create a read-only backup of the credentials file."""

        write_backup(path)

    @staticmethod
    def _write_document(path: Path, document: dict[str, Any]) -> None:
        """Atomically write a validated, read-only credentials document."""

        def writer(temporary: Path) -> None:
            with temporary.open("w", encoding="utf-8", newline="") as stream:
                yaml.safe_dump(document, stream, sort_keys=False)
                stream.flush()
                os.fsync(stream.fileno())

        def validator(temporary: Path) -> None:
            written_document = yaml.safe_load(
                temporary.read_text(encoding="utf-8"),
            )

            if not isinstance(written_document, dict):
                raise TypeError("Credentials document must be a YAML mapping.")

            CredentialsLoader._validate_document(written_document)

        write_atomic(path, "credentials", writer, validator)

    @staticmethod
    def load(
        path: str | Path,
    ) -> MqttCredentials:
        """Load MQTT credentials."""

        credentials_path = Path(path)

        with credentials_path.open(encoding="utf-8") as stream:
            document = yaml.safe_load(stream)

        if document is None:
            document = {}

        if not isinstance(document, dict):
            raise TypeError("Credentials document must be a YAML mapping.")

        document = CredentialsLoader._migrate_document(
            credentials_path,
            document,
        )

        mqtt = document.get("mqtt", {})

        if not isinstance(mqtt, dict):
            raise TypeError("'mqtt' must be a mapping.")

        return MqttCredentials(
            username=mqtt.get("username"),
            password=mqtt.get("password"),
        )

    @staticmethod
    def create(
        path: str | Path,
        credentials: MqttCredentials,
    ) -> None:
        """Create a new credentials file."""

        credentials_path = Path(path)

        if credentials_path.exists():
            raise FileExistsError(credentials_path)

        credentials_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        document: dict[str, Any] = {
            "credentials_version": CURRENT_CREDENTIALS_VERSION,
            "mqtt": {
                "username": credentials.username,
                "password": credentials.password,
            },
        }

        CredentialsLoader._write_document(credentials_path, document)

    @staticmethod
    def save(
        path: str | Path,
        credentials: MqttCredentials,
    ) -> None:
        """Persist MQTT credentials with an atomic write."""

        credentials_path = Path(path)

        if not credentials_path.is_file():
            raise FileNotFoundError(credentials_path)

        document: dict[str, Any] = {
            "credentials_version": CURRENT_CREDENTIALS_VERSION,
            "mqtt": {
                "username": credentials.username,
                "password": credentials.password,
            },
        }

        original_mode = stat.S_IMODE(
            credentials_path.stat().st_mode,
        )

        try:
            CredentialsLoader._write_document(
                credentials_path,
                document,
            )

        finally:
            if credentials_path.exists():
                credentials_path.chmod(
                    original_mode & ~0o222,
                )

    @staticmethod
    def ensure_read_only(path: str | Path) -> None:
        """Ensure an existing credentials file is read-only."""

        credentials_path = Path(path)

        if not credentials_path.is_file():
            return

        make_read_only(credentials_path)
