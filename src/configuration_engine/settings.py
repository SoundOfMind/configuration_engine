from __future__ import annotations

import asyncio
import shutil
import stat
from ipaddress import ip_address
from pathlib import Path
from typing import ClassVar

import yaml
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Input, Label, Static

from configuration_engine.app_logging import close_logging, configure_logging
from configuration_engine.configuration import Configuration
from configuration_engine.configuration_loader import ConfigurationLoader
from configuration_engine.configuration_paths import (
    configuration_file,
    credentials_file,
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


class DirectoryCleanupWarning(ModalScreen[None]):
    """Explain that settings were saved but the old directory remains."""

    DEFAULT_CSS = """
    DirectoryCleanupWarning {
        align: center middle;
    }

    #cleanup-warning-box {
        width: 76;
        max-width: 90%;
        height: auto;
        max-height: 80%;
        padding: 2 4;
        border: round $warning;
        background: $surface;
    }

    #cleanup-warning-title {
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }

    #cleanup-warning-message {
        margin-bottom: 2;
    }

    #cleanup-warning-buttons {
        width: 100%;
        height: 3;
        align-horizontal: right;
    }
    """

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical(id="cleanup-warning-box"):
            yield Static(
                "Configuration saved — cleanup warning",
                id="cleanup-warning-title",
            )
            yield Static(
                self.message,
                id="cleanup-warning-message",
                markup=False,
            )
            with Horizontal(id="cleanup-warning-buttons"):
                yield Button("Continue", id="cleanup-warning-continue", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cleanup-warning-continue":
            self.dismiss()


class SettingsScreen(ModalScreen[Path | None]):
    """Edit the active configuration settings."""

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    SettingsScreen {
        align: center middle;
    }

    #settings-box {
        width: 88;
        max-width: 90%;
        height: auto;
        max-height: 95%;
        padding: 1 4;
        border: round $accent;
        background: $surface;
    }

    .settings-title {
        text-style: bold;
        margin-bottom: 1;
    }

    .settings-description {
        margin-bottom: 1;
    }

    .settings-label {
        margin-top: 1;
    }

    .settings-error {
        color: red;
        margin-top: 1;
    }

    .settings-warning {
        color: orange;
        margin-top: 1;
    }

    .settings-success {
        color: green;
        margin-top: 1;
    }

    Button {
        height: 3;
        min-height: 3;
        padding: 0 1;
        border: none;
    }

    .settings-buttons {
        width: 100%;
        height: 3;
        margin-top: 1;
        align-horizontal: right;
    }

    .settings-buttons Button {
        margin-left: 1;
    }

    .settings-single-button {
        width: 100%;
        height: 3;
        margin-top: 1;
        align-horizontal: right;
    }
    """

    def __init__(self, configuration_directory: Path) -> None:
        super().__init__()

        self._controls_generation = 0
        self.configuration_directory = configuration_directory
        self.original_configuration_directory = configuration_directory

        self.mqtt_host = ""
        self.mqtt_port = "1883"
        self.mqtt_username = ""
        self.mqtt_password = ""

        self.ha_auto = True
        self.ha_manual_host = ""
        self.ha_manual_port = "80"
        self.ha_discovery: HomeAssistantDiscovery | None = None
        self.ha_verified_address = ""
        self.ha_manual_verified = False
        self.ha_manual_verified_host = ""
        self.ha_manual_verified_port = ""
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
        with Vertical(id="settings-box"):
            yield Static(id="settings-content")

    def on_mount(self) -> None:
        """Load the active configuration and display the first step."""

        try:
            configuration = ConfigurationLoader.load(
                configuration_file(self.configuration_directory),
            )

            self.mqtt_host = configuration.mqtt.host or ""
            self.mqtt_port = str(configuration.mqtt.port)
            self.ha_auto = configuration.homeassistant.auto
            self.ha_manual_host = configuration.homeassistant.host
            self.ha_manual_port = str(configuration.homeassistant.port)

            credentials_path = credentials_file(self.configuration_directory)

            credentials = CredentialsLoader.load(credentials_path)
            self.mqtt_username = credentials.username or ""
            self.mqtt_password = credentials.password or ""

        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            self.notify(
                f"Unable to load settings: {exc}",
                severity="error",
            )
            self.dismiss(None)
            return

        self.show_directory_step()

    def show_directory_step(self) -> None:
        """Display the configuration-directory step."""

        self.step = 1

        content = self.query_one(
            "#settings-content",
            Static,
        )

        if self.configuration_directory == self.original_configuration_directory:
            directory_message = "The active configuration directory will not change."
        else:
            directory_message = "The Configuration Engine files will be moved to this directory."

        content.update(
            f"""[bold]Configuration Engine — Settings[/bold]

    Where should Configuration Engine store its files?

    Configuration directory:

    {self.configuration_directory}

    {directory_message}"""
        )

        self._replace_controls(
            [
                Horizontal(
                    Button(
                        "Change directory",
                        id="settings-directory-change",
                    ),
                    classes="settings-single-button",
                ),
                Horizontal(
                    Button(
                        "Next",
                        id="settings-directory-next",
                        variant="primary",
                    ),
                    Button(
                        "Cancel",
                        id="settings-directory-back",
                    ),
                    classes="settings-buttons",
                ),
            ],
        )

        self.call_after_refresh(
            lambda: self.query_one(
                "#settings-directory-next",
                Button,
            ).focus()
        )

    def change_directory(self) -> None:
        """Display the directory editor."""

        self._replace_controls(
            [
                Static(
                    "Enter the directory where Configuration Engine should store its files.",
                    classes="settings-description",
                ),
                Label(
                    "Configuration directory",
                    classes="settings-label",
                ),
                Input(
                    value=str(self.configuration_directory),
                    id="settings-directory-input",
                ),
                Static(
                    "A new directory must have an existing parent and must be "
                    "empty if it already exists.",
                    classes="settings-description",
                ),
                Static(
                    "",
                    id="settings-error",
                    classes="settings-error",
                ),
                Horizontal(
                    Button(
                        "Use directory",
                        id="settings-directory-use",
                        variant="primary",
                    ),
                    Button(
                        "Cancel",
                        id="settings-directory-edit-back",
                    ),
                    classes="settings-buttons",
                ),
            ],
        )

        self.call_after_refresh(lambda: self.query_one("#settings-directory-input", Input).focus())

    def _use_directory(self) -> None:
        """Accept and validate the directory entered by the user."""

        value = self.query_one(
            "#settings-directory-input",
            Input,
        ).value.strip()

        if not value:
            self._show_error("Configuration directory is required.")
            return

        directory = Path(value)

        try:
            self._validate_move_destination(
                self.original_configuration_directory,
                directory,
            )
        except (OSError, ValueError) as exc:
            self._show_error(str(exc))
            return

        self.configuration_directory = directory
        self.show_directory_step()

    def start_homeassistant_discovery(self) -> None:
        """Discover and verify Home Assistant without blocking the TUI."""

        self.step = 2
        self.ha_auto = True
        self.ha_discovery = None
        self.ha_verified_address = ""
        self.ha_status = "Searching for Home Assistant..."

        content = self.query_one("#settings-content", Static)
        content.update(
            "[bold]Configuration Engine — Settings[/bold]\n\n"
            "Searching for Home Assistant on the local network..."
        )
        self._replace_controls(
            [
                Static(
                    "Discovery may take several seconds. You can enter an address manually if discovery fails.",
                    classes="settings-description",
                ),
                Horizontal(
                    Button("Back", id="settings-ha-back"),
                    classes="settings-buttons",
                ),
            ],
        )
        self.run_worker(
            self._discover_homeassistant(),
            name="settings-homeassistant-discovery",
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
        except OSError, TimeoutError, RuntimeError, ValueError:
            self.ha_discovery = None
            self.ha_verified_address = ""
            self.ha_status = "Automatic Home Assistant discovery failed."
        else:
            self.ha_discovery = discovery
            self.ha_verified_address = verified_address
            self.ha_status = "Home Assistant is responding."

        self.show_homeassistant_step()

    def show_homeassistant_step(self) -> None:
        """Display automatic discovery results or saved manual address fields."""

        self.step = 2
        content = self.query_one("#settings-content", Static)

        if self.ha_auto:
            if self.ha_discovery is not None and self.ha_verified_address:
                address = self.ha_discovery.url_for(self.ha_verified_address)
                details = (
                    f"\n\nDiscovered address: {address}\nHome Assistant responded successfully."
                )
                status_class = "settings-success"
            else:
                details = f"\n\n{self.ha_status}"
                status_class = "settings-error"

            content.update(
                "[bold]Configuration Engine — Settings[/bold]\n\n"
                "Home Assistant connection\n\n"
                "Automatic discovery is selected." + details
            )
            controls: list[Widget] = [
                Static(
                    "Automatic discovery uses the Home Assistant service advertised on your local network.",
                    classes="settings-description",
                ),
                Static(
                    self.ha_status,
                    id="settings-error",
                    classes=status_class,
                ),
                Horizontal(
                    Button("Retry Discovery", id="settings-ha-retry"),
                    Button("Enter Manually", id="settings-ha-manual"),
                    classes="settings-buttons",
                ),
                Horizontal(
                    Button("Next", id="settings-ha-next", variant="primary"),
                    Button("Back", id="settings-ha-back"),
                    classes="settings-buttons",
                ),
            ]
        else:
            content.update(
                "[bold]Configuration Engine — Settings[/bold]\n\n"
                "Home Assistant connection\n\n"
                "Enter the Home Assistant IP address and web port."
            )
            manual_status_class = (
                "settings-success" if self.ha_manual_verified else "settings-description"
            )
            if self.ha_status.startswith("Home Assistant did not respond"):
                manual_status_class = "settings-error"
            elif self.ha_status.startswith("Address changed"):
                manual_status_class = "settings-warning"
            controls = [
                Label("IP address (IPv4 or IPv6)", classes="settings-label"),
                Input(
                    value=self.ha_manual_host,
                    placeholder="e.g. 192.168.1.11",
                    id="settings-ha-host",
                ),
                Label("HTTP port", classes="settings-label"),
                Input(value=self.ha_manual_port, id="settings-ha-port"),
                Static(self.ha_status, id="settings-error", classes=manual_status_class),
                Horizontal(
                    Button("Test Connection", id="settings-ha-test"),
                    Button("Use Auto Discovery", id="settings-ha-auto"),
                    classes="settings-buttons",
                ),
                Horizontal(
                    Button("Next", id="settings-ha-next", variant="primary"),
                    Button("Back", id="settings-ha-back"),
                    classes="settings-buttons",
                ),
            ]

        self._replace_controls(controls)
        if not self.ha_auto:
            self.call_after_refresh(lambda: self.query_one("#settings-ha-host", Input).focus())

    def _capture_manual_homeassistant_values(self) -> None:
        """Retain manual values when switching to automatic discovery."""

        try:
            self.ha_manual_host = self.query_one("#settings-ha-host", Input).value.strip()
            self.ha_manual_port = self.query_one("#settings-ha-port", Input).value.strip()
        except NoMatches:
            pass

    def start_manual_homeassistant_verification(self, advance: bool = False) -> None:
        """Test the manual Home Assistant address asynchronously."""

        if not self._read_homeassistant_values():
            return

        self.ha_manual_verified = False
        self.ha_manual_verified_host = ""
        self.ha_manual_verified_port = ""
        self.ha_status = "Checking the Home Assistant address..."
        self._replace_controls(
            [
                Static(self.ha_status, classes="settings-description"),
                Horizontal(
                    Button("Back", id="settings-ha-back"),
                    classes="settings-buttons",
                ),
            ],
        )
        self.run_worker(
            self._verify_manual_homeassistant(advance),
            name="settings-homeassistant-manual-verification",
            exclusive=True,
        )

    async def _verify_manual_homeassistant(self, advance: bool = False) -> None:
        """Check the manually entered Home Assistant HTTP endpoint."""

        host = self.ha_manual_host
        port = self.ha_manual_port
        discovery = HomeAssistantDiscovery(
            addresses=(host,),
            port=int(port),
            scheme="http",
            service_name="manual",
        )
        try:
            verified_address = await asyncio.to_thread(
                verify_homeassistant_connection,
                discovery,
            )
        except OSError, TimeoutError, RuntimeError, ValueError:
            self.ha_status = (
                f"Home Assistant did not respond at {host}:{port}. "
                "Check the IP address and HTTP port."
            )
            self.ha_manual_verified = False
            self.ha_manual_verified_host = ""
            self.ha_manual_verified_port = ""
        else:
            self.ha_verified_address = verified_address
            self.ha_status = f"Home Assistant is responding at {host}:{port}."
            self.ha_manual_verified = True
            self.ha_manual_verified_host = host
            self.ha_manual_verified_port = port

        if advance and self.ha_manual_verified:
            self.show_mqtt_step()
        else:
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

        host = self.query_one("#settings-ha-host", Input).value.strip()
        port = self.query_one("#settings-ha-port", Input).value.strip()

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

        normalized_port = str(port_number)
        if host != self.ha_manual_verified_host or normalized_port != self.ha_manual_verified_port:
            self.ha_manual_verified = False

        self.ha_manual_host = host
        self.ha_manual_port = normalized_port
        return True

    def _homeassistant_summary(self) -> str:
        """Return a concise description of the selected HA configuration."""

        if self.ha_auto:
            if self.ha_discovery is None:
                return "Automatic discovery"
            return f"Automatic discovery ({self.ha_verified_address})"

        return f"Manual ({self.ha_manual_host}:{self.ha_manual_port})"

    def show_mqtt_step(self) -> None:
        """Display the MQTT configuration step."""

        self.step = 3

        content = self.query_one(
            "#settings-content",
            Static,
        )

        content.update(
            """[bold]Configuration Engine — Settings[/bold]

    MQTT connection

    These values control how Configuration Engine
    connects to Zigbee2MQTT."""
        )

        self._replace_controls(
            [
                Label(
                    "MQTT host",
                    classes="settings-label",
                ),
                Input(
                    value=self.mqtt_host,
                    id="settings-host",
                ),
                Label(
                    "MQTT port (use port 1883)",
                    classes="settings-label",
                ),
                Input(
                    value=self.mqtt_port,
                    id="settings-port",
                ),
                Label(
                    "MQTT username",
                    classes="settings-label",
                ),
                Input(
                    value=self.mqtt_username,
                    id="settings-username",
                ),
                Label(
                    "MQTT password",
                    classes="settings-label",
                ),
                Input(
                    value=self.mqtt_password,
                    password=True,
                    id="settings-password",
                ),
                Static(
                    "",
                    id="settings-error",
                    classes="settings-error",
                ),
                Horizontal(
                    Button(
                        "Test Connection",
                        id="settings-mqtt-test",
                    ),
                    Button(
                        "Next",
                        id="settings-mqtt-next",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="settings-mqtt-back",
                    ),
                    classes="settings-buttons",
                ),
            ],
        )

        self.call_after_refresh(lambda: self.query_one("#settings-host", Input).focus())

    def show_confirmation_step(self) -> None:
        """Display the settings confirmation step."""

        self.step = 4

        content = self.query_one(
            "#settings-content",
            Static,
        )

        if self.configuration_directory != self.original_configuration_directory:
            directory_message = "The Configuration Engine files will be moved to the new directory."
        else:
            directory_message = "The active configuration directory will not change."

        content.update(
            f"""[bold]Configuration Engine — Confirm Changes[/bold]

    Configuration directory:

    {self.configuration_directory}

    {directory_message}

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

    Press Save to apply these settings."""
        )

        self._replace_controls(
            [
                Horizontal(
                    Button(
                        "Save",
                        id="settings-save",
                        variant="primary",
                    ),
                    Button(
                        "Back",
                        id="settings-confirmation-back",
                    ),
                    classes="settings-buttons",
                ),
            ],
        )

        self.call_after_refresh(lambda: self.query_one("#settings-save", Button).focus())

    def _replace_controls(self, widgets: list[Widget]) -> None:
        """Replace the controls, ignoring deferred mounts from older screens."""

        container = self.query_one(
            "#settings-box",
            Vertical,
        )
        self._controls_generation += 1
        generation = self._controls_generation

        for child in list(container.children):
            if child.id != "settings-content":
                child.remove()

        # Several screen transitions can happen before Textual refreshes.
        # Only the newest transition may mount its controls; otherwise a
        # delayed callback can resurrect buttons from an earlier screen.
        def mount_current_controls() -> None:
            if generation != self._controls_generation:
                return
            container.mount(*widgets)

        self.call_after_refresh(mount_current_controls)

    def _read_mqtt_values(self) -> bool:
        """Read and validate MQTT settings."""

        host = self.query_one("#settings-host", Input).value.strip()
        port = self.query_one("#settings-port", Input).value.strip()
        username = self.query_one("#settings-username", Input).value.strip()
        password = self.query_one("#settings-password", Input).value

        error = self.query_one("#settings-error", Static)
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
        except RuntimeError:
            self._show_error(
                f"Unable to connect to the MQTT broker at "
                f"{self.mqtt_host}:{self.mqtt_port}. "
                "Check the MQTT settings, then press Back to correct them."
            )
            return

        self._show_success("MQTT connected; Zigbee2MQTT bridge is online.")

    def next_step(self) -> None:
        """Advance to the next Settings step."""

        if self.step == 1:
            if self.ha_auto:
                self.start_homeassistant_discovery()
            else:
                self.show_homeassistant_step()
            return

        if self.step == 2:
            if not self._read_homeassistant_values():
                return
            if self.ha_auto or self.ha_manual_verified:
                self.show_mqtt_step()
            else:
                self.start_manual_homeassistant_verification()
            return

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
            except RuntimeError:
                self._show_error(
                    f"Unable to connect to the MQTT broker at "
                    f"{self.mqtt_host}:{self.mqtt_port}. "
                    "Check the MQTT settings, then press Back to correct them."
                )
                return

            self.show_confirmation_step()

    def previous_step(self) -> None:
        """Return to the previous Settings step."""

        if self.step == 2:
            self.show_directory_step()
            return

        if self.step == 3:
            self.show_homeassistant_step()
            return

        if self.step == 4:
            self.show_mqtt_step()

    def on_input_changed(self, event: Input.Changed) -> None:
        """Invalidate a manual Home Assistant test when its address changes."""

        if self.step != 2 or self.ha_auto:
            return

        if event.input.id == "settings-ha-host":
            value_changed = event.value.strip() != self.ha_manual_host
        elif event.input.id == "settings-ha-port":
            value_changed = event.value.strip() != self.ha_manual_port
        else:
            return

        # Rebuilding the manual screen restores the saved values and may emit
        # Input.Changed events. Those are not user edits and must not erase the
        # result of the connection test.
        if not value_changed:
            return

        self.ha_manual_verified = False
        self.ha_manual_verified_host = ""
        self.ha_manual_verified_port = ""
        self.ha_status = "Address changed. Test the connection before continuing."

        try:
            status = self.query_one("#settings-error", Static)
        except NoMatches:
            return

        status.remove_class(
            "settings-error", "settings-success", "settings-warning", "settings-description"
        )
        status.add_class("settings-warning")
        status.update(self.ha_status)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle Settings buttons."""

        button_id = event.button.id

        if button_id == "settings-directory-back":
            self.action_cancel()
            return

        if button_id == "settings-directory-change":
            self.change_directory()
            return

        if button_id == "settings-directory-next":
            self.next_step()
            return

        if button_id == "settings-directory-edit-back":
            self.show_directory_step()
            return

        if button_id == "settings-directory-use":
            self._use_directory()
            return

        if button_id == "settings-ha-back":
            self.previous_step()
            return

        if button_id == "settings-ha-auto":
            self._capture_manual_homeassistant_values()
            self.ha_auto = True
            self.start_homeassistant_discovery()
            return

        if button_id == "settings-ha-manual":
            if not self.ha_manual_host and self.ha_discovery is not None:
                self.ha_manual_host = (
                    self.ha_verified_address or self.ha_discovery.preferred_address
                )
                self.ha_manual_port = str(self.ha_discovery.port)

            self.ha_auto = False
            self.ha_manual_verified = False
            self.show_homeassistant_step()
            return

        if button_id == "settings-ha-retry":
            self.start_homeassistant_discovery()
            return

        if button_id == "settings-ha-test":
            self.start_manual_homeassistant_verification()
            return

        if button_id == "settings-ha-next":
            if self.ha_auto:
                if self._read_homeassistant_values():
                    self.show_mqtt_step()
            else:
                self.start_manual_homeassistant_verification(advance=True)
            return

        if button_id == "settings-mqtt-back":
            self.previous_step()
            return

        if button_id == "settings-mqtt-test":
            self.test_zigbee2mqtt()
            return

        if button_id == "settings-mqtt-next":
            self.next_step()
            return

        if button_id == "settings-confirmation-back":
            self.previous_step()
            return

        if button_id == "settings-save":
            self.save()

    def _remove_old_configuration_directory(
        self,
        directory: Path,
    ) -> None:
        """Remove the old configuration directory after relocation."""

        if not directory.exists():
            return

        entries = list(directory.iterdir())

        if entries:
            remaining = ", ".join(entry.name for entry in entries)
            raise OSError(f"The directory is not empty. Remaining items: {remaining}")

        directory.rmdir()

    def save(self) -> None:
        """Persist settings and relocate the configuration when requested."""

        source = self.original_configuration_directory.resolve()
        destination = self.configuration_directory.resolve()
        moved = source != destination
        configuration_moved = False

        if moved:
            close_logging()

        try:
            if moved:
                self._validate_move_destination(source, destination)
                self._move_configuration(source, destination)
                configuration_moved = True

                try:
                    configure_logging(destination)
                except OSError as exc:
                    self.notify(
                        f"File logging is unavailable: {exc}",
                        severity="warning",
                    )

            self._save_configuration(destination)
            write_location_pointer(destination)

        except (
            OSError,
            TypeError,
            ValueError,
            yaml.YAMLError,
        ) as exc:
            if configuration_moved:
                close_logging()

                try:
                    self._move_configuration(destination, source)
                except OSError as rollback_exc:
                    try:
                        configure_logging(source)
                    except OSError as logging_exc:
                        self.notify(
                            f"File logging is unavailable: {logging_exc}",
                            severity="warning",
                        )

                    self.notify(
                        f"Unable to save settings: {exc}. Rollback also failed: {rollback_exc}",
                        severity="error",
                    )
                    return

            try:
                configure_logging(source)
            except OSError as logging_exc:
                self.notify(
                    f"File logging is unavailable: {logging_exc}",
                    severity="warning",
                )

            self._show_error(f"Unable to save settings: {exc}")
            return

        cleanup_warning = None

        if moved:
            try:
                self._remove_old_configuration_directory(source)
            except OSError as exc:
                cleanup_warning = (
                    "Your settings were saved successfully, and the new "
                    "configuration directory is active.\n\n"
                    f"However, the old directory could not be removed:\n"
                    f"{source}\n\n"
                    f"Reason: {exc}\n\n"
                    "Close any applications using the old directory. "
                    "You can remove it manually after checking its contents."
                )

        if cleanup_warning:

            def dismiss_settings(_: None) -> None:
                self.dismiss(destination)

            self.app.push_screen(
                DirectoryCleanupWarning(cleanup_warning),
                callback=dismiss_settings,
            )
        else:
            self.dismiss(destination)

    def _save_configuration(self, directory: Path) -> None:
        """Save MQTT configuration and credentials."""

        configuration_path = configuration_file(directory)
        credentials_path = credentials_file(directory)

        old_configuration = ConfigurationLoader.load(
            configuration_path,
        )

        mqtt = MqttConfiguration(
            host=self.mqtt_host,
            port=int(self.mqtt_port),
        )

        configuration = Configuration(
            backend=old_configuration.backend,
            mqtt=mqtt,
            homeassistant=HomeAssistantConfiguration(
                auto=self.ha_auto,
                host=self.ha_manual_host,
                port=int(self.ha_manual_port),
            ),
        )

        ConfigurationLoader.save(
            configuration_path,
            configuration,
        )

        credentials = MqttCredentials(
            username=self.mqtt_username,
            password=self.mqtt_password,
        )

        CredentialsLoader.save(
            credentials_path,
            credentials,
        )

    def _validate_move_destination(
        self,
        source: Path,
        destination: Path,
    ) -> None:
        """Validate a configuration relocation destination."""

        source = source.resolve()
        destination = destination.resolve()

        if source == destination:
            return

        if destination.exists():
            if not destination.is_dir():
                raise ValueError("The selected configuration path exists but is not a directory.")

            entries: list[Path] = []

            for entry in destination.iterdir():
                if entry.name != "location.yaml":
                    entries.append(entry)

            if entries:
                raise ValueError("The selected directory is not empty.")
        elif not destination.parent.exists():
            raise ValueError(
                "The parent directory of the selected configuration directory does not exist."
            )

        if destination.is_relative_to(source):
            raise ValueError(
                "The new configuration directory cannot be inside the "
                "current configuration directory."
            )

    def _move_configuration(
        self,
        source: Path,
        destination: Path,
    ) -> None:
        """Move the Configuration Engine payload to another directory."""

        source = source.resolve()
        destination = destination.resolve()

        if source == destination:
            return

        destination.mkdir(
            parents=True,
            exist_ok=True,
        )

        names = (
            "config.yaml",
            "config.yaml.lock",
            "config.yaml.bak",
            "credentials.yaml",
            "credentials.yaml.lock",
            "credentials.yaml.bak",
            "profiles",
            "logs",
        )

        moved: list[tuple[Path, Path]] = []

        try:
            for name in names:
                source_path = source / name

                if not source_path.exists():
                    continue

                destination_path = destination / name

                if destination_path.exists():
                    raise FileExistsError(f"Destination already contains {name}.")

                if source_path.is_file():
                    original_mode = stat.S_IMODE(
                        source_path.stat().st_mode,
                    )

                    source_path.chmod(
                        original_mode | stat.S_IWUSR,
                    )

                    try:
                        shutil.move(
                            str(source_path),
                            str(destination_path),
                        )
                    except OSError:
                        if source_path.exists():
                            source_path.chmod(original_mode)

                        raise

                    if destination_path.exists():
                        destination_path.chmod(original_mode)

                else:
                    shutil.move(
                        str(source_path),
                        str(destination_path),
                    )

                moved.append(
                    (
                        destination_path,
                        source_path,
                    )
                )

        except OSError:
            for moved_path, original_path in reversed(moved):
                if not moved_path.exists():
                    continue

                original_path.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                if moved_path.is_file():
                    original_mode = stat.S_IMODE(
                        moved_path.stat().st_mode,
                    )

                    moved_path.chmod(
                        original_mode | stat.S_IWUSR,
                    )

                    shutil.move(
                        str(moved_path),
                        str(original_path),
                    )

                    original_path.chmod(original_mode)

                else:
                    shutil.move(
                        str(moved_path),
                        str(original_path),
                    )

            if destination.exists():
                entries = list(destination.iterdir())

                if not entries:
                    destination.rmdir()

            raise

    def _show_error(self, message: str) -> None:
        """Display a Settings error."""

        try:
            error = self.query_one(
                "#settings-error",
                Static,
            )
        except NoMatches:
            self.notify(
                message,
                severity="error",
            )
            return

        error.remove_class("settings-success")
        error.add_class("settings-error")
        error.update(message)

    def _show_success(self, message: str) -> None:
        """Display a successful operation in Settings."""

        try:
            status = self.query_one(
                "#settings-error",
                Static,
            )
        except NoMatches:
            self.notify(message)
            return

        status.remove_class("settings-error")
        status.add_class("settings-success")
        status.update(message)

    def action_cancel(self) -> None:
        """Cancel Settings without changing anything."""

        self.dismiss(None)
