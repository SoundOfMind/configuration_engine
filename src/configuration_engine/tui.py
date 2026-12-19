from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Mapping
from dataclasses import replace
from enum import IntEnum
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar

from rich.console import ConsoleRenderable, RichCast
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Unmount
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
)

from configuration_engine.app_logging import configure_logging
from configuration_engine.configuration_engine import ConfigurationEngine
from configuration_engine.configuration_loader import ConfigurationLoader
from configuration_engine.configuration_paths import (
    active_configuration_directory,
    application_lock_file,
    configuration_file,
    credentials_file,
    default_configuration_directory,
    profiles_directory,
)
from configuration_engine.credentials_loader import CredentialsLoader
from configuration_engine.device_compliance import DeviceCompliance
from configuration_engine.device_summary import DeviceSummary
from configuration_engine.first_run import FirstRunScreen
from configuration_engine.locks import (
    FileLock,
    LockUnavailableError,
)
from configuration_engine.profile import Profile
from configuration_engine.profile_difference import ProfileApplyResult
from configuration_engine.profile_repository import ProfileRepository
from configuration_engine.settings import SettingsScreen

logger = logging.getLogger("configuration_engine")


class Command(IntEnum):
    PROFILE_LIST = 0
    PROFILES_COMPARE = 1
    PROFILE_CREATE_PARTIAL = 2
    DEVICE_INFO = 3
    DEVICE_SNAPSHOT = 4
    DEVICE_ANALYZE = 5
    DEVICE_CAPTURE = 6
    DEVICE_COMPARE = 7
    DEVICE_APPLY = 8
    PROGRAM_SETUP = 9
    NOT_DEFINED = -1


DEVICE_REQUIRED_COMMANDS = {
    Command.DEVICE_INFO,
    Command.DEVICE_SNAPSHOT,
    Command.DEVICE_ANALYZE,
    Command.DEVICE_CAPTURE,
    Command.DEVICE_COMPARE,
    Command.DEVICE_APPLY,
}


class CommandProgress(IntEnum):
    INACTIVE = 0
    WAITING_FOR_USER_1 = 1
    WAITING_FOR_USER_2 = 2
    WAITING_FOR_USER_3 = 3
    WAITING_FOR_USER_4 = 4
    WAITING_FOR_READ_1 = 5
    WAITING_FOR_READ_2 = 6
    WAITING_FOR_READ_WRITE_FINAL = 7
    WAITING_FOR_USER_FINAL_ESC = 8


class ProfileNameInputMode(IntEnum):
    INACTIVE = 0
    CAPTURE = 1
    RENAME = 2
    PARTIAL_PROFILE = 3


class SelectionListMode(IntEnum):
    INACTIVE = 0
    DEVICE = 1
    PROFILE_SELECTOR = 2
    PROFILE_BROWSER = 3


class ExitConfirmationScreen(ModalScreen[bool]):
    """Ask the user to confirm exiting Configuration Engine."""

    ESCAPE_TO_MINIMIZE = False

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "stay", "Stay", show=False),
    ]

    DEFAULT_CSS = """
    ExitConfirmationScreen {
        align: center middle;
        background: $background 60%;
    }

    #exit-confirmation-dialog {
        width: 56;
        height: auto;
        border: round $accent;
        background: $surface;
        padding: 1 2;
    }

    #exit-confirmation-title {
        height: auto;
        text-style: bold;
        content-align: center middle;
        margin-bottom: 1;
    }

    #exit-confirmation-message {
        height: auto;
        content-align: center middle;
        margin-bottom: 1;
    }

    #exit-confirmation-buttons {
        height: 3;
        align: center middle;
    }

    #exit-confirmation-buttons Button {
        margin: 0 1;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="exit-confirmation-dialog"):
            yield Static("Exit Configuration Engine?", id="exit-confirmation-title")
            yield Static(
                "Are you sure you want to exit?",
                id="exit-confirmation-message",
            )
            with Horizontal(id="exit-confirmation-buttons"):
                yield Button("Stay", id="stay", variant="primary")
                yield Button("Exit", id="exit", variant="error")

    def on_mount(self) -> None:
        """Default focus to the safe choice."""

        self.query_one("#stay", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Dismiss the dialog with the user's explicit choice."""

        self.dismiss(event.button.id == "exit")

    def action_stay(self) -> None:
        """Treat Escape as a decision to stay in the application."""

        self.dismiss(False)


class StartupErrorScreen(ModalScreen[None]):
    """Display a startup error that requires acknowledgment."""

    ESCAPE_TO_MINIMIZE = False

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "dismiss_error", "Dismiss", show=False),
    ]

    DEFAULT_CSS = """
    StartupErrorScreen {
        align: center middle;
        background: $background 60%;
    }

    #startup-error-dialog {
        width: 72;
        height: auto;
        border: round $warning;
        background: $surface;
        padding: 1 2;
    }

    #startup-error-title {
        height: auto;
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }

    #startup-error-message {
        height: auto;
        margin-bottom: 1;
    }

    #startup-error-buttons {
        height: 3;
        align: center middle;
    }
    """

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical(id="startup-error-dialog"):
            yield Static("Startup Error", id="startup-error-title")
            yield Static(self.message, id="startup-error-message")
            with Horizontal(id="startup-error-buttons"):
                yield Button("OK", id="dismiss", variant="primary")

    def on_mount(self) -> None:
        """Focus the acknowledgment button."""

        self.query_one("#dismiss", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Dismiss the error after acknowledgment."""

        if event.button.id == "dismiss":
            self.dismiss()

    def action_dismiss_error(self) -> None:
        """Allow Escape to dismiss the error."""

        self.dismiss()


class ProfileCheckbox(Checkbox):
    """Checkbox with conventional square indicators."""

    @property
    def _button(self) -> Content:
        return Content.from_text("[✓]" if self.value else "[ ]")


class ConfigurationApp(App[None]):
    """Interactive Configuration Engine terminal application."""

    TITLE = "Configuration Engine"
    CSS_PATH = "tui.tcss"

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "back", "Back"),
        Binding("question_mark", "help", "Help"),
    ]

    def __init__(self) -> None:
        super().__init__()

        self.active_command: Command = Command.NOT_DEFINED
        self._command_progress: CommandProgress = CommandProgress.INACTIVE
        self.configuration_directory = default_configuration_directory()
        self.help_previous_workspace: list[str] = []
        self.help_previous_focus: str | None = None
        self.help_previous_title: str | None = None
        self.help_previous_instruction: str | None = None
        self.operation_failed = False
        self.operation_abandoned = False
        self.operation_task: asyncio.Task[None] | None = None
        self.exit_confirmation_open = False
        self.application_lock: FileLock | None = None
        self._device_engine: ConfigurationEngine | None = None
        self._device_engine_configuration_path: Path | None = None
        self.device_status: dict[str, str] = {}
        self.profiles_available: list[str] = []
        self.profile_list_selected_profile: str = ""
        self.profile_compare_first: str = ""
        self.profile_compare_second: str = ""
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.profile_deleting_active = False
        self.partial_profile_selected_all = False
        self.partial_profile_new_profile: str = ""
        self.partial_profile_property_names: list[str] = []
        self.selection_list_mode = SelectionListMode.INACTIVE
        self.snapshot_device: str = ""
        self.capture_device: str = ""
        self.capture_profile_name = ""
        self.compare_model_mismatch_pending = False
        self.compare_device: str = ""
        self.compare_device_profile: str = ""
        self.apply_device: str = ""
        self.apply_profile: str = ""
        self.apply_profile_data: Profile | None = None
        self.apply_manufacturer: str = ""

    @property
    def command_progress(self) -> CommandProgress:
        """Return the current command progress."""
        return self._command_progress

    def device_status_class(self, device_name: str) -> str:
        """Return the CSS class representing a device's session status."""

        status = self.device_status.get(device_name)

        if status == "success":
            return "device-success"

        if status == "unavailable":
            return "device-unavailable"

        return ""

    def configuration_path(self) -> Path:
        """Return the application's configuration file path."""

        return configuration_file(self.configuration_directory)

    def _get_device_engine(self) -> ConfigurationEngine:
        """Return the device engine for the active configuration."""

        configuration_path = self.configuration_path()

        if (
            self._device_engine is None
            or self._device_engine_configuration_path != configuration_path
        ):
            self._device_engine = ConfigurationEngine.from_file(configuration_path)
            self._device_engine_configuration_path = configuration_path

        return self._device_engine

    @property
    def devices_available(self) -> tuple[DeviceSummary, ...]:
        """Return the currently discovered devices."""

        if self._device_engine is None:
            return ()

        return self._device_engine.devices_available

    @property
    def devices_compliant(self) -> Mapping[str, DeviceCompliance]:
        """Return manufacturer compliance by model ID."""

        if self._device_engine is None:
            return MappingProxyType({})

        return self._device_engine.devices_compliant

    def _configuration_directory(self) -> Path:
        """Return the initialized configuration directory."""

        if self.configuration_directory is None:
            raise RuntimeError(
                "Configuration directory has not been initialized.",
            )

        return self.configuration_directory

    def profile_repository(self) -> ProfileRepository:
        """Return the application's profile repository."""

        return ProfileRepository(
            profiles_directory(self.configuration_directory),
        )

    def _read_profile(
        self,
        repository: ProfileRepository,
        profile_name: str,
    ) -> Profile:
        """Read and normalize a profile using current device information."""

        profile = repository.read(profile_name)

        if profile.model is None:
            return profile

        compliance = self.devices_compliant.get(profile.model)

        if compliance is None or not compliance.valid:
            return profile

        if profile.vendor == compliance.manufacturer:
            return profile

        updated_profile = replace(
            profile,
            vendor=compliance.manufacturer,
        )

        repository.write(profile_name, updated_profile)

        return updated_profile

    def make_device_list_item(
        self,
        number: int,
        device: DeviceSummary,
    ) -> ListItem:
        """Create a device list item with its current session status."""

        name = device.friendly_name or device.ieee_address

        return ListItem(
            Label(f"{number:>2}  {name}"),
            classes=self.device_status_class(device.friendly_name),
        )

    def mark_device_success(self, device_name: str) -> None:
        """Mark a device as successfully contacted this session."""

        self.device_status[device_name] = "success"
        self.refresh_device_list_item(device_name)

    def mark_device_unavailable(self, device_name: str) -> None:
        """Mark a device as unavailable or unresponsive."""

        self.device_status[device_name] = "unavailable"
        self.refresh_device_list_item(device_name)

    def refresh_device_list_item(self, device_name: str) -> None:
        """Update the displayed status color for a device."""

        device_list = self.query_one("#device-inventory-list", ListView)

        for index, device in enumerate(
            self.devices_available,
            start=1,
        ):
            if device.friendly_name != device_name:
                continue

            if index - 1 >= len(device_list.children):
                return

            item = device_list.children[index - 1]
            if not isinstance(item, ListItem):
                return

            item.remove_class("device-success")
            item.remove_class("device-unavailable")
            status_class = self.device_status_class(device_name)
            if status_class:
                item.add_class(status_class)

            return

    def compose(self) -> ComposeResult:
        yield Header()

        with Horizontal(id="main"):
            with Vertical(id="devices"):
                yield Static("Devices", classes="pane-title")
                yield ListView(id="device-inventory-list")
                yield Static("Tab: switch window\n?: help", id="devices-instruction")

            with Vertical(id="command"):
                yield Static("Command", classes="pane-title")
                yield Static("", id="command-title", markup=True)
                with Vertical(id="command-workspace"):
                    yield ListView(id="command-list")
                    with VerticalScroll(id="help-view"):
                        yield Static("", id="help-content")

                    with Vertical(id="selection-view"):
                        yield ListView(id="selection-list")
                        with VerticalScroll(id="partial-profile-selection"):
                            pass

                    with VerticalScroll(id="detail-view"):
                        yield Static("", id="detail-content")

                    yield Input(placeholder="Profile name", id="profile-name-input")

                    yield DataTable(id="compare-view")

                yield Static("", id="instruction")

    def hide_navigation_chrome(self) -> None:
        """Hide normal navigation decorations while a modal is open."""

        self.query_one("#devices").query_one(".pane-title").display = False
        self.query_one("#command").query_one(".pane-title").display = False
        self.query_one("#devices-instruction").display = False
        self.query_one("#instruction").display = False

    def show_navigation_chrome(self) -> None:
        """Restore normal navigation decorations after a modal closes."""

        self.query_one("#devices").query_one(".pane-title").display = True
        self.query_one("#command").query_one(".pane-title").display = True
        self.query_one("#devices-instruction").display = True
        self.query_one("#instruction").display = True

    # if PROFILES_COMPARE
    #   device is first profile name
    #   profile is second profile name

    # if PROFILE_CREATE_PARTIAL
    #   device is source profile name
    #   profile is partial profile name

    def update_command_title(
        self,
        command_name: str = "",
        device: str = "",
        profile: str = "",
    ) -> None:
        """Update the command and context displayed at the top of the pane."""

        title = self.query_one("#command-title", Static)
        if not command_name:
            title.update("")
            return

        lines = [f"Command: [cyan]{command_name.replace('_', ' ').title()}[/cyan]"]
        if device:
            if not profile:
                match command_name:
                    case Command.PROFILES_COMPARE.name:
                        lines.append(f"Profile: [cyan]{device}[/cyan]")

                    case Command.PROFILE_CREATE_PARTIAL.name:
                        lines.append(f"Source Profile: [cyan]{device}[/cyan]")

                    case _:
                        lines.append(f"Device: [cyan]{device}[/cyan]")

            else:
                match command_name:
                    case Command.PROFILES_COMPARE.name:
                        lines.append(f"Profiles: [cyan]{device}[/cyan] vs [cyan]{profile}[/cyan]")

                    case Command.PROFILE_CREATE_PARTIAL.name:
                        lines.append(
                            f"Source Profile: [cyan]{device}[/cyan] Partial Profile: [cyan]{profile}[/cyan]"
                        )

                    case Command.DEVICE_CAPTURE.name:
                        lines.append(
                            f"Profile: [cyan]{profile}[/cyan] captured from Device: [cyan]{device}[/cyan]"
                        )

                    case Command.DEVICE_COMPARE.name:
                        lines.append(
                            f"Device: [cyan]{device}[/cyan] vs Profile: [cyan]{profile}[/cyan]"
                        )

                    case Command.DEVICE_APPLY.name:
                        lines.append(
                            f"Device: [cyan]{device}[/cyan] written from Profile: [cyan]{profile}[/cyan]"
                        )

        title.update("\n".join(lines))

    def update_instruction(
        self,
        message: str,
        error: bool = False,
    ) -> None:
        """Update the instruction at the bottom of the command pane."""

        instruction = self.query_one("#instruction", Static)
        if error:
            instruction.add_class("instruction-error")
        else:
            instruction.remove_class("instruction-error")

        instruction.update(message)

    def show_operation_failure(
        self,
        message: str,
    ) -> None:
        """Display an operation failure and keep Esc available to return."""

        self.operation_failed = True
        self.update_instruction(
            f"{message}\n"
            f"Command: {self.active_command.name}, "
            f"Progress: {self.command_progress.name}\n"
            "Press Esc to return.",
            error=True,
        )

    async def _populate_selection_list(
        self,
        items: list[str],
        mode: SelectionListMode,
    ) -> ListView:
        """Populate the shared selection list and record what its items represent."""

        selection_list = self.query_one("#selection-list", ListView)
        await selection_list.clear()
        self.selection_list_mode = mode

        repository = None
        if mode in (
            SelectionListMode.PROFILE_BROWSER,
            SelectionListMode.PROFILE_SELECTOR,
        ):
            repository = self.profile_repository()

        for item in items:
            label: str | Text = item

            if repository is not None:
                try:
                    profile = repository.read(item)
                    if profile.partial_profile:
                        label = Text.assemble(
                            ("P", "white on purple"),
                            " ",
                            item,
                        )

                except OSError, ValueError:
                    pass

            await selection_list.append(ListItem(Label(label)))

        if items:
            selection_list.index = 0
        else:
            selection_list.index = None

        return selection_list

    async def _show_device_selector(self) -> None:
        """Populate and display the shared list with available devices."""

        device_names = [device.friendly_name for device in self.devices_available]
        selection_list = await self._populate_selection_list(
            device_names,
            SelectionListMode.DEVICE,
        )

        self.query_one("#selection-view").display = True
        selection_list.display = True

        if device_names:
            self.call_after_refresh(selection_list.focus)

    async def _populate_profile_list(self) -> bool:
        """Populate the shared selection list with profiles available for browsing."""

        repository = self.profile_repository()
        self.profiles_available = sorted(repository.list(), key=str.casefold)
        selection_list = await self._populate_selection_list(
            self.profiles_available,
            SelectionListMode.PROFILE_BROWSER,
        )

        self.query_one("#selection-view").display = True
        selection_list.display = True

        if not self.profiles_available:
            self.update_instruction("No profiles found. Press Esc to return.")
            return False

        self.call_after_refresh(selection_list.focus)
        return True

    def _start_operation(
        self,
        operation: Coroutine[Any, Any, None],
        progress: CommandProgress,
    ) -> None:
        """Start an operation with its running state set before it can yield."""

        self.operation_abandoned = False
        self._command_progress = progress
        self.operation_task = asyncio.create_task(self._run_operation(operation))

    async def _run_operation(self, operation: Coroutine[Any, Any, None]) -> None:
        """Run an operation and finalize any pending abandonment after it ends."""

        try:
            await operation
        finally:
            if self.operation_abandoned:
                self._return_to_command_list()

            if self.operation_task is asyncio.current_task():
                self.operation_task = None

    def _finish_abandoned_operation(self) -> bool:
        """Return to the command list after an abandoned operation has finished."""

        if not self.operation_abandoned:
            return False

        self._return_to_command_list()
        return True

    async def _command_dispatcher_initialize(
        self,
        command: Command,
    ) -> None:
        """Initialize a new command after checking its requirements."""
        # on_list_view_selected()  case "command-list"

        if command == Command.NOT_DEFINED:
            return

        if command in DEVICE_REQUIRED_COMMANDS:
            if not await self.refresh_devices():
                return

            if not self.devices_available:
                self.update_instruction(
                    "No devices found through Zigbee2MQTT.\n"
                    "Add or pair a device, then press R to refresh."
                )

                return

        self.active_command = command
        self.query_one(f"#command-{self.active_command.name.lower()}", ListItem).add_class(
            "active-command"
        )

        await self._command_dispatcher_forward()

    def _command_dispatcher_progress(self, progress: CommandProgress) -> None:
        """Set the command progress."""

        if progress != CommandProgress.INACTIVE:
            self._command_progress = progress

    async def _command_dispatcher_forward(self) -> None:
        """Manage command handling forward."""

        command_list = self.query_one("#command-list", ListView)

        if (  # ignore Enter when command is waiting for Esc
            self.operation_failed
            or self.command_progress == CommandProgress.WAITING_FOR_USER_FINAL_ESC
        ):
            return

        command_title = self.query_one("#command-title", Static)

        match self.active_command:
            case Command.PROFILE_LIST:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        self.query_one("#detail-view").display = False
                        if self.profiles_available:
                            self.selection_list_mode = SelectionListMode.PROFILE_BROWSER
                            self.update_instruction("Select a profile.")
                            selector = self.query_one("#selection-list", ListView)
                            selector.display = True
                            self.call_after_refresh(selector.focus)
                        else:
                            self.profile_list_selected_profile = ""
                            if await self._populate_profile_list():
                                self.update_instruction("Select a profile.")
                            else:
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  case "selection-list"
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        if not await self.show_profile():
                            self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_2:  # deleting a profile
                        # on_key()  profile_delete_1()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_3

                    case CommandProgress.WAITING_FOR_USER_3:  # deleted a profile
                        # on_key()  if await self.profile_delete_2(event)
                        self.profiles_available = []
                        self._command_progress = CommandProgress.INACTIVE
                        await self._command_dispatcher_forward()

            case Command.PROFILES_COMPARE:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        self.query_one("#compare-view").display = False
                        self.profile_compare_first = ""
                        self.profile_compare_second = ""
                        if not await self._show_profile_selector():
                            self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  _handle_profile_selection()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        self.update_command_title(
                            self.active_command.name,
                            self.profile_compare_first,
                        )

                        self.update_instruction("Select the second profile.")

                    case CommandProgress.WAITING_FOR_USER_2:
                        # on_list_view_selected()  _handle_profile_selection()
                        self.query_one("#selection-view").display = False
                        self.update_command_title(
                            self.active_command.name,
                            self.profile_compare_first,
                            self.profile_compare_second,
                        )

                        self._command_progress = CommandProgress.WAITING_FOR_READ_1
                        if await self.show_profile_differences():
                            self._command_progress = CommandProgress.WAITING_FOR_USER_3
                        else:
                            self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_3:
                        # on_key()  case Command.PROFILES_COMPARE:
                        self._command_progress = CommandProgress.WAITING_FOR_READ_1
                        await self.show_profiles_compare()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

            case Command.PROFILE_CREATE_PARTIAL:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        self.query_one("#detail-view").display = False
                        self.query_one("#partial-profile-selection", VerticalScroll).display = False
                        profile_name_input = self.query_one("#profile-name-input", Input)
                        profile_name_input.display = False
                        profile_name_input.value = ""
                        self.partial_profile_new_profile = ""
                        if self.profiles_available:
                            self.selection_list_mode = SelectionListMode.PROFILE_BROWSER
                            self.update_instruction("Select the source profile.")
                            selector = self.query_one("#selection-list", ListView)
                            selector.display = True
                            self.call_after_refresh(selector.focus)
                        else:
                            self.profile_list_selected_profile = ""
                            if await self._populate_profile_list():
                                self.update_instruction("Select the source profile.")
                            else:
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  case "selection-list"
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        self.update_command_title(
                            self.active_command.name,
                            self.profile_list_selected_profile,
                        )

                        if not await self.show_partial_profile_properties():
                            self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_2:
                        # on_key()  partial_profile_naming()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_3
                        self.profile_name_input_mode = ProfileNameInputMode.PARTIAL_PROFILE

                        self.query_one("#selection-view").display = False
                        self.query_one("#partial-profile-selection", VerticalScroll).display = False

                        profile_name_input = self.query_one("#profile-name-input", Input)
                        profile_name_input.placeholder = "New partial profile name"
                        profile_name_input.value = ""
                        profile_name_input.display = True
                        self.update_instruction(
                            "Enter the new partial profile name, then press Enter."
                        )

                        self.call_after_refresh(profile_name_input.focus)

                    case CommandProgress.WAITING_FOR_USER_3:
                        self.update_command_title(
                            self.active_command.name,
                            self.profile_list_selected_profile,
                            self.partial_profile_new_profile,
                        )

                        await self.save_partial_profile()

            case Command.DEVICE_INFO | Command.DEVICE_SNAPSHOT | Command.DEVICE_ANALYZE:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        self.query_one("#detail-view").display = False
                        self.update_instruction("Select the device.")
                        if not self.snapshot_device:
                            await self._show_device_selector()
                        else:
                            self.selection_list_mode = SelectionListMode.DEVICE
                            selector = self.query_one("#selection-list", ListView)
                            selector.display = True
                            self.call_after_refresh(selector.focus)

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  _handle_device_selection()
                        self.query_one("#selection-view").display = False
                        self.update_command_title(
                            self.active_command.name,
                            self.snapshot_device,
                        )

                        self.update_instruction("Please wait...")

                        match self.active_command:
                            case Command.DEVICE_INFO:
                                self._start_operation(
                                    self.show_device_info(),
                                    CommandProgress.WAITING_FOR_READ_1,
                                )

                            case Command.DEVICE_SNAPSHOT:
                                self._start_operation(
                                    self.show_device_snapshot(),
                                    CommandProgress.WAITING_FOR_READ_WRITE_FINAL,
                                )

                            case Command.DEVICE_ANALYZE:
                                self._start_operation(
                                    self.show_device_analyze(),
                                    CommandProgress.WAITING_FOR_READ_WRITE_FINAL,
                                )
                    case (
                        CommandProgress.WAITING_FOR_READ_1
                        | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                    ):
                        # show_device_info(), show_device_snapshot(), show_device_analyze()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

            case Command.DEVICE_CAPTURE:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        profile_name_input = self.query_one("#profile-name-input", Input)
                        profile_name_input.display = False
                        profile_name_input.value = ""
                        self.capture_profile_name = ""
                        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
                        self.update_instruction("Select the device.")
                        if not self.capture_device:
                            await self._show_device_selector()
                        else:
                            self.selection_list_mode = SelectionListMode.DEVICE
                            selector = self.query_one("#selection-list", ListView)
                            selector.display = True
                            self.call_after_refresh(selector.focus)

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  case "selection-list"
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        self.profile_name_input_mode = ProfileNameInputMode.CAPTURE
                        self.update_command_title(
                            self.active_command.name,
                            self.capture_device,
                        )

                        self.query_one("#selection-view").display = False
                        profile_name_input = self.query_one("#profile-name-input", Input)
                        profile_name_input.placeholder = "Profile name"
                        profile_name_input.value = ""
                        profile_name_input.display = True
                        self.update_instruction("Enter the profile name, then press Enter.")
                        self.call_after_refresh(profile_name_input.focus)

                    case CommandProgress.WAITING_FOR_USER_2:
                        # on_key()  capture_profile_naming()
                        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
                        self.update_command_title(
                            self.active_command.name,
                            self.capture_device,
                            self.capture_profile_name,
                        )

                        self.query_one("#profile-name-input", Input).display = False
                        self.update_instruction("Please wait...")
                        self._start_operation(
                            self.device_capture_profile(),
                            CommandProgress.WAITING_FOR_READ_1,
                        )

                    case (
                        CommandProgress.WAITING_FOR_READ_1
                        | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                    ):
                        # device_capture_profile()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

            case Command.DEVICE_COMPARE:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        self.query_one("#compare-view").display = False
                        self.compare_model_mismatch_pending = False
                        self.compare_device_profile = ""
                        self.update_instruction("Select the device.")
                        await self._show_device_selector()

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  _handle_device_selection()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        self.query_one("#selection-view").display = True
                        self.update_instruction("Select the profile.")
                        self.update_command_title(
                            self.active_command.name,
                            self.compare_device,
                        )

                        if not await self._show_profile_selector():
                            self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_2:
                        # on_list_view_selected()  _handle_profile_selection()
                        self.query_one("#selection-view").display = False
                        self.update_command_title(
                            self.active_command.name,
                            self.compare_device,
                            self.compare_device_profile,
                        )

                        device_model, profile_model = self._get_compare_models()
                        if (
                            device_model is not None
                            and profile_model is not None
                            and device_model != profile_model
                        ):
                            self.compare_model_mismatch_pending = True

                            self.update_instruction(
                                f"Device model is {device_model}; "
                                f"profile model is {profile_model}.\n"
                                "Models differ. Press Enter to compare anyway "
                                "or Esc to cancel.",
                            )

                            self._command_progress = CommandProgress.WAITING_FOR_USER_3
                        else:
                            self.query_one("#compare-view").display = True
                            self.update_instruction("Please wait...")
                            self._start_operation(
                                self.show_compare_device(),
                                CommandProgress.WAITING_FOR_READ_1,
                            )

                    case CommandProgress.WAITING_FOR_USER_3:
                        # on_key()  case Command.DEVICE_COMPARE:
                        self.query_one("#compare-view").display = True
                        self.update_instruction("Please wait...")
                        self._start_operation(
                            self.show_compare_device(),
                            CommandProgress.WAITING_FOR_READ_1,
                        )

                    case (
                        CommandProgress.WAITING_FOR_READ_1
                        | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                    ):
                        # show_compare_device()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

            case Command.DEVICE_APPLY:
                match self.command_progress:
                    case CommandProgress.INACTIVE:
                        # _command_dispatcher_initialize(); _command_dispatcher_backward()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_1
                        command_title.display = True
                        command_list.display = False
                        self.update_command_title(self.active_command.name)
                        self.query_one("#selection-view").display = True
                        self.query_one("#compare-view").display = False
                        self.apply_device = ""
                        self.apply_profile = ""
                        self.apply_manufacturer = ""
                        self.update_instruction("Select the device.")
                        await self._show_device_selector()

                    case CommandProgress.WAITING_FOR_USER_1:
                        # on_list_view_selected()  _handle_device_selection()
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        self.update_instruction("Select the profile.")
                        self.update_command_title(
                            self.active_command.name,
                            self.apply_device,
                        )

                        if not await self._show_profile_selector():
                            self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

                    case CommandProgress.WAITING_FOR_USER_2:
                        # Profile selected; begin read-only preparation.
                        # on_list_view_selected()  _handle_profile_selection()
                        self.query_one("#selection-view").display = False
                        self.update_command_title(
                            self.active_command.name,
                            self.apply_device,
                            self.apply_profile,
                        )

                        self._start_operation(
                            self.prepare_apply(),
                            CommandProgress.WAITING_FOR_READ_1,
                        )

                    case CommandProgress.WAITING_FOR_USER_3:
                        # Manufacturer correction confirmed; save it and continue.
                        # on_key()  case Command.DEVICE_APPLY:
                        await self.confirm_apply_manufacturer()

                    case CommandProgress.WAITING_FOR_USER_4:
                        # Final authorization received; begin applying.
                        # on_key()  case Command.DEVICE_APPLY:
                        self._start_operation(
                            self.show_apply(),
                            CommandProgress.WAITING_FOR_READ_1,
                        )

                    case (
                        CommandProgress.WAITING_FOR_READ_1
                        | CommandProgress.WAITING_FOR_READ_2
                        | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                    ):
                        self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL_ESC

    async def _command_dispatcher_backward(self) -> None:
        """Manage command handling backward."""

        if (
            self.operation_failed
            or (  # Normal return to command list after a command that hasn't started
                self.command_progress == CommandProgress.WAITING_FOR_USER_1
                and self.active_command != Command.PROGRAM_SETUP
            )
        ):
            self._return_to_command_list()
            return

        # Requested to leave the operation interface during lengthy operations.
        # DEVICE_APPLY cancellation disallowed - could leave device in dangerous state
        match self.active_command:
            case (
                Command.DEVICE_INFO
                | Command.DEVICE_SNAPSHOT
                | Command.DEVICE_ANALYZE
                | Command.DEVICE_CAPTURE
                | Command.DEVICE_COMPARE
            ):
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_READ_1
                        | CommandProgress.WAITING_FOR_READ_2
                        | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                    ):
                        if not self.operation_abandoned:
                            self.operation_abandoned = True
                            self.update_instruction(
                                "Finishing the current operation before returning "
                                "to the command list.\n"
                                "The result will be discarded; please wait."
                            )

                        return

            case Command.DEVICE_APPLY:  # Never interrupt a profile apply.
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_READ_1
                        | CommandProgress.WAITING_FOR_READ_2
                        | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                    ):
                        return

        match self.active_command:
            case Command.PROFILE_LIST:
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_USER_2
                        | CommandProgress.WAITING_FOR_USER_FINAL_ESC
                    ):
                        if self.profiles_available:
                            self._command_progress = CommandProgress.INACTIVE
                            await self._command_dispatcher_forward()
                        else:
                            self._return_to_command_list()

                    case CommandProgress.WAITING_FOR_USER_3:  # Esc from profile delete
                        if self.profiles_available:
                            self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        else:
                            self._return_to_command_list()

            case Command.PROFILES_COMPARE:
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_USER_2
                        | CommandProgress.WAITING_FOR_USER_3
                        | CommandProgress.WAITING_FOR_USER_FINAL_ESC
                    ):
                        if self.profiles_available and len(self.profiles_available) >= 2:
                            self._command_progress = CommandProgress.INACTIVE
                            await self._command_dispatcher_forward()
                        else:
                            self._return_to_command_list()

            case Command.PROFILE_CREATE_PARTIAL:
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_USER_2
                        | CommandProgress.WAITING_FOR_USER_FINAL_ESC
                    ):
                        if self.profiles_available:
                            self._command_progress = CommandProgress.INACTIVE
                            await self._command_dispatcher_forward()
                        else:
                            self._return_to_command_list()

                    case CommandProgress.WAITING_FOR_USER_3:
                        self._command_progress = CommandProgress.WAITING_FOR_USER_2
                        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE

                        self.query_one("#profile-name-input", Input).display = False
                        self.query_one("#selection-view").display = True
                        self.query_one("#partial-profile-selection", VerticalScroll).display = True

                        self.update_partial_profile_count()
                        self.update_instruction(
                            "S: Select All / Deselect All    Enter: Continue\nEsc: Back",
                        )

            case (
                Command.DEVICE_INFO
                | Command.DEVICE_SNAPSHOT
                | Command.DEVICE_ANALYZE
                | Command.DEVICE_CAPTURE
            ):
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_USER_2
                        | CommandProgress.WAITING_FOR_USER_3
                        | CommandProgress.WAITING_FOR_USER_FINAL_ESC
                    ):
                        self._command_progress = CommandProgress.INACTIVE
                        await self._command_dispatcher_forward()

            case Command.DEVICE_COMPARE | Command.DEVICE_APPLY:
                match self.command_progress:
                    case (
                        CommandProgress.WAITING_FOR_USER_2
                        | CommandProgress.WAITING_FOR_USER_3
                        | CommandProgress.WAITING_FOR_USER_4
                        | CommandProgress.WAITING_FOR_USER_FINAL_ESC
                    ):
                        if self.profiles_available:
                            self._command_progress = CommandProgress.INACTIVE
                            await self._command_dispatcher_forward()
                        else:
                            self._return_to_command_list()

    def _return_to_command_list(self) -> None:
        """Return from a command view to the command list."""

        if self.active_command != Command.NOT_DEFINED:
            self.query_one(f"#command-{self.active_command.name.lower()}", ListItem).remove_class(
                "active-command"
            )

        self.active_command = Command.NOT_DEFINED
        self._command_progress = CommandProgress.INACTIVE
        self.operation_failed = False
        self.operation_abandoned = False
        self.operation_task = None
        self.profiles_available = []
        self.profile_list_selected_profile = ""
        self.profile_compare_first = ""
        self.profile_compare_second = ""
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.profile_deleting_active = False
        self.partial_profile_selected_all = False
        self.partial_profile_new_profile = ""
        self.partial_profile_property_names = []
        self.snapshot_device = ""
        self.capture_device = ""
        self.capture_profile_name = ""
        self.compare_model_mismatch_pending = False
        self.compare_device = ""
        self.compare_device_profile = ""
        self.apply_device = ""
        self.apply_profile = ""
        self.apply_profile_data = None
        self.apply_manufacturer = ""
        self.query_one("#command-title").display = False
        self.query_one("#selection-view").display = False
        self.query_one("#detail-view").display = False
        self.selection_list_mode = SelectionListMode.INACTIVE
        profile_name_input = self.query_one("#profile-name-input", Input)
        profile_name_input.display = False
        profile_name_input.value = ""
        self.query_one("#compare-view").display = False

        self.update_command_title()
        self.update_instruction(
            "Choose a command.\nR: refresh device list\nEsc: exit Configuration Engine"
        )

        command_list = self.query_one("#command-list", ListView)
        command_list.display = True
        self.call_after_refresh(command_list.focus)

    async def _show_profile_selector(self) -> bool:
        """Populate the shared selection list with profiles for comparison or application."""

        repository = self.profile_repository()
        self.profiles_available = sorted(repository.list(), key=str.casefold)
        await self._populate_selection_list(
            self.profiles_available,
            SelectionListMode.PROFILE_SELECTOR,
        )

        if not self.profiles_available:
            self.update_instruction("No profiles found. Press Esc to return.")
            return False

        if self.active_command == Command.PROFILES_COMPARE and len(self.profiles_available) < 2:
            self.update_instruction(
                "At least two profiles required for comparison.\nPress Esc to return."
            )

            return False

        if self.active_command == Command.PROFILES_COMPARE:
            self.update_instruction("Select the first profile.")
        else:
            self.update_instruction("Select a profile.")

        selection_list = self.query_one("#selection-list", ListView)
        self.call_after_refresh(selection_list.focus)
        return True

    async def show_profile(self) -> bool:
        """Display the selected profile."""

        repository = self.profile_repository()

        try:
            profile = self._read_profile(repository, self.profile_list_selected_profile)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.show_operation_failure(f"Unable to read profile: {exc}")
            return False

        profile_name_input = self.query_one("#profile-name-input", Input)
        profile_name_input.value = ""
        profile_name_input.display = False
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.profile_deleting_active = False

        lines: list[str] = [f"Profile: {self.profile_list_selected_profile}"]
        if profile.vendor is not None:
            lines.append(f"Vendor: {profile.vendor}")

        if profile.model is not None:
            lines.append(f"Model: {profile.model}")

        lines.extend(
            [
                "",
                "Properties",
                "----------",
            ]
        )

        for property_name in sorted(profile.values):
            lines.append(
                f"{property_name:<34} {profile.values[property_name]}",
            )

        content = self.query_one("#detail-content", Static)
        content.update("\n".join(lines))
        self.query_one("#selection-view").display = False
        detail_view = self.query_one("#detail-view", VerticalScroll)
        detail_view.display = True
        detail_view.scroll_home(animate=False)
        self.update_instruction("N: Rename   D: Delete   Esc: Back")
        self.call_after_refresh(detail_view.focus)
        return True

    def profile_renaming_1(self) -> None:
        """Initialize profile renaming."""

        profile_name_input = self.query_one("#profile-name-input", Input)
        profile_name_input.placeholder = "New profile name"
        profile_name_input.value = self.profile_list_selected_profile
        profile_name_input.display = True
        self.profile_name_input_mode = ProfileNameInputMode.RENAME
        self.profile_deleting_active = False
        self.update_instruction("Use a new name and press Enter OR press Esc.")
        self.call_after_refresh(profile_name_input.focus)

    async def profile_renaming_2(self, event: events.Key) -> None:
        """Execute profile renaming."""

        profile_name_input = self.query_one("#profile-name-input", Input)

        if event.key == "escape":
            event.prevent_default()
            profile_name_input.display = False
            profile_name_input.value = ""
            self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
            self.update_instruction("N: Rename   D: Delete   Esc: Back")
            detail_view = self.query_one("#detail-view", VerticalScroll)
            self.call_after_refresh(detail_view.focus)
            return

        if event.key != "enter":
            return

        try:
            new_name = profile_name_input.value.strip()
            repository = self.profile_repository()
            repository.validate_profile_name(new_name)
        except ValueError as exc:
            event.prevent_default()
            self.update_instruction(
                f"Invalid profile name: {exc}",
                error=True,
            )

            return

        try:
            repository.rename_profile(
                self.profile_list_selected_profile,
                new_name,
            )
        except OSError as exc:
            event.prevent_default()
            self.update_instruction(
                f"Profile rename failed: {exc}",
                error=True,
            )

            return

        event.prevent_default()
        self.profile_list_selected_profile = new_name
        profile_name_input.display = False
        profile_name_input.value = ""
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.profiles_available = sorted(repository.list(), key=str.casefold)
        await self._populate_selection_list(
            self.profiles_available,
            SelectionListMode.PROFILE_BROWSER,
        )

        profile_list = self.query_one("#selection-list", ListView)
        if new_name in self.profiles_available:
            profile_list.index = self.profiles_available.index(new_name)
        elif self.profiles_available:
            profile_list.index = 0

        if not await self.show_profile():
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)

    async def profile_deleting_1(self, event: events.Key) -> None:
        """Initialize profile deletion."""

        await self._command_dispatcher_forward()
        self.profile_deleting_active = True
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.update_instruction(
            f"Delete profile {self.profile_list_selected_profile}?\nEnter: Confirm   Esc: Cancel"
        )

    async def profile_deleting_2(self, event: events.Key) -> bool:
        """Execute profile deletion."""

        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE

        if event.key == "escape":
            event.prevent_default()
            self.profile_deleting_active = False
            await self._command_dispatcher_backward()
            self.update_instruction("N: Rename   D: Delete   Esc: Back")
            detail_view = self.query_one("#detail-view", VerticalScroll)
            self.call_after_refresh(detail_view.focus)
            return False

        if event.key != "enter":
            return False

        event.prevent_default()
        profile_name = self.profile_list_selected_profile

        try:
            repository = self.profile_repository()
            repository.delete_profile(profile_name)
        except OSError as exc:
            await self.show_profile()
            self.update_instruction(
                f"Profile deletion failed: {exc}\nPress Esc to return to the profile list.",
                error=True,
            )

            return False

        self.profile_deleting_active = False
        self.profile_list_selected_profile = ""
        return True

    async def show_profile_differences(self) -> bool:
        """Display only the differences between two profiles."""

        try:
            repository = self.profile_repository()
            first_profile = self._read_profile(repository, self.profile_compare_first)
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)
            second_profile = self._read_profile(repository, self.profile_compare_second)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.show_operation_failure(f"Unable to read profiles: {exc}")
            return False

        difference = first_profile.compare_all(second_profile)
        table = self.query_one("#compare-view", DataTable)
        table.clear(columns=True)
        table.add_column("Property", width=32)
        table.add_column(self.profile_compare_first, width=30)
        table.add_column(self.profile_compare_second, width=30)
        table.add_row(
            "Manufacturer",
            first_profile.vendor or "Unknown",
            second_profile.vendor or "Unknown",
        )

        table.add_row(
            "Model",
            first_profile.model or "Unknown",
            second_profile.model or "Unknown",
        )

        if difference.is_empty:
            table.add_row("Profiles match.", "", "")
        else:
            for item in difference.differences:
                table.add_row(
                    item.property_name,
                    str(item.current_value),
                    str(item.desired_value),
                )

        self.update_instruction(
            "Esc: Choose different profiles.   Enter: Show complete comparison."
        )

        table.display = True
        self.call_after_refresh(table.focus)
        return True

    async def show_profiles_compare(self) -> bool:
        """Display the complete comparison of two profiles."""

        try:
            repository = self.profile_repository()
            first_profile = self._read_profile(repository, self.profile_compare_first)
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)
            second_profile = self._read_profile(repository, self.profile_compare_second)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.show_operation_failure(f"Unable to read profiles: {exc}")
            return False

        property_names = sorted(first_profile.values.keys() | second_profile.values.keys())

        table = self.query_one("#compare-view", DataTable)
        table.clear(columns=True)
        table.add_column("Property", width=32)
        table.add_column(self.profile_compare_first, width=30)
        table.add_column(self.profile_compare_second, width=30)
        table.add_row(
            "Manufacturer",
            first_profile.vendor or "Unknown",
            second_profile.vendor or "Unknown",
        )

        table.add_row(
            "Model",
            first_profile.model or "Unknown",
            second_profile.model or "Unknown",
        )

        for property_name in property_names:
            first_value = first_profile.values.get(property_name, "")
            second_value = second_profile.values.get(property_name, "")
            table.add_row(
                property_name,
                str(first_value),
                str(second_value),
            )

        self.update_instruction("Complete. Press Esc to return.")
        table.display = True
        self.call_after_refresh(table.focus)
        return True

    async def show_partial_profile_properties(self) -> bool:
        """Display the source profile properties as unchecked checkboxes."""

        try:
            repository = self.profile_repository()
            profile = self._read_profile(repository, self.profile_list_selected_profile)
        except (OSError, ValueError) as exc:
            self.show_operation_failure(f"Unable to read profile: {exc}")
            return False

        selection = self.query_one("#partial-profile-selection", VerticalScroll)
        await selection.remove_children()

        property_width = 34

        self.partial_profile_property_names = sorted(profile.values)

        for property_name in self.partial_profile_property_names:
            padding = " " * max(1, property_width - len(property_name))

            label = f"{property_name}{padding}{profile.values[property_name]}"

            await selection.mount(
                ProfileCheckbox(
                    label,
                    value=False,
                    classes="partial-profile-property",
                ),
            )

        self.query_one("#selection-list", ListView).display = False
        selection.display = True

        self.update_instruction(
            f"{len(profile.values)} properties available.\n"
            "S: Select All    Enter: Continue\n"
            "Esc: Back",
        )

        return True

    def update_partial_profile_count(self) -> None:
        """Update the selected profile property count."""

        selection = self.query_one("#partial-profile-selection", VerticalScroll)
        checkboxes = selection.query(ProfileCheckbox)

        selected_count = sum(checkbox.value for checkbox in checkboxes)
        total_count = len(checkboxes)

        self.update_instruction(
            f"{selected_count} of {total_count} properties selected.\n"
            "S: Select All / Deselect All    Enter: Continue\n"
            "Esc: Back",
        )

    def partial_profile_select_all(self) -> None:
        """Select or deselect all profile parameters."""

        selection = self.query_one("#partial-profile-selection", VerticalScroll)
        checkboxes = selection.query(ProfileCheckbox)

        self.partial_profile_selected_all = not self.partial_profile_selected_all
        for checkbox in checkboxes:
            checkbox.value = self.partial_profile_selected_all

    def partial_profile_has_checks(self) -> bool:
        """Test if any partial profile check boxes are selected."""

        selection = self.query_one("#partial-profile-selection", VerticalScroll)
        checkboxes = selection.query(ProfileCheckbox)
        for checkbox in checkboxes:
            if checkbox.value:
                return True

        return False

    async def save_partial_profile(self) -> None:
        """Save the selected properties as a new partial profile."""

        try:
            repository = self.profile_repository()
            source_profile = self._read_profile(repository, self.profile_list_selected_profile)

            if (
                self.partial_profile_new_profile.lower()
                == self.profile_list_selected_profile.lower()
            ):
                raise ValueError("A partial profile cannot overwrite its source profile.")

            selection = self.query_one("#partial-profile-selection", VerticalScroll)
            checkboxes = selection.query(ProfileCheckbox)

            selected_values = {}
            for property_name, checkbox in zip(
                self.partial_profile_property_names,
                checkboxes,
                strict=True,
            ):
                if checkbox.value:
                    selected_values[property_name] = source_profile.values[property_name]

            partial_profile = Profile(
                vendor=source_profile.vendor,
                model=source_profile.model,
                values=selected_values,
                partial_profile=1,
            )

            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)

            repository.save_new_profile(
                self.partial_profile_new_profile,
                partial_profile,
                overwrite=True,
            )

            self.profiles_available = sorted(repository.list(), key=str.casefold)
            await self._populate_selection_list(
                self.profiles_available,
                SelectionListMode.PROFILE_BROWSER,
            )
        except (OSError, ValueError) as exc:
            self.show_operation_failure(f"Partial profile save failed: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        self.update_instruction(
            f'Partial profile "{self.partial_profile_new_profile}" saved successfully.\n'
            "Press Esc to return.",
        )

        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)

    async def show_device_info(self) -> None:
        """Display device information."""

        try:
            await asyncio.sleep(0)
            if self._finish_abandoned_operation():
                return

            engine = ConfigurationEngine.from_file(self.configuration_path())
            info = await asyncio.to_thread(engine.info, self.snapshot_device)
            if self._finish_abandoned_operation():
                return

            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)
            definition = await asyncio.to_thread(engine.definition, self.snapshot_device)
            self.mark_device_success(self.snapshot_device)
            if self._finish_abandoned_operation():
                return
        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            if self._finish_abandoned_operation():
                return

            self.show_operation_failure(f"Device Info failed: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        supported = "Yes" if info.supported else "No"
        interview = info.interview_state or "Unknown"
        interview = interview.capitalize()

        lines = [
            f"Description  : {definition.description}",
            f"Manufacturer : {info.manufacturer}",
            f"Model        : {info.model_id}",
            f"Firmware     : {info.firmware or 'Unknown'}",
            "",
            f"IEEE Address    : {info.ieee_address}",
            f"Network Address : {info.network_address if info.network_address is not None else '-'}",
            f"Power Source    : {info.power_source or 'Unknown'}",
            f"Type            : {info.type or 'Unknown'}",
            f"Supported       : {supported}",
            f"OTA Support     : {'Yes' if definition.supports_ota else 'No'}",
            f"Interview       : {interview}",
        ]

        content = self.query_one("#detail-content", Static)
        content.update("\n".join(lines))
        detail_view = self.query_one("#detail-view", VerticalScroll)
        detail_view.display = True
        detail_view.scroll_home(animate=False)
        self.update_instruction("Press Esc to return.")
        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
        self.call_after_refresh(detail_view.focus)

    async def show_device_snapshot(self) -> None:
        """Capture and display the current snapshot."""

        try:
            await asyncio.sleep(0)
            if self._finish_abandoned_operation():
                return

            engine = ConfigurationEngine.from_file(self.configuration_path())
            info, snapshot = await asyncio.to_thread(
                engine.snapshot_with_info,
                self.snapshot_device,
            )

            self.mark_device_success(self.snapshot_device)
            if self._finish_abandoned_operation():
                return
        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            self.mark_device_unavailable(self.snapshot_device)
            if self._finish_abandoned_operation():
                return

            self.show_operation_failure(f"Device Snapshot failed: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        lines = [
            f"Backend      : {snapshot.backend}",
            f"Device       : {snapshot.device_id}",
            f"Manufacturer : {info.manufacturer}",
            f"Model        : {info.model_id}",
        ]

        lines.extend(
            [
                "Properties",
                "----------",
            ]
        )

        for property_name in sorted(snapshot.values):
            lines.append(f"{property_name:<34} {snapshot.values[property_name]}")

        content = self.query_one("#detail-content", Static)
        content.update("\n".join(lines))
        detail_view = self.query_one("#detail-view", VerticalScroll)
        detail_view.display = True
        detail_view.scroll_home(animate=False)
        self.update_instruction("Press Esc to return.")
        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
        self.call_after_refresh(detail_view.focus)

    async def show_device_analyze(self) -> None:
        """Display device analysis."""

        try:
            await asyncio.sleep(0)
            if self._finish_abandoned_operation():
                return

            engine = ConfigurationEngine.from_file(self.configuration_path())
            analysis = await asyncio.to_thread(
                engine.analyze,
                self.snapshot_device,
            )

            self.mark_device_success(self.snapshot_device)
            if self._finish_abandoned_operation():
                return
        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            self.mark_device_unavailable(self.snapshot_device)
            if self._finish_abandoned_operation():
                return

            self.show_operation_failure(f"Device Analyze failed: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        lines = []

        lines.append(f"Manufacturer: {analysis.manufacturer}")
        lines.append(f"Model       : {analysis.model}")

        lines.extend(
            [
                "Recommendations",
                "---------------",
            ]
        )

        recommendations = sorted(
            analysis.recommendations,
            key=lambda recommendation: recommendation.property.name.casefold(),
        )

        for recommendation in recommendations:
            action = "include" if recommendation.include else "exclude"
            lines.extend(
                [
                    recommendation.property.name,
                    f"    Action     : {action}",
                    f"    Confidence : {int(recommendation.confidence)}%",
                    f"    Reason     : {recommendation.reason.title}",
                ]
            )

        content = self.query_one("#detail-content", Static)
        content.update("\n".join(lines))
        detail_view = self.query_one("#detail-view", VerticalScroll)
        detail_view.display = True
        detail_view.scroll_home(animate=False)
        self.update_instruction("Press Esc to return.")
        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
        self.call_after_refresh(detail_view.focus)

    async def partial_profile_naming(self, event: events.Key) -> None:
        """Handle naming and overwrite confirmation for a partial profile."""

        if event.key == "escape":
            event.prevent_default()
            self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
            await self._command_dispatcher_backward()
            return

        if event.key != "enter":
            return

        profile_name_input = self.query_one("#profile-name-input", Input)
        profile_name = profile_name_input.value.strip()

        try:
            repository = self.profile_repository()
            repository.validate_profile_name(profile_name)
        except ValueError as exc:
            event.prevent_default()
            self.update_instruction(
                f"Invalid profile name: {exc}",
                error=True,
            )
            return

        if profile_name.lower() == self.profile_list_selected_profile.lower():
            event.prevent_default()
            self.update_instruction(
                "A partial profile cannot overwrite its source profile.",
                error=True,
            )
            return

        if repository.exists(profile_name):
            if self.partial_profile_new_profile == profile_name:  # overwrite existing profile
                self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
                await self._command_dispatcher_forward()
            else:
                self.partial_profile_new_profile = profile_name
                self.update_instruction(
                    f"Profile {profile_name} is already in use.\n"
                    "Press Enter to overwrite the existing profile OR\n"
                    "use a new name and press Enter OR press Esc."
                )
        else:
            self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
            self.partial_profile_new_profile = profile_name
            await self._command_dispatcher_forward()

        event.prevent_default()

    async def capture_profile_naming(self, event: events.Key) -> None:
        """Execute captured profile naming."""

        if event.key == "escape":
            event.prevent_default()
            self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
            await self._command_dispatcher_backward()
            return

        if event.key != "enter":
            return

        profile_name_input = self.query_one("#profile-name-input", Input)
        profile_name = profile_name_input.value.strip()

        try:
            repository = self.profile_repository()
            repository.validate_profile_name(profile_name)
        except ValueError as exc:
            event.prevent_default()
            self.update_instruction(
                f"Invalid profile name: {exc}",
                error=True,
            )

            return

        if repository.exists(profile_name):
            if self.capture_profile_name == profile_name:  # overwrite existing profile
                self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
                await self._command_dispatcher_forward()
            else:
                self.capture_profile_name = profile_name
                self.update_instruction(
                    f"Profile {profile_name} is already in use.\n"
                    "Press Enter to overwrite the existing profile OR\n"
                    "use a new name and press Enter OR press Esc."
                )
        else:
            self.capture_profile_name = profile_name
            self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
            await self._command_dispatcher_forward()

        event.prevent_default()

    async def device_capture_profile(self) -> None:
        """Capture the selected device and save the profile."""

        try:
            engine = ConfigurationEngine.from_file(self.configuration_path())
            profile = await asyncio.to_thread(engine.capture, self.capture_device)
            self.mark_device_success(self.capture_device)
            if self._finish_abandoned_operation():
                return

            repository = self.profile_repository()
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)
            repository.write(self.capture_profile_name, profile)
            self.profiles_available = sorted(repository.list(), key=str.casefold)
            await self._populate_selection_list(
                self.profiles_available,
                SelectionListMode.PROFILE_BROWSER,
            )
        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            self.mark_device_unavailable(self.capture_device)
            if self._finish_abandoned_operation():
                return

            self.show_operation_failure(f"Capture failed: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        self.update_instruction(
            f'Profile "{self.capture_profile_name}" captured successfully.\nPress Esc to return.',
        )

        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)

    def _get_compare_models(
        self,
    ) -> tuple[str, str]:
        """Return the selected device and profile model numbers."""

        device_model = ""

        if self.compare_device:
            for device in self.devices_available:
                if device.friendly_name == self.compare_device:
                    device_model = device.model_id
                    break

        profile_model = ""

        if self.compare_device_profile:
            try:
                repository = self.profile_repository()
                profile = self._read_profile(repository, self.compare_device_profile)
            except (
                OSError,
                ValueError,
            ):
                return device_model, ""

            profile_model = profile.model or ""

        return device_model, profile_model

    async def show_compare_device(self) -> None:
        """Compare the selected device with the selected profile."""

        try:
            engine = ConfigurationEngine.from_file(self.configuration_path())
            repository = self.profile_repository()
            profile = self._read_profile(repository, self.compare_device_profile)
            device_info = await asyncio.to_thread(
                engine.info,
                self.compare_device,
            )

            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)
            await asyncio.sleep(0)
            if self._finish_abandoned_operation():
                return

            difference = await asyncio.to_thread(
                engine.compare,
                self.compare_device,
                profile,
            )

            self.mark_device_success(self.compare_device)
            if self._finish_abandoned_operation():
                return
        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            self.mark_device_unavailable(self.compare_device)
            if self._finish_abandoned_operation():
                return

            self.show_operation_failure(f"Compare failed: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        table = self.query_one("#compare-view", DataTable)
        table.clear(columns=True)
        table.add_column("Property", width=32)
        table.add_column("Current", width=30)
        table.add_column("Profile", width=30)
        table.add_row(
            "Manufacturer",
            device_info.manufacturer or "Unknown",
            profile.vendor or "Unknown",
        )

        table.add_row(
            "Model",
            device_info.model_id or "Unknown",
            profile.model or "Unknown",
        )

        if difference.is_empty:
            table.add_row(
                "Device matches profile.",
                "",
                "",
            )
        else:
            for item in difference.differences:
                table.add_row(
                    item.property_name,
                    str(item.current_value),
                    str(item.desired_value),
                )

        table.display = True
        self.update_instruction("Press Esc to return.")
        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
        self.call_after_refresh(table.focus)

    async def prepare_apply(self) -> None:
        """Read and validate the profile and target device before applying."""

        self.update_instruction("Reading selected profile...")

        try:
            repository = self.profile_repository()
            self.apply_profile_data = self._read_profile(repository, self.apply_profile)
        except (OSError, ValueError) as exc:
            self.show_operation_failure(f"Unable to read profile: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        if self.apply_profile_data is None:
            self.show_operation_failure("Empty profile")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_2)
        self.update_instruction("Reading device information...")

        try:
            engine = ConfigurationEngine.from_file(self.configuration_path())
            info = await asyncio.to_thread(engine.info, self.apply_device)
        except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
            self.show_operation_failure(f"Unable to read device information: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        if self.apply_profile_data.model is None:
            self.show_operation_failure("Cannot apply profile: profile model is unknown.")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        if self.apply_profile_data.model != info.model_id:
            self.update_instruction(
                "Cannot apply profile: model mismatch.\n"
                f"Profile model: {self.apply_profile_data.model}; "
                f"Device model: {info.model_id}\n"
                "Press Esc to return."
            )

            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        self.apply_manufacturer = info.manufacturer

        if self.apply_profile_data.vendor != info.manufacturer:
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_3)
            self.update_instruction(
                "Manufacturer mismatch.\n"
                f"Profile manufacturer: {self.apply_profile_data.vendor or 'Unknown'}; "
                f"Device manufacturer: {info.manufacturer}\n"
                "Press Enter to update the profile and continue, "
                "or Esc to cancel."
            )

            return

        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_4)
        self.update_instruction(
            "Profile and device information verified.\n"
            "Press Enter to apply the profile, or Esc to cancel."
        )

    async def confirm_apply_manufacturer(self) -> None:
        """Update the selected profile's manufacturer after confirmation."""

        if self.apply_profile_data is None:
            return  # self.apply_profile_data verified is not None

        try:
            repository = self.profile_repository()
            self.apply_profile_data = replace(
                self.apply_profile_data,
                vendor=self.apply_manufacturer,
            )

            repository.write(
                self.apply_profile,
                self.apply_profile_data,
            )

        except (OSError, ValueError) as exc:
            self.show_operation_failure(f"Unable to update profile manufacturer: {exc}")
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_4)
        self.update_instruction(
            "Manufacturer corrected and profile saved.\n"
            "Press Enter to apply the profile, or Esc to cancel."
        )

    async def show_apply(self) -> None:
        """Apply the selected profile to the selected device."""

        if self.apply_profile_data is None:
            return  # prepare_apply() self.apply_profile_data verified is not None

        profile = self.apply_profile_data

        device_model = ""
        for device in self.devices_available:
            if device.friendly_name == self.apply_device:
                device_model = device.model_id
                break

        if device_model and profile.model and device_model != profile.model:
            self.update_instruction(
                "Cannot apply profile.\n"
                f"Device model: {device_model}   Profile model: {profile.model}\n"
                "Press Esc to return."
            )

            await self._command_dispatcher_forward()
            return

        self.update_instruction(
            "Please wait... Note that Esc is ignored until the command completes.",
        )

        await asyncio.sleep(0)

        try:
            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_READ_WRITE_FINAL)
            engine = ConfigurationEngine.from_file(self.configuration_path())

            def update_apply_progress(message: str) -> None:
                self.call_from_thread(self.update_instruction, message)

            def run_apply() -> ProfileApplyResult:
                return engine.apply(
                    self.apply_device,
                    profile,
                    on_progress=update_apply_progress,
                )

            apply_result = await asyncio.to_thread(run_apply)
            difference = apply_result.difference

            if apply_result.verified:
                self.mark_device_success(self.apply_device)

        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            self.show_operation_failure(f"Unable to write profile: {exc}")
            if not isinstance(exc, ValueError):
                self.mark_device_unavailable(self.apply_device)

            self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
            return

        table = self.query_one("#compare-view", DataTable)
        table.clear(columns=True)
        table.add_column("Property", width=32)
        table.add_column(
            "Original" if apply_result.verified else "Observed",
            width=30,
        )
        table.add_column("Requested", width=30)

        if difference.is_empty:
            table.add_row("Device already matches profile.", "", "")
            message = "No changes were required."
        else:
            for item in difference.differences:
                table.add_row(
                    item.property_name,
                    str(item.current_value),
                    str(item.desired_value),
                )

            if apply_result.verified:
                message = f"Applied and verified all {len(difference)} settings."
            else:
                message = (
                    f"{len(difference)} settings could not be verified. "
                    "Values shown are those observed at timeout."
                )

        table.display = True
        self.update_instruction(f"{message}\nPress Esc to return.")

        self._command_dispatcher_progress(CommandProgress.WAITING_FOR_USER_FINAL_ESC)
        self.call_after_refresh(table.focus)

    def _load_devices_from_configuration(self) -> list[DeviceSummary]:
        """Load devices from the current configuration."""

        return self._get_device_engine().devices()

    def load_devices(self) -> None:
        """Load and display the available devices."""

        load_error: Exception | None = None
        devices: list[DeviceSummary] = []

        try:
            devices = self._load_devices_from_configuration()

        except (
            OSError,
            ValueError,
            RuntimeError,
            TimeoutError,
        ) as exc:
            load_error = exc
            logger.exception("Device discovery failed during startup.")

        device_list = self.query_one("#device-inventory-list", ListView)
        device_list.clear()

        for index, device in enumerate(devices, start=1):
            device_list.append(self.make_device_list_item(index, device))

        command_list = self.query_one("#command-list", ListView)
        command_list.display = True
        command_list.clear()

        for command in Command:
            if command != Command.NOT_DEFINED:
                command_name = command.name.replace("_", " ").title()
                command_id = command.name.lower()
                command_list.append(ListItem(Label(command_name), id=f"command-{command_id}"))

        command_list.index = Command.PROFILE_LIST

        if load_error is not None:
            self.update_instruction(
                f"Unable to load devices: {load_error}\n"
                "Choose a command. Press R to retry device discovery.\n"
                "Esc: exit Configuration Engine",
                error=True,
            )
            self.call_after_refresh(
                self.push_screen,
                StartupErrorScreen(str(load_error)),
            )
        elif devices:
            self.update_instruction(
                "Choose a command.\nR: refresh device list\nEsc: exit Configuration Engine"
            )
            device_list.index = 0
            self.call_after_refresh(device_list.focus)
        else:
            self.update_instruction(
                "No devices found through Zigbee2MQTT.\n"
                "Choose a command. Device commands require an available device.\n"
                "R: refresh device list\nEsc: exit Configuration Engine"
            )

    async def refresh_devices(self) -> bool:
        """Refresh and display the available devices."""

        device_list = self.query_one("#device-inventory-list", ListView)
        devices_had_focus = device_list.has_focus

        selected_name: str = ""
        if device_list.index is not None:
            index = device_list.index
            if 0 <= index < len(self.devices_available):
                selected_name = (
                    self.devices_available[index].friendly_name
                    or self.devices_available[index].ieee_address
                )

        try:
            self._load_devices_from_configuration()

        except (
            OSError,
            ValueError,
            RuntimeError,
            TimeoutError,
        ) as exc:
            self.update_instruction(
                f"Device refresh failed: {exc}\nPress R to retry.",
                error=True,
            )

            return False

        await device_list.clear()

        for number, device in enumerate(self.devices_available, start=1):
            await device_list.append(self.make_device_list_item(number, device))

        if not self.devices_available:
            device_list.index = None
            self.update_instruction("No devices found through Zigbee2MQTT.\nPress R to refresh.")

            if devices_had_focus:
                self.call_after_refresh(device_list.focus)

            return True

        new_index = 0
        if selected_name:
            for index, device in enumerate(self.devices_available):
                if (device.friendly_name or device.ieee_address) == selected_name:
                    new_index = index
                    break

        device_list.index = new_index
        self.update_instruction(
            f"{len(self.devices_available)} devices found.",
        )

        if devices_had_focus:
            self.call_after_refresh(device_list.focus)

        return True

    async def _handle_device_selection(
        self,
        device: DeviceSummary,
    ) -> None:
        """Handle selection of a device for the active command."""

        match self.active_command:
            case Command.DEVICE_INFO | Command.DEVICE_SNAPSHOT | Command.DEVICE_ANALYZE:
                self.snapshot_device = device.friendly_name
                await self._command_dispatcher_forward()

            case Command.DEVICE_CAPTURE:
                self.capture_device = device.friendly_name
                await self._command_dispatcher_forward()

            case Command.DEVICE_COMPARE:
                self.compare_device = device.friendly_name
                await self._command_dispatcher_forward()

            case Command.DEVICE_APPLY:
                self.apply_device = device.friendly_name
                await self._command_dispatcher_forward()

    async def _handle_profile_selection(
        self,
        profile_name: str,
    ) -> None:
        """Handle selection of a profile for the active command."""
        match self.active_command:
            case Command.PROFILES_COMPARE:
                match self.command_progress:
                    case CommandProgress.WAITING_FOR_USER_1:
                        self.profile_compare_first = profile_name
                        await self._command_dispatcher_forward()
                    case CommandProgress.WAITING_FOR_USER_2:
                        self.profile_compare_second = profile_name
                        await self._command_dispatcher_forward()

            case Command.DEVICE_COMPARE:
                self.compare_device_profile = profile_name
                await self._command_dispatcher_forward()

            case Command.DEVICE_APPLY:
                self.apply_profile = profile_name
                await self._command_dispatcher_forward()

    async def on_list_view_selected(
        self,
        event: ListView.Selected,
    ) -> None:
        """Handle list selections."""
        match event.list_view.id:
            case "command-list":
                command = Command(event.index)
                if command == Command.PROGRAM_SETUP:
                    self.show_program_setup()
                else:
                    await self._command_dispatcher_initialize(command)

            case "selection-list":
                match self.selection_list_mode:
                    case SelectionListMode.DEVICE:
                        device = self.devices_available[event.index]
                        await self._handle_device_selection(device)

                    case SelectionListMode.PROFILE_SELECTOR:
                        profile_name = self.profiles_available[event.index]
                        await self._handle_profile_selection(profile_name)

                    case SelectionListMode.PROFILE_BROWSER:
                        self.profile_list_selected_profile = self.profiles_available[event.index]
                        await self._command_dispatcher_forward()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        """Update the partial profile count when a checkbox changes."""

        if event.checkbox.has_class("partial-profile-property"):
            self.update_partial_profile_count()

    async def on_key(
        self,
        event: events.Key,
    ) -> None:
        """Handle keyboard input for command selection and command actions."""

        # Give an active text field first chance to receive ordinary keystrokes.
        match self.profile_name_input_mode:
            case ProfileNameInputMode.RENAME:
                await self.profile_renaming_2(event)
                return

            case ProfileNameInputMode.PARTIAL_PROFILE:
                await self.partial_profile_naming(event)
                return

            case ProfileNameInputMode.CAPTURE:
                await self.capture_profile_naming(event)
                return

        if self.profile_deleting_active:
            if await self.profile_deleting_2(event):
                await self._command_dispatcher_forward()

            return

        if event.key in {"r", "R"}:
            event.prevent_default()
            if self.command_progress == CommandProgress.INACTIVE:
                await self.refresh_devices()

            return

        if event.key in {"n", "N", "d", "D"}:
            if (
                self.active_command == Command.PROFILE_LIST
                and self.command_progress == CommandProgress.WAITING_FOR_USER_2
            ):
                event.prevent_default()
                if event.key in {"n", "N"}:
                    self.profile_renaming_1()
                else:
                    await self.profile_deleting_1(event)

            return

        if event.key in {"s", "S"}:
            if (
                self.active_command == Command.PROFILE_CREATE_PARTIAL
                and self.command_progress == CommandProgress.WAITING_FOR_USER_2
            ):
                event.prevent_default()
                self.partial_profile_select_all()

            return

        if event.key != "enter":
            return

        match self.active_command:
            case Command.PROFILES_COMPARE:  # show complete profile
                if self.command_progress == CommandProgress.WAITING_FOR_USER_3:
                    event.prevent_default()
                    await self._command_dispatcher_forward()

            case Command.PROFILE_CREATE_PARTIAL:  # show profile naming Input box
                if self.command_progress == CommandProgress.WAITING_FOR_USER_2:
                    event.prevent_default()
                    if self.partial_profile_has_checks():
                        await self._command_dispatcher_forward()
                    else:
                        self.update_instruction("Select at least one property.")

            case Command.DEVICE_COMPARE:  # compare mismatched models
                if (
                    self.command_progress == CommandProgress.WAITING_FOR_USER_3
                    and self.compare_model_mismatch_pending
                ):
                    event.prevent_default()
                    await self._command_dispatcher_forward()

            case Command.DEVICE_APPLY:
                if self.command_progress in (
                    CommandProgress.WAITING_FOR_USER_3,  # calls confirm_apply_manufacturer()
                    CommandProgress.WAITING_FOR_USER_4,  # starts show_apply()
                ):
                    event.prevent_default()
                    await self._command_dispatcher_forward()

    async def on_mount(self) -> None:
        """Initialize the application after startup setup."""

        self.query_one("#command-title").display = False

        self.application_lock = FileLock(
            application_lock_file(),
            blocking=False,
        )

        try:
            self.application_lock.acquire()
        except LockUnavailableError:
            self.notify(
                "Another instance of the application is already running.",
                severity="warning",
            )
            self.exit(return_code=1)
            return

        try:
            configure_logging(default_configuration_directory())
        except OSError as exc:
            self.notify(
                f"File logging is unavailable: {exc}",
                severity="warning",
            )

        try:
            self.configuration_directory = active_configuration_directory()
        except (OSError, TypeError, ValueError) as exc:
            self.hide_navigation_chrome()
            self.update_instruction(
                f"Unable to determine the active configuration directory: {exc}",
                error=True,
            )

            return

        try:
            configure_logging(self.configuration_directory)
        except OSError as exc:
            self.notify(
                f"File logging is unavailable: {exc}",
                severity="warning",
            )

        try:
            ConfigurationLoader.ensure_read_only(configuration_file(self.configuration_directory))
            CredentialsLoader.ensure_read_only(credentials_file(self.configuration_directory))
        except OSError as exc:
            self.hide_navigation_chrome()
            self.update_instruction(
                f"Unable to protect the configuration files: {exc}",
                error=True,
            )

            return

        configuration_path = configuration_file(self.configuration_directory)

        if not configuration_path.is_file():
            self.hide_navigation_chrome()
            self.push_screen(FirstRunScreen(), self._first_run_complete)
            return

        self.load_devices()

    def _first_run_complete(
        self,
        configuration_directory: Path | None,
    ) -> None:
        """Handle completion of first-run setup."""

        if configuration_directory is None:
            self.show_navigation_chrome()
            self.exit()
            return

        self.configuration_directory = configuration_directory

        try:
            configure_logging(self.configuration_directory)
        except OSError as exc:
            self.notify(
                f"File logging is unavailable: {exc}",
                severity="warning",
            )

        self.show_navigation_chrome()
        self.load_devices()

    def action_help(self) -> None:
        """Display help when the application is in a safe state."""

        if self.command_progress == CommandProgress.WAITING_FOR_READ_1:
            return

        if self.command_progress not in (
            CommandProgress.INACTIVE,
            CommandProgress.WAITING_FOR_USER_1,
        ):
            return

        self.show_help()

    def show_help(self) -> None:
        """Display the packaged help text."""

        workspace_ids = [
            "command-list",
            "selection-view",
            "detail-view",
            "compare-view",
        ]

        self.help_previous_workspace = []

        for widget_id in workspace_ids:
            widget = self.query_one(f"#{widget_id}")
            if widget.display:
                self.help_previous_workspace.append(widget_id)

            widget.display = False

        focused_widget = self.focused

        if focused_widget is not None:
            self.help_previous_focus = focused_widget.id
        else:
            self.help_previous_focus = None

        command_title = self.query_one("#command-title", Static)
        instruction = self.query_one("#instruction", Static)
        self.help_previous_title = str(command_title.render())
        self.help_previous_instruction = str(instruction.render())

        try:
            help_text = (
                files("configuration_engine").joinpath("help.txt").read_text(encoding="utf-8")
            )
        except OSError as exc:
            help_text = f"Unable to load help: {exc}"

        command_title.display = True
        self.update_command_title("Help")
        instruction.update("Press Esc to return.")
        help_view = self.query_one("#help-view", VerticalScroll)
        self.query_one("#help-content", Static).update(help_text)
        help_view.display = True
        help_view.scroll_home(animate=False)
        self.call_after_refresh(help_view.focus)

    def show_help_from_action_back(self) -> None:
        for widget_id in self.help_previous_workspace:
            self.query_one(f"#{widget_id}").display = True

        command_title = self.query_one("#command-title", Static)
        instruction = self.query_one("#instruction", Static)

        if self.help_previous_title is not None:
            command_title.update(self.help_previous_title)

        if self.help_previous_instruction is not None:
            instruction.update(self.help_previous_instruction)

        previous_focus = self.help_previous_focus

        self.help_previous_workspace = []
        self.help_previous_focus = None
        self.help_previous_title = None
        self.help_previous_instruction = None

        if previous_focus is not None:
            previous_widget = self.query_one(f"#{previous_focus}")
            self.call_after_refresh(previous_widget.focus)

    def _program_setup_complete(
        self,
        configuration_directory: Path | None,
    ) -> None:
        """Finish the Program Setup workflow."""

        self.show_navigation_chrome()
        command_list = self.query_one("#command-list", ListView)
        command_list.display = True
        self.query_one("#command-title").display = False
        self.query_one("#command-program_setup", ListItem).remove_class("active-command")
        self.active_command = Command.NOT_DEFINED
        self._command_progress = CommandProgress.INACTIVE

        if configuration_directory is None:
            command_list.index = Command.PROGRAM_SETUP
            self.update_instruction("Choose a command.")
            self.call_after_refresh(command_list.focus)
            return

        self.configuration_directory = configuration_directory
        command_list.index = Command.PROGRAM_SETUP
        self.update_instruction("Choose a command.")
        self.call_after_refresh(command_list.focus)

    def show_program_setup(self) -> None:
        """Display the Program Setup screen."""

        self.active_command = Command.PROGRAM_SETUP
        self.query_one("#command-program_setup", ListItem).add_class("active-command")
        self.query_one("#command-list").display = False
        self.query_one("#command-title").display = True
        self.update_command_title(self.active_command.name)
        self.hide_navigation_chrome()
        self.push_screen(SettingsScreen(self.configuration_directory), self._program_setup_complete)

    async def action_back(self) -> None:
        """Return to the previous interface level or request application exit."""

        if self.exit_confirmation_open:
            return

        help_view = self.query_one("#help-view", VerticalScroll)
        if help_view.display:
            help_view.display = False
            self.show_help_from_action_back()
            return

        if self.command_progress != CommandProgress.INACTIVE:
            await self._command_dispatcher_backward()
            return

        # ------------------------------------------------------------
        # Nothing active -> require an explicit exit confirmation
        # ------------------------------------------------------------

        self.exit_confirmation_open = True
        self.push_screen(
            ExitConfirmationScreen(),
            self._exit_confirmation_complete,
        )

    def _exit_confirmation_complete(self, confirmed: bool | None) -> None:
        """Exit only after the user explicitly chooses the Exit button."""

        self.exit_confirmation_open = False
        if confirmed:
            self.exit()

    def exit(
        self,
        result: None = None,
        return_code: int = 0,
        message: ConsoleRenderable | RichCast | str | None = None,
    ) -> None:
        """Release the application lock and exit."""

        if self.application_lock is not None:
            self.application_lock.release()
            self.application_lock = None

        super().exit(
            result=result,
            return_code=return_code,
            message=message,
        )

    def on_unmount(self, event: Unmount) -> None:
        """Release the application lock when the app is unmounted."""

        del event

        if self.application_lock is not None:
            self.application_lock.release()
            self.application_lock = None


def main() -> None:
    """Run the Configuration Engine terminal application."""

    app = ConfigurationApp()
    app.run()
    raise SystemExit(app.return_code or 0)


if __name__ == "__main__":
    main()
