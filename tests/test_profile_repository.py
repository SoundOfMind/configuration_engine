from __future__ import annotations

from pathlib import Path

import pytest

from configuration_engine.profile import Profile
from configuration_engine.profile_reader import ProfileReader
from configuration_engine.profile_repository import ProfileRepository
from configuration_engine.profile_writer import ProfileWriter


def _profile() -> Profile:
    return Profile(
        vendor="Test",
        model="TestModel",
        values={},
    )


def test_rename_profile(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)
    repository.write("Old Profile", _profile())

    repository.rename_profile(
        "Old Profile",
        "New Profile",
    )

    assert repository.exists("Old Profile") is False
    assert repository.exists("New Profile") is True


def test_rename_missing_profile_raises(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)

    with pytest.raises(
        FileNotFoundError,
        match=r'Profile "Missing" does not exist\.',
    ):
        repository.rename_profile(
            "Missing",
            "New Profile",
        )


def test_rename_existing_profile_raises(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)
    repository.write("Old Profile", _profile())
    repository.write("Existing Profile", _profile())

    with pytest.raises(
        FileExistsError,
        match=r'Profile "Existing Profile" already exists\.',
    ):
        repository.rename_profile(
            "Old Profile",
            "Existing Profile",
        )


def test_delete_profile(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)
    repository.write("Test Profile", _profile())

    repository.delete_profile("Test Profile")

    assert repository.exists("Test Profile") is False


def test_delete_missing_profile_raises(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)

    with pytest.raises(
        FileNotFoundError,
        match=r'Profile "Missing" does not exist\.',
    ):
        repository.delete_profile("Missing")


def test_read_migrates_legacy_profile(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Legacy Profile.yaml"
    profile_path.write_text(
        "vendor: Legacy Vendor\nmodel: TestModel\nvalues:\n  brightness: 100\n",
        encoding="utf-8",
    )

    profile = repository.read("Legacy Profile")

    assert profile.version == 1
    assert profile.partial_profile == 0
    assert profile.vendor == "Legacy Vendor"
    assert profile.model == "TestModel"
    assert profile.values == {"brightness": 100}

    saved_profile = ProfileReader.read(profile_path)
    assert saved_profile.version == 1


def test_read_rejects_newer_profile_version(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)

    profile = Profile(
        vendor="Test",
        model="TestModel",
        values={},
        version=2,
    )
    repository.write("Future Profile", profile)

    with pytest.raises(
        ValueError,
        match="Profile version 2 is not supported.",
    ):
        repository.read("Future Profile")


def test_read_rejects_legacy_profile_with_invalid_values(
    tmp_path: Path,
) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Invalid Profile.yaml"
    profile_path.write_text(
        "vendor: Legacy Vendor\nmodel: TestModel\nvalues:\n  - invalid\n",
        encoding="utf-8",
    )

    with pytest.raises(
        TypeError,
        match="Profile values must be a mapping.",
    ):
        repository.read("Invalid Profile")

    assert "version:" not in profile_path.read_text(encoding="utf-8")


def test_read_rejects_negative_profile_version(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)

    profile = Profile(
        vendor="Test",
        model="TestModel",
        values={},
        version=-1,
    )
    repository.write("Negative Version", profile)

    with pytest.raises(
        ValueError,
        match="Profile version cannot be negative.",
    ):
        repository.read("Negative Version")


def test_read_rejects_boolean_profile_version(tmp_path: Path) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Boolean Version.yaml"
    profile_path.write_text(
        "version: true\npartial_profile: 0\nvendor: Test\nmodel: TestModel\nvalues: {}\n",
        encoding="utf-8",
    )

    with pytest.raises(
        TypeError,
        match="Profile version must be an integer.",
    ):
        repository.read("Boolean Version")


def test_read_rejects_invalid_partial_profile_flag(
    tmp_path: Path,
) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Invalid Partial Flag.yaml"
    profile_path.write_text(
        "version: 0\npartial_profile: 2\nvendor: Test\nmodel: TestModel\nvalues: {}\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="Profile partial_profile must be 0 or 1.",
    ):
        repository.read("Invalid Partial Flag")


@pytest.mark.parametrize("field", ["vendor", "model"])
def test_read_rejects_invalid_vendor_or_model_type(
    tmp_path: Path,
    field: str,
) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Invalid Metadata.yaml"
    if field == "vendor":
        profile_text = "vendor: 123\nmodel: TestModel\nvalues: {}\n"
    else:
        profile_text = "vendor: Test\nmodel: 123\nvalues: {}\n"

    profile_path.write_text(
        profile_text,
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match=f"Profile {field} must be a string or None.",
    ):
        repository.read("Invalid Metadata")


def test_read_rejects_legacy_profile_missing_values(
    tmp_path: Path,
) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Missing Values.yaml"
    profile_path.write_text(
        "vendor: Legacy Vendor\nmodel: TestModel\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="Profile is missing the values field.",
    ):
        repository.read("Missing Values")

    assert profile_path.read_text(encoding="utf-8") == ("vendor: Legacy Vendor\nmodel: TestModel\n")


def test_failed_migration_write_preserves_original(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Legacy Profile.yaml"
    original_content = "vendor: Legacy Vendor\nmodel: TestModel\nvalues:\n  brightness: 100\n"
    profile_path.write_text(original_content, encoding="utf-8")

    def fail_write(profile: Profile, path: str | Path) -> None:
        raise OSError("Simulated write failure.")

    monkeypatch.setattr(ProfileWriter, "write", fail_write)

    with pytest.raises(OSError, match="Simulated write failure."):
        repository.read("Legacy Profile")

    assert profile_path.read_text(encoding="utf-8") == original_content
