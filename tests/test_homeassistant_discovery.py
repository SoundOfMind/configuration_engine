from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from configuration_engine.homeassistant_discovery import (
    HomeAssistantDiscovery,
    _HomeAssistantListener,
    discover_homeassistant,
    verify_homeassistant_connection,
)


def test_discovery_prefers_ipv4_and_retains_ipv6() -> None:
    listener = _HomeAssistantListener()
    zeroconf = MagicMock()
    info = MagicMock()
    info.parsed_addresses.return_value = [
        "fe80::e3a6:319b:1cdc:8555",
        "192.168.1.11",
    ]
    info.port = 80
    info.properties = {b"internal_url": b"http://192.168.1.11"}

    zeroconf.get_service_info.return_value = info

    listener.add_service(
        zeroconf,
        "_home-assistant._tcp.local.",
        "Home._home-assistant._tcp.local.",
    )

    assert listener.result is not None
    assert listener.result.addresses == (
        "192.168.1.11",
        "fe80::e3a6:319b:1cdc:8555",
    )
    assert listener.result.port == 80
    assert listener.result.scheme == "http"


def test_discovery_uses_https_when_advertised() -> None:
    listener = _HomeAssistantListener()
    zeroconf = MagicMock()
    info = MagicMock()
    info.parsed_addresses.return_value = ["192.168.1.11"]
    info.port = 443
    info.properties = {b"internal_url": b"https://192.168.1.11"}

    zeroconf.get_service_info.return_value = info

    listener.add_service(
        zeroconf,
        "_home-assistant._tcp.local.",
        "Home._home-assistant._tcp.local.",
    )

    assert listener.result is not None
    assert listener.result.scheme == "https"
    assert listener.result.port == 443


def test_discovery_ignores_service_without_addresses() -> None:
    listener = _HomeAssistantListener()
    zeroconf = MagicMock()
    info = MagicMock()
    info.parsed_addresses.return_value = []
    zeroconf.get_service_info.return_value = info

    listener.add_service(
        zeroconf,
        "_home-assistant._tcp.local.",
        "Home._home-assistant._tcp.local.",
    )

    assert listener.result is None
    assert not listener.found.is_set()


@pytest.mark.parametrize(
    ("address", "expected_url"),
    [
        ("192.168.1.11", "http://192.168.1.11:80/"),
        ("2001:db8::1234", "http://[2001:db8::1234]:80/"),
    ],
)
def test_url_for_formats_ipv4_and_ipv6(
    address: str,
    expected_url: str,
) -> None:
    discovery = HomeAssistantDiscovery(
        addresses=(address,),
        port=80,
        scheme="http",
        service_name="Home",
    )

    assert discovery.url_for(address) == expected_url


def test_preferred_address_returns_first_address() -> None:
    discovery = HomeAssistantDiscovery(
        addresses=("192.168.1.11", "2001:db8::1234"),
        port=80,
        scheme="http",
        service_name="Home",
    )

    assert discovery.preferred_address == "192.168.1.11"


def test_test_connection_returns_successful_address(monkeypatch) -> None:
    discovery = HomeAssistantDiscovery(
        addresses=("192.168.1.11",),
        port=80,
        scheme="http",
        service_name="Home",
    )

    response = MagicMock()
    response.status = 200
    response.__enter__.return_value = response

    def fake_urlopen(url: str, timeout: float):
        assert url == "http://192.168.1.11:80/"
        assert timeout == 5.0
        return response

    monkeypatch.setattr(
        "configuration_engine.homeassistant_discovery.urlopen",
        fake_urlopen,
    )

    assert verify_homeassistant_connection(discovery) == "192.168.1.11"
    response.__enter__.assert_called_once()
    response.__exit__.assert_called_once()


def test_test_connection_falls_back_to_ipv6(monkeypatch) -> None:
    discovery = HomeAssistantDiscovery(
        addresses=("192.168.1.11", "2001:db8::1234"),
        port=80,
        scheme="http",
        service_name="Home",
    )

    def fake_urlopen(url: str, timeout: float):
        if url == "http://192.168.1.11:80/":
            raise OSError("IPv4 unavailable")

        assert url == "http://[2001:db8::1234]:80/"

        response = MagicMock()
        response.status = 200
        response.__enter__.return_value = response
        return response

    monkeypatch.setattr(
        "configuration_engine.homeassistant_discovery.urlopen",
        fake_urlopen,
    )

    assert verify_homeassistant_connection(discovery) == "2001:db8::1234"


def test_test_connection_accepts_http_authentication_response(monkeypatch) -> None:
    from urllib.error import HTTPError

    discovery = HomeAssistantDiscovery(
        addresses=("192.168.1.11",),
        port=80,
        scheme="http",
        service_name="Home",
    )

    def fake_urlopen(url: str, timeout: float):
        raise HTTPError(url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(
        "configuration_engine.homeassistant_discovery.urlopen",
        fake_urlopen,
    )

    assert verify_homeassistant_connection(discovery) == "192.168.1.11"


def test_test_connection_raises_when_all_addresses_fail(monkeypatch) -> None:
    discovery = HomeAssistantDiscovery(
        addresses=("192.168.1.11",),
        port=80,
        scheme="http",
        service_name="Home",
    )

    def fake_urlopen(url: str, timeout: float):
        raise OSError("Connection refused")

    monkeypatch.setattr(
        "configuration_engine.homeassistant_discovery.urlopen",
        fake_urlopen,
    )

    with pytest.raises(TimeoutError, match="did not respond"):
        verify_homeassistant_connection(discovery)


def test_discovery_rejects_nonpositive_timeout() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        discover_homeassistant(timeout=0)


def test_connection_rejects_nonpositive_timeout() -> None:
    discovery = HomeAssistantDiscovery(
        addresses=("192.168.1.11",),
        port=80,
        scheme="http",
        service_name="Home",
    )

    with pytest.raises(ValueError, match="must be positive"):
        verify_homeassistant_connection(discovery, timeout=0)
