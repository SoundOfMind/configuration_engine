from __future__ import annotations

from configuration_engine.device_definition import DeviceDefinition
from configuration_engine.profile import Profile
from configuration_engine.profile_filter import ProfileFilter


def test_filter_preserves_profile_version() -> None:
    profile = Profile(
        vendor="Legacy Vendor",
        model="TestModel",
        values={"oldProperty": "value"},
        version=0,
    )

    definition = DeviceDefinition(
        description="Test device",
        vendor="Current Vendor",
        model="TestModel",
        version="1",
        supports_ota=False,
        properties=[],
    )

    filtered = ProfileFilter().filter(profile, definition)

    assert filtered.version == 0
    assert filtered.vendor == profile.vendor
    assert filtered.model == profile.model
    assert filtered.values == {}


def test_filter_preserves_partial_profile_flag() -> None:
    profile = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={"minimumLevel": 40},
        version=2,
        partial_profile=1,
    )

    definition = DeviceDefinition(
        description="Test device",
        vendor="Inovelli",
        model="VZM31-SN",
        version="1",
        supports_ota=False,
        properties=[],
    )

    filtered = ProfileFilter().filter(profile, definition)

    assert filtered.partial_profile == 1
    assert filtered.version == 2
