from __future__ import annotations

import logging
from dataclasses import dataclass
from ipaddress import ip_address
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

HA_SERVICE_TYPE = "_home-assistant._tcp.local."
DEFAULT_DISCOVERY_TIMEOUT = 10.0

logger = logging.getLogger(__name__)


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

        logger.info(
            "Home Assistant mDNS announcement received: %s",
            name,
        )

        info = zeroconf.get_service_info(service_type, name)

        if info is None:
            logger.warning(
                "No service information available for mDNS announcement: %s",
                name,
            )
            return

        if info.port is None:
            logger.warning(
                "Home Assistant service information has no port: %s",
                name,
            )
            return

        addresses = sorted(
            set(info.parsed_addresses()),
            key=lambda address: ip_address(address).version,
        )

        if not addresses:
            logger.warning(
                "Home Assistant service information has no usable addresses: %s",
                name,
            )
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

        logger.info(
            "Home Assistant discovered: service=%s addresses=%s port=%s scheme=%s",
            name,
            addresses,
            info.port,
            scheme,
        )

        self.found.set()


def _discover_homeassistant_once(
    timeout: float,
) -> HomeAssistantDiscovery:
    """Perform one Home Assistant mDNS discovery attempt."""

    logger.info(
        "Starting Home Assistant mDNS discovery (timeout=%s seconds).",
        timeout,
    )

    zeroconf = Zeroconf()
    listener = _HomeAssistantListener()
    browser = ServiceBrowser(
        zeroconf,
        HA_SERVICE_TYPE,
        listener,
    )

    try:
        if not listener.found.wait(timeout):
            logger.warning(
                "Home Assistant mDNS discovery timed out after %s seconds.",
                timeout,
            )
            raise TimeoutError(f"No Home Assistant service found within {timeout:g} seconds.")

        if listener.result is None:
            logger.error("Home Assistant discovery completed without a usable result.")
            raise TimeoutError("Home Assistant discovery returned no usable result.")

        logger.info("Home Assistant mDNS discovery completed successfully.")

        return listener.result

    finally:
        logger.info("Closing Home Assistant mDNS discovery.")
        browser.cancel()
        zeroconf.close()


def discover_homeassistant(
    timeout: float = DEFAULT_DISCOVERY_TIMEOUT,
) -> HomeAssistantDiscovery:
    """Discover Home Assistant, retrying once after a short initial timeout.

    The first attempt uses a one-second timeout. If it fails, a fresh
    discovery session gets the full timeout supplied to this function.

    Raises:
        ValueError: If the timeout is not positive.
        TimeoutError: If neither discovery attempt succeeds.
    """

    if timeout <= 0:
        raise ValueError("Discovery timeout must be positive.")

    initial_timeout = 1.0

    try:
        return _discover_homeassistant_once(initial_timeout)
    except TimeoutError:
        logger.warning(
            "Initial Home Assistant discovery timed out. "
            "Starting a fresh discovery attempt (timeout=%s seconds).",
            timeout,
        )

    return _discover_homeassistant_once(timeout)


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

    logger.info(
        "Verifying Home Assistant HTTP connection: addresses=%s timeout=%s",
        discovery.addresses,
        timeout,
    )

    for address in discovery.addresses:
        url = discovery.url_for(address)

        logger.info("Testing Home Assistant HTTP endpoint: %s", url)

        try:
            with urlopen(url, timeout=timeout) as response:
                if 200 <= response.status < 400:
                    logger.info(
                        "Home Assistant HTTP endpoint responded successfully: %s status=%s",
                        url,
                        response.status,
                    )
                    return address

        except HTTPError as exc:
            # HTTP errors such as 401 or 403 still prove the server responds.
            logger.info(
                "Home Assistant HTTP endpoint returned HTTP %s: %s",
                exc.code,
                url,
            )

            if exc.code < 500:
                return address

        except (URLError, OSError, TimeoutError) as exc:
            logger.warning(
                "Home Assistant HTTP endpoint failed: %s error=%s",
                url,
                exc,
            )

    logger.error("Home Assistant was discovered, but no advertised HTTP endpoint responded.")

    raise TimeoutError(
        "Home Assistant was discovered, but its HTTP interface "
        "did not respond at any advertised address."
    )
