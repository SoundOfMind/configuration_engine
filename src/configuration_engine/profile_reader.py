from __future__ import annotations

from pathlib import Path

import yaml

from configuration_engine.profile import Profile


class ProfileReader:
    """Reads profiles from YAML files."""

    @staticmethod
    def read(
        path: str | Path,
    ) -> Profile:
        with Path(path).open(encoding="utf-8") as stream:
            document = yaml.safe_load(stream)

        if not isinstance(document, dict):
            raise TypeError("Profile document must be a mapping.")

        if "values" not in document:
            raise ValueError("Profile is missing the values field.")

        if not isinstance(document["values"], dict):
            raise TypeError("Profile values must be a mapping.")

        return Profile(
            vendor=document.get("vendor"),
            model=document.get("model"),
            values=document["values"],
            version=document.get("version", 0),
            partial_profile=document.get("partial_profile", 0),
        )
