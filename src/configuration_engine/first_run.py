from __future__ import annotations

import asyncio
from ipaddress import ip_address
from pathlib import Path
from typing import ClassVar

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Input, Label, Static

from configuration_engine.backend_configuration import BackendConfiguration
from configuration_engine.configuration import Configuration
from configuration_engine.configuration_loader import ConfigurationLoader
from configuration_engine.configuration_paths import (
    configuration_file,
    credentials_file,
    default_configuration_directory,
    profiles_directory,
)
from configuration_engine.credentials import MqttCredentials
from configuration_engine.credentials_loader import CredentialsLoader
from configuration_engine.homeassistant_configuration import HomeAssistantConfiguration
from configuration_engine.homeassistant_discovery import (
    HomeAssistantDiscovery,
    discover_homeassistant,
    verify_homeassistant_connection,
)
from configuration_engine.mqtt_configuration import MqttConfiguration
from configuration_engine.setup_helpers import (
    test_mqtt_connection,
    test_zigbee2mqtt_connection,
    validate_mqtt_settings,
    write_location_pointer,
)


class FirstRunScreen(ModalScreen[Path | None]):
    """Collect the configuration needed for first application use."""

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    FirstRunScreen {
        align: center middle;
    }

    #setup-box {
        width: 88;
        max-width: 90%;
        height: auto;
        padding: 2 4;
        border: round $accent;
        background: $surface;
    }

    .setup-title {
        text-style: bold;
        margin-bottom: 1;
    }

    .setup-description {
        margin-bottom: 1;
    }

    .setup-label {
        margin-top: 1;
    }

    .setup-error {
        color: orange;
        margin-top: 1;
    }

    .setup-success {
        color: green;
        margin-top: 1;
    }

    .setup-buttons {
        width: 100%;
        height: 3;
        margin-top: 1;
        align-horizontal: right;
    }

    .setup-buttons Button {
        margin-left: 1;
    }

    .setup-single-button {
        width: 100%;
        height: 3;
        margin-top: 1;
        align-horizontal: right;
    }

    .setup-single-button Button {
        margin-left: 1;
    }
    """

    def __init__(self) -> None:
        super().__init__()

        self.configuration_directory = default_configuration_directory()

        self.mqtt_host = ""
        self.mqtt_port = "1883"
        self.mqtt_username = ""
        self.mqtt_password = ""

        self.ha_auto = True
        self.ha_manual_host = ""
        self.ha_manual_port = "80"
        self.ha_discovery: HomeAssistantDiscovery | None = None
        self.ha_verified_address = ""
        self.ha_mqtt_host_default = ""
        self.ha_manual_verified = False
        self.ha_status = "Automatic discovery has not run yet."

        self.step = 1

    def on_key(self, event: events.Key) -> None:
        """Handle keys that the terminal doesn't translate to text."""

        if event.key != "decimal":
            return

        if isinstance(self.focused, Input):
            self.focused.insert_text_at_cursor(".")
            event.stop()

    def compose(self) -> ComposeResult:
        with Vertical(id="setup-box"):
            yield Static(
                id="setup-content",
            )

    def on_mount(self) -> None:
        """Display the first setup step."""

        self.show_directory_step()

    def show_directory_step(self) -> None:
        """Display the configuration-directory step."""

        self.step = 1

        content = self.query_one(
            "#setup-content",
            Static,
        )

        content.update(
            f"""[bold]Configuration Engine — First-Time Setup[/bold]

    Where should Configuration Engine store its files?

    Configuration directory:

    {self.configuration_directory}

    Configuration Engine will store its files in this directory."""
        )

        self._replace_controls(
            [
                Horizontal(
                    Button(
                        "Change directory",
                        id="change-directory",
                    ),
                    classes="setup-single-button",
                ),
                Horizontal(
                    Button(
                        "Next",
                        id="directory-next",
                        variant="primary",
                    ),
                    classes="setup-buttons",
                ),
            ],
        )

        self._focus_after_refresh("#change-directory", Button)

    def start_homeassistant_discovery(self) -> None:
        """Run Home Assistant discovery without blocking the TUI."""

        self.step = 2
        self.ha_auto = True
        self.ha_discovery = None
        self.ha_verified_address = ""
        self.ha_status = "Searching for Home Assistant..."

        content = self.query_one("#setup-content", Static)
        content.update(
            "[bold]Configuration Engine — First-Time Setup[/bold]\n\n"
            "Searching for Home Assistant on the local network..."
        )
        self._replace_controls(
            [
                Static(
                    "Discovery may take several seconds. You can enter an address manually if discovery fails.",
                    classes="setup-description",
                ),
                Horizontal(
                    Button("Back", id="ha-back"),
                    classes="setup-buttons",
                ),
            ],
        )
        self.run_worker(
            self._discover_homeassistant(),
            name="homeassistant-discovery",
            exclusive=True,
        )

    async def _discover_homeassistant(self) -> None:
        """Discover and verify Home Assistant off the UI thread."""

        try:
            discovery = await asyncio.to_thread(discover_homeassistant)
            verified_address = await asyncio.to_thread(
                verify_homeassistant_connection,
                discovery,
            )
        except (OSError, TimeoutError, RuntimeError, ValueError) as exc:
            self.ha_discovery = None
            self.ha_verified_address = ""
            self.ha_status = f"Automatic discovery failed: {exc}"
        else:
            self.ha_discovery = discovery
            self.ha_verified_address = verified_address
            self.ha_status = "Home Assistant is responding."

        self.show_homeassistant_step()

    def show_homeassistant_step(self) -> None:
        """Display automatic discovery results or manual address fields."""

        self.step = 2
        content = self.query_one("#setup-content", Static)

        if self.ha_auto:
            if self.ha_discovery is not None and self.ha_verified_address:
                address = self.ha_discovery.url_for(self.ha_verified_address)
                details = (
                    f"\n\nDiscovered address: {address}\nHome Assistant responded successfully."
                )
                status_class = "setup-success"
            else:
                details = f"\n\n{self.ha_status}"
                status_class = "setup-error"

            content.update(
                "[bold]Configuration Engine — First-Time Setup[/bold]\n\n"
                "Home Assistant connection\n\n"
                "Automatic discovery is selected." + details
            )
            controls: list[Widget] = [
                Static(
                    "Automatic discovery uses the Home Assistant service advertised on your local network.",
                    classes="setup-description",
                ),
                Static(self.ha_status, classes=status_class),
                Horizontal(
                    Button(
                        "Retry Discovery",
                        id="ha-retry",
                    ),
                    Button(
                        "Enter Manually",
                        id="ha-manual",
                    ),
                    classes="setup-buttons",
                ),
                Horizontal(
                    Button(
                        "Next",
                        id="ha-next",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="ha-back",
                    ),
                    classes="setup-buttons",
                ),
            ]
        else:
            content.update(
                "[bold]Configuration Engine — First-Time Setup[/bold]\n\n"
                "Home Assistant connection\n\n"
                "Enter the Home Assistant IP address and web port."
            )
            manual_status_class = (
                "setup-success" if self.ha_manual_verified else "setup-description"
            )
            if self.ha_status.startswith("Home Assistant did not respond"):
                manual_status_class = "setup-error"
            controls = [
                Label("IP address (IPv4 or IPv6)", classes="setup-label"),
                Input(
                    value=self.ha_manual_host,
                    placeholder="e.g. 192.168.1.11",
                    id="ha-manual-host",
                ),
                Label("HTTP port", classes="setup-label"),
                Input(value=self.ha_manual_port, id="ha-manual-port"),
                Static(self.ha_status, id="ha-status", classes=manual_status_class),
                Horizontal(
                    Button(
                        "Use Auto Discovery",
                        id="ha-auto",
                    ),
                    classes="setup-buttons",
                ),
                Horizontal(
                    Button(
                        "Next",
                        id="ha-next",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="ha-back",
                    ),
                    classes="setup-buttons",
                ),
            ]

        self._replace_controls(controls)
        if not self.ha_auto:
            self._focus_after_refresh("#ha-manual-host", Input)

    def _capture_manual_homeassistant_values(self) -> None:
        """Retain manual values when switching back to automatic mode."""

        try:
            self.ha_manual_host = self.query_one("#ha-manual-host", Input).value.strip()
            self.ha_manual_port = self.query_one("#ha-manual-port", Input).value.strip()
        except NoMatches:
            pass

    def start_manual_homeassistant_verification(self) -> None:
        """Verify a manually entered Home Assistant address asynchronously."""

        self.ha_manual_verified = False
        self.ha_status = "Checking the Home Assistant address..."
        self._replace_controls(
            [
                Static(
                    self.ha_status,
                    classes="setup-description",
                ),
                Horizontal(
                    Button(
                        "Retry Connection",
                        id="ha-retry-manual",
                    ),
                    classes="setup-buttons",
                ),
                Horizontal(
                    Button(
                        "Next",
                        id="ha-next",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="ha-back",
                    ),
                    classes="setup-buttons",
                ),
            ],
        )
        self.run_worker(
            self._verify_manual_homeassistant(),
            name="homeassistant-manual-verification",
            exclusive=True,
        )

    async def _verify_manual_homeassistant(self) -> None:
        """Check the manually entered Home Assistant HTTP endpoint."""

        discovery = HomeAssistantDiscovery(
            addresses=(self.ha_manual_host,),
            port=int(self.ha_manual_port),
            scheme="http",
            service_name="manual",
        )
        try:
            verified_address = await asyncio.to_thread(
                verify_homeassistant_connection,
                discovery,
            )
        except (OSError, TimeoutError, RuntimeError, ValueError) as exc:
            self.ha_status = f"Home Assistant did not respond: {exc}"
            self.ha_manual_verified = False
        else:
            self.ha_verified_address = verified_address
            self.ha_status = "Home Assistant is responding at the manual address."
            self.ha_manual_verified = True

        self.show_homeassistant_step()

    def _read_homeassistant_values(self) -> bool:
        """Validate the selected Home Assistant connection settings."""

        if self.ha_auto:
            if self.ha_discovery is None or not self.ha_verified_address:
                self._show_error(
                    "Home Assistant was not discovered. Retry discovery or enter its address manually."
                )
                return False
            return True

        host = self.query_one("#ha-manual-host", Input).value.strip()
        port = self.query_one("#ha-manual-port", Input).value.strip()

        if not host:
            self._show_error("Home Assistant IP address is required.")
            return False

        try:
            ip_address(host)
        except ValueError:
            self._show_error("Enter a valid IPv4 or IPv6 address.")
            return False

        try:
            port_number = int(port)
        except ValueError:
            self._show_error("Home Assistant port must be a number.")
            return False

        if not 1 <= port_number <= 65535:
            self._show_error("Home Assistant port must be between 1 and 65535.")
            return False

        self.ha_manual_host = host
        self.ha_manual_port = str(port_number)
        return True

    def show_mqtt_step(self) -> None:
        """Display the MQTT configuration step."""

        self.step = 3

        # Use the verified Home Assistant address as the initial MQTT host.
        # Preserve a host the user has deliberately entered or changed.
        if self.ha_verified_address and (
            not self.mqtt_host or self.mqtt_host == self.ha_mqtt_host_default
        ):
            self.mqtt_host = self.ha_verified_address
            self.ha_mqtt_host_default = self.ha_verified_address

        content = self.query_one(
            "#setup-content",
            Static,
        )

        content.update(
            """[bold]Configuration Engine — First-Time Setup[/bold]

    MQTT connection

    Configuration Engine needs access to Zigbee2MQTT."""
        )

        self._replace_controls(
            [
                Label(
                    "MQTT host",
                    classes="setup-label",
                ),
                Input(
                    value=self.mqtt_host,
                    placeholder="e.g. localhost or 192.168.1.24",
                    id="setup-host",
                    classes="debug-key-input",
                ),
                Label(
                    "MQTT port (use port 1883)",
                    classes="setup-label",
                ),
                Input(
                    value=self.mqtt_port,
                    id="setup-port",
                ),
                Label(
                    "MQTT username",
                    classes="setup-label",
                ),
                Input(
                    value=self.mqtt_username,
                    placeholder="MQTT username",
                    id="setup-username",
                ),
                Label(
                    "MQTT password",
                    classes="setup-label",
                ),
                Input(
                    value=self.mqtt_password,
                    placeholder="MQTT password",
                    password=True,
                    id="setup-password",
                ),
                Static(
                    "",
                    id="setup-error",
                    classes="setup-error",
                ),
                Horizontal(
                    Button(
                        "Test Connection",
                        id="mqtt-test",
                    ),
                    Button(
                        "Next",
                        id="mqtt-next",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="mqtt-back",
                    ),
                    classes="setup-buttons",
                ),
            ],
        )

        self.query_one(
            "#setup-host",
            Input,
        ).focus()

    def show_confirmation_step(self) -> None:
        """Display the configuration confirmation step."""

        self.step = 4

        content = self.query_one(
            "#setup-content",
            Static,
        )

        content.update(
            f"""[bold]Configuration Engine — Ready[/bold]

    Configuration directory:

    {self.configuration_directory}

    Home Assistant:
    {self._homeassistant_summary()}

    MQTT host:
    {self.mqtt_host}

    MQTT port:
    {self.mqtt_port}

    MQTT username:
    {self.mqtt_username}

    MQTT password:
    ********

    Your password will be stored separately in
    credentials.yaml.

    Files will be created as:

        config.yaml
        credentials.yaml
        profiles\\"""
        )

        self._replace_controls(
            [
                Horizontal(
                    Button(
                        "Save",
                        id="confirmation-save",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="confirmation-back",
                    ),
                    classes="setup-buttons",
                ),
            ],
        )

        self._focus_after_refresh("#confirmation-save", Button)

    def _focus_after_refresh(
        self,
        selector: str,
        widget_type: type[Widget],
    ) -> None:
        """Focus a newly mounted widget after the next refresh."""

        def focus_widget() -> None:
            self.query_one(selector, widget_type).focus()

        self.call_after_refresh(focus_widget)

    def _replace_controls(
        self,
        widgets: list[Widget],
    ) -> None:
        """Replace the contents of the setup modal."""

        container = self.query_one(
            "#setup-box",
            Vertical,
        )

        children = list(container.children)

        for child in children:
            if child.id != "setup-content":
                child.remove()

        for widget in widgets:
            container.mount(widget)

    def on_button_pressed(
        self,
        event: Button.Pressed,
    ) -> None:
        """Handle setup buttons."""

        button_id = event.button.id

        if button_id == "change-directory":
            self.change_directory()
            return

        if button_id == "mqtt-test":
            self.test_zigbee2mqtt()
            return

        if button_id == "directory-next":
            self.start_homeassistant_discovery()
            return

        if button_id == "ha-auto":
            self._capture_manual_homeassistant_values()
            self.ha_auto = True
            self.start_homeassistant_discovery()
            return

        if button_id == "ha-manual":
            if not self.ha_manual_host and self.ha_discovery is not None:
                self.ha_manual_host = (
                    self.ha_verified_address or self.ha_discovery.preferred_address
                )
                self.ha_manual_port = str(self.ha_discovery.port)

            self.ha_auto = False
            self.show_homeassistant_step()
            return

        if button_id == "ha-retry-manual":
            self.start_manual_homeassistant_verification()
            return

        if button_id == "ha-retry":
            self.start_homeassistant_discovery()
            return

        if button_id == "ha-next":
            if not self._read_homeassistant_values():
                return
            if self.ha_auto or self.ha_manual_verified:
                self.show_mqtt_step()
            else:
                self.start_manual_homeassistant_verification()
            return

        if button_id in ("mqtt-next",):
            self.next_step()
            return

        if button_id in (
            "ha-back",
            "mqtt-back",
            "confirmation-back",
        ):
            self.previous_step()
            return

        if button_id == "confirmation-save":
            self.save()
            return

        if button_id == "directory-back":
            self.show_directory_step()
            return

        if button_id == "directory-use":
            self._use_directory()

    def _use_directory(self) -> None:
        """Accept and validate the directory entered by the user."""

        value = self.query_one(
            "#setup-directory",
            Input,
        ).value.strip()

        if not value:
            self.notify(
                "A configuration directory is required.",
                severity="error",
            )
            return

        directory = Path(value)

        if directory.exists():
            if not directory.is_dir():
                self.notify(
                    "The selected path exists but is not a directory.",
                    severity="error",
                )
                return
        elif not directory.parent.exists():
            self.notify(
                "The parent directory does not exist.",
                severity="error",
            )
            return

        self.configuration_directory = directory
        self.show_directory_step()

    def change_directory(self) -> None:
        """Show the directory input."""

        self._replace_controls(
            [
                Static(
                    "[bold]Configuration Engine — First-Time Setup[/bold]\n\n"
                    "Enter the directory where Configuration Engine "
                    "should store its files.",
                    classes="setup-description",
                ),
                Input(
                    value=str(self.configuration_directory),
                    id="setup-directory",
                ),
                Static(
                    "Existing files will not be moved or copied.",
                    classes="setup-description",
                ),
                Horizontal(
                    Button(
                        "Use directory",
                        id="directory-use",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="directory-back",
                    ),
                    classes="setup-buttons",
                ),
            ],
        )

        self._focus_after_refresh("#setup-directory", Input)

    def test_zigbee2mqtt(self) -> None:
        """Test the MQTT connection and Zigbee2MQTT bridge status."""

        if not self._read_mqtt_values():
            return

        try:
            test_zigbee2mqtt_connection(
                host=self.mqtt_host,
                port=int(self.mqtt_port),
                username=self.mqtt_username,
                password=self.mqtt_password,
            )
        except RuntimeError as exc:
            self._show_error(str(exc))
            return

        self._show_success("MQTT connected; Zigbee2MQTT bridge is online.")

    def next_step(self) -> None:
        """Advance to the next setup step."""

        if self.step == 3:
            if not self._read_mqtt_values():
                return

            try:
                test_mqtt_connection(
                    host=self.mqtt_host,
                    port=int(self.mqtt_port),
                    username=self.mqtt_username,
                    password=self.mqtt_password,
                )
            except RuntimeError as exc:
                self._show_error(str(exc))
                return

            self.show_confirmation_step()

    def previous_step(self) -> None:
        """Return to the previous setup step."""

        if self.step == 2:
            self.show_directory_step()
            return

        if self.step == 3:
            self.show_homeassistant_step()
            return

        if self.step == 4:
            self.show_mqtt_step()

    def _read_mqtt_values(self) -> bool:
        """Read and validate MQTT settings."""

        host = self.query_one(
            "#setup-host",
            Input,
        ).value.strip()

        port = self.query_one(
            "#setup-port",
            Input,
        ).value.strip()

        username = self.query_one(
            "#setup-username",
            Input,
        ).value.strip()

        password = self.query_one(
            "#setup-password",
            Input,
        ).value

        error = self.query_one(
            "#setup-error",
            Static,
        )
        error.remove_class("setup-success")
        error.add_class("setup-error")
        error.update("")

        try:
            settings = validate_mqtt_settings(
                host,
                port,
                username,
                password,
            )
        except ValueError as exc:
            error.update(str(exc))
            return False

        self.mqtt_host = settings.host
        self.mqtt_port = str(settings.port)
        self.mqtt_username = settings.username
        self.mqtt_password = settings.password

        return True

    def _homeassistant_summary(self) -> str:
        """Return a concise description of the selected HA configuration."""

        if self.ha_auto:
            if self.ha_discovery is None:
                return "Automatic discovery"
            return f"Automatic discovery ({self.ha_verified_address})"

        return f"Manual ({self.ha_manual_host}:{self.ha_manual_port})"

    def save(self) -> None:
        """Save the configuration and credentials."""

        try:
            directory = self.configuration_directory

            if not directory.exists():
                directory.mkdir()

            if not directory.is_dir():
                self._show_error("The configuration path is not a directory.")
                return

            profiles_directory(directory).mkdir(
                parents=True,
                exist_ok=True,
            )

            configuration_path = configuration_file(directory)
            credentials_path = credentials_file(directory)

            configuration = Configuration(
                backend=BackendConfiguration(
                    name="zigbee2mqtt",
                ),
                mqtt=MqttConfiguration(
                    host=self.mqtt_host,
                    port=int(self.mqtt_port),
                ),
                homeassistant=HomeAssistantConfiguration(
                    auto=self.ha_auto,
                    host=self.ha_manual_host,
                    port=int(self.ha_manual_port),
                ),
            )

            credentials = MqttCredentials(
                username=self.mqtt_username,
                password=self.mqtt_password,
            )

            ConfigurationLoader.create(
                configuration_path,
                configuration,
            )

            CredentialsLoader.create(
                credentials_path,
                credentials,
            )

            write_location_pointer(directory)

        except OSError as exc:
            self._show_error(f"Unable to save configuration: {exc}")
            return

        self.dismiss(directory)

    def _show_error(self, message: str) -> None:
        """Display an error on the current setup step."""

        try:
            error = self.query_one(
                "#setup-error",
                Static,
            )
        except NoMatches:
            self.notify(
                message,
                severity="error",
            )
            return

        error.remove_class("setup-success")
        error.add_class("setup-error")
        error.update(message)

    def _show_success(self, message: str) -> None:
        """Display a successful operation on the current setup step."""

        try:
            status = self.query_one(
                "#setup-error",
                Static,
            )
        except NoMatches:
            self.notify(message)
            return

        status.remove_class("setup-error")
        status.add_class("setup-success")
        status.update(message)

    def action_cancel(self) -> None:
        """Cancel first-run setup."""

        self.dismiss(None)
