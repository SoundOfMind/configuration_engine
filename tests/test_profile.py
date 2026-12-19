from __future__ import annotations

from configuration_engine.device_snapshot import DeviceSnapshot
from configuration_engine.profile import Profile


def test_profile_from_snapshot() -> None:
    snapshot = DeviceSnapshot(
        backend="zigbee2mqtt",
        device_id="office",
        model="VZM31-SN",
        values={
            "minimumLevel": 40,
            "maximumLevel": 255,
        },
    )

    profile = Profile.from_snapshot(snapshot)

    assert profile.model == "VZM31-SN"
    assert profile.values == snapshot.values

    assert profile is not snapshot


def test_compare_profiles() -> None:
    current = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={
            "minimumLevel": 20,
            "maximumLevel": 255,
            "deviceOnlyProperty": 123,
        },
    )

    desired = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={
            "minimumLevel": 40,
            "maximumLevel": 255,
        },
    )

    difference = current.compare(desired)

    assert not difference.is_empty
    assert len(difference.differences) == 1

    property_difference = difference.differences[0]

    assert property_difference.property_name == "minimumLevel"
    assert property_difference.current_value == 20
    assert property_difference.desired_value == 40


def test_compare_all_profile_properties() -> None:
    first = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={
            "shared": 10,
            "first_only": 20,
        },
    )

    second = Profile(
        vendor="Third Reality",
        model="3RSP02028BZ",
        values={
            "shared": 10,
            "second_only": 30,
        },
    )

    difference = first.compare_all(second)

    assert len(difference.differences) == 2

    assert difference.differences[0].property_name == "first_only"
    assert difference.differences[0].current_value == 20
    assert difference.differences[0].desired_value is None

    assert difference.differences[1].property_name == "second_only"
    assert difference.differences[1].current_value is None
    assert difference.differences[1].desired_value == 30


def test_profile_defaults_to_not_partial() -> None:
    profile = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={"minimumLevel": 40},
    )

    assert profile.partial_profile == 0


def test_profile_can_be_marked_partial() -> None:
    profile = Profile(
        vendor="Inovelli",
        model="VZM31-SN",
        values={"minimumLevel": 40},
        partial_profile=1,
    )

    assert profile.partial_profile == 1
