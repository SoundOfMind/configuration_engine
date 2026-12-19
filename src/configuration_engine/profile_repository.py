from __future__ import annotations

import tempfile
from pathlib import Path

from configuration_engine.profile import (
    CURRENT_PROFILE_VERSION,
    Profile,
)
from configuration_engine.profile_reader import ProfileReader
from configuration_engine.profile_writer import ProfileWriter

_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_INVALID_FILENAME_CHARACTERS = set('<>:"/\\|?*')


class ProfileRepository:
    """Stores and retrieves profiles."""

    def __init__(
        self,
        directory: str | Path,
    ) -> None:
        self._directory = Path(directory)
        self._directory.mkdir(
            parents=True,
            exist_ok=True,
        )

    def validate_profile_name(self, profile_name: str) -> str:
        """Validate and normalize a portable profile filename."""

        name = profile_name.strip()
        if not name:
            raise ValueError("Profile name cannot be empty.")

        if name in {".", ".."}:
            raise ValueError("Invalid profile name.")

        if any(
            character in _INVALID_FILENAME_CHARACTERS or ord(character) < 32 for character in name
        ):
            raise ValueError("Profile name contains invalid characters.")

        if name.endswith("."):
            raise ValueError("Profile name cannot end with a period.")

        reserved_name = name.split(".", maxsplit=1)[0].upper()

        if reserved_name in _WINDOWS_RESERVED_NAMES:
            raise ValueError("Profile name is reserved by Windows.")

        return name

    def _validate_profile(self, profile: Profile) -> None:
        """Validate profile metadata."""

        if profile.vendor is not None and not isinstance(profile.vendor, str):
            raise ValueError("Profile vendor must be a string or None.")

        if profile.model is not None and not isinstance(profile.model, str):
            raise ValueError("Profile model must be a string or None.")

        if not isinstance(profile.version, int) or isinstance(profile.version, bool):
            raise TypeError("Profile version must be an integer.")

        if profile.version < 0:
            raise ValueError("Profile version cannot be negative.")

        if (
            not isinstance(profile.partial_profile, int)
            or isinstance(profile.partial_profile, bool)
            or profile.partial_profile not in {0, 1}
        ):
            raise ValueError("Profile partial_profile must be 0 or 1.")

    def read(self, profile_name: str) -> Profile:
        profile = ProfileReader.read(self._profile_path(profile_name))
        self._validate_profile(profile)

        if profile.version > CURRENT_PROFILE_VERSION:
            raise ValueError(f"Profile version {profile.version} is not supported.")

        if profile.version == 0:
            if not isinstance(profile.values, dict):
                raise ValueError("Profile values must be a mapping.")

            migrated_profile = Profile(
                vendor=profile.vendor,
                model=profile.model,
                values=profile.values,
                version=CURRENT_PROFILE_VERSION,
                partial_profile=0,
            )

            self._write_migration(profile_name, migrated_profile)
            return migrated_profile

        return profile

    def write(
        self,
        profile_name: str,
        profile: Profile,
    ) -> None:
        """Write a profile atomically."""

        destination = self._profile_path(profile_name)

        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)

        try:
            ProfileWriter.write(profile, temporary_path)
            temporary_path.replace(destination)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()

    def exists(
        self,
        profile_name: str,
    ) -> bool:
        return self._profile_path(profile_name).exists()

    def list(
        self,
    ) -> list[str]:
        return sorted(path.stem for path in self._directory.glob("*.yaml"))

    def save_new_profile(
        self,
        name: str,
        profile: Profile,
        overwrite: bool,
    ) -> None:
        """Save a new profile."""

        path = self._profile_path(name)
        if path.exists():
            if overwrite:
                path.unlink()
                self.write(name, profile)
            else:
                raise FileExistsError(f'Profile "{name}" already exists.')
        else:
            self.write(name, profile)

    def _write_migration(
        self,
        profile_name: str,
        profile: Profile,
    ) -> None:
        """Write a migrated profile."""

        self.write(profile_name, profile)

    def rename_profile(
        self,
        old_name: str,
        new_name: str,
    ) -> None:
        """Rename a profile."""

        old_path = self._profile_path(old_name)
        new_path = self._profile_path(new_name)

        if not old_path.exists():
            raise FileNotFoundError(f'Profile "{old_name}" does not exist.')

        if new_path.exists():
            raise FileExistsError(f'Profile "{new_name}" already exists.')

        old_path.rename(new_path)

    def delete_profile(
        self,
        profile_name: str,
    ) -> None:
        """Delete a profile."""

        path = self._profile_path(profile_name)
        if path.exists():
            path.unlink()
        else:
            raise FileNotFoundError(f'Profile "{profile_name}" does not exist.')

    def _profile_path(
        self,
        profile_name: str,
    ) -> Path:
        return self._directory / f"{profile_name}.yaml"
