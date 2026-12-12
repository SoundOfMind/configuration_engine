from __future__ import annotations

from pathlib import Path

from configuration_engine.profile import Profile
from configuration_engine.profile_reader import ProfileReader
from configuration_engine.profile_writer import ProfileWriter


def test_profile_round_trip(
    tmp_path: Path,
) -> None:
    profile = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={
            "minimumLevel": 40,
            "maximumLevel": 255,
        },
    )

    path = tmp_path / "bedtime.yaml"

    ProfileWriter.write(profile, path)

    restored = ProfileReader.read(path)

    assert restored == profile


def test_legacy_profile_without_version_loads_as_version_0(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy.yaml"
    path.write_text(
        "vendor: Legacy Vendor\nmodel: TestModel\nvalues:\n  oldProperty: value\n",
        encoding="utf-8",
    )

    restored = ProfileReader.read(path)

    assert restored.version == 0


def test_partial_profile_round_trip(
    tmp_path: Path,
) -> None:
    profile = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={"minimumLevel": 40},
        version=3,
        partial_profile=1,
    )

    path = tmp_path / "partial.yaml"

    ProfileWriter.write(profile, path)

    restored = ProfileReader.read(path)

    assert restored == profile


def test_legacy_profile_without_partial_flag_loads_as_full(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy.yaml"
    path.write_text(
        "vendor: Legacy Vendor\nmodel: TestModel\nvalues:\n  oldProperty: value\n",
        encoding="utf-8",
    )

    restored = ProfileReader.read(path)

    assert restored.partial_profile == 0
