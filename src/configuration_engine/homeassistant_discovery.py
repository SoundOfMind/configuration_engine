from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

HA_SERVICE_TYPE = "_home-assistant._tcp.local."
DEFAULT_DISCOVERY_TIMEOUT = 10.0


@dataclass(frozen=True, slots=True)
class HomeAssistantDiscovery:
    """Discovered Home Assistant network information."""

    addresses: tuple[str, ...]
    port: int
    scheme: str
    service_name: str

    @property
    def preferred_address(self) -> str:
        """Return the preferred address, favoring IPv4."""

        return self.addresses[0]

    def url_for(self, address: str) -> str:
        """Build an HTTP or HTTPS URL for an address."""

        parsed_address = ip_address(address)

        if parsed_address.version == 6:
            address = f"[{address}]"

        return f"{self.scheme}://{address}:{self.port}/"


class _HomeAssistantListener(ServiceListener):
    """Collect the first available Home Assistant service."""

    def __init__(self) -> None:
        self.result: HomeAssistantDiscovery | None = None
        self.found = Event()

    def add_service(
        self,
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
    ) -> None:
        self._record_service(zeroconf, service_type, name)

    def update_service(
        self,
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
    ) -> None:
        self._record_service(zeroconf, service_type, name)

    def remove_service(
        self,
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
    ) -> None:
        pass

    def _record_service(
        self,
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
    ) -> None:
        if self.found.is_set():
            return

        info = zeroconf.get_service_info(service_type, name)

        if info is None or info.port is None:
            return

        addresses = sorted(
            set(info.parsed_addresses()),
            key=lambda address: ip_address(address).version,
        )

        if not addresses:
            return

        internal_url = info.properties.get(b"internal_url")
        scheme = "http"

        if internal_url is not None:
            discovered_scheme = urlsplit(
                internal_url.decode("utf-8", errors="replace")
            ).scheme.lower()

            if discovered_scheme in {"http", "https"}:
                scheme = discovered_scheme

        self.result = HomeAssistantDiscovery(
            addresses=tuple(addresses),
            port=info.port,
            scheme=scheme,
            service_name=name,
        )

        self.found.set()


def discover_homeassistant(
    timeout: float = DEFAULT_DISCOVERY_TIMEOUT,
) -> HomeAssistantDiscovery:
    """Discover Home Assistant using its Zeroconf advertisement.

    Raises:
        ValueError: If the timeout is not positive.
        TimeoutError: If no Home Assistant service is discovered.
    """

    if timeout <= 0:
        raise ValueError("Discovery timeout must be positive.")

    zeroconf = Zeroconf()
    listener = _HomeAssistantListener()
    browser = ServiceBrowser(
        zeroconf,
        HA_SERVICE_TYPE,
        listener,
    )

    try:
        if not listener.found.wait(timeout):
            raise TimeoutError(f"No Home Assistant service found within {timeout:g} seconds.")

        if listener.result is None:
            raise TimeoutError("Home Assistant discovery returned no usable result.")

        return listener.result

    finally:
        browser.cancel()
        zeroconf.close()


def verify_homeassistant_connection(
    discovery: HomeAssistantDiscovery,
    timeout: float = 5.0,
) -> str:
    """Verify that a discovered Home Assistant HTTP endpoint responds.

    Returns:
        The address that successfully connected.

    Raises:
        TimeoutError: If no advertised address responds.
    """

    if timeout <= 0:
        raise ValueError("Connection timeout must be positive.")

    for address in discovery.addresses:
        url = discovery.url_for(address)

        try:
            with urlopen(url, timeout=timeout) as response:
                if 200 <= response.status < 400:
                    return address

        except HTTPError as exc:
            # HTTP errors such as 401 or 403 still prove the server responds.
            if exc.code < 500:
                return address

        except URLError, OSError, TimeoutError:
            continue

    raise TimeoutError(
        "Home Assistant was discovered, but its HTTP interface "
        "did not respond at any advertised address."
    )
