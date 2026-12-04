from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from enum import IntEnum
from importlib.resources import files
from pathlib import Path
from typing import Any, ClassVar

from rich.console import ConsoleRenderable, RichCast
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Unmount
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
)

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
from configuration_engine.device_summary import DeviceSummary
from configuration_engine.first_run import FirstRunScreen
from configuration_engine.locks import (
    FileLock,
    LockUnavailableError,
)
from configuration_engine.profile_difference import ProfileApplyResult
from configuration_engine.profile_repository import ProfileRepository
from configuration_engine.settings import SettingsScreen
from configuration_engine.startup import StartupScreen


class Command(IntEnum):
    PROFILE_LIST = 0
    PROFILES_COMPARE = 1
    DEVICE_INFO = 2
    DEVICE_SNAPSHOT = 3
    DEVICE_ANALYZE = 4
    DEVICE_CAPTURE = 5
    DEVICE_COMPARE = 6
    DEVICE_APPLY = 7
    PROGRAM_SETUP = 8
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
    WAITING_FOR_READ_1 = 4
    WAITING_FOR_READ_WRITE_FINAL = 5
    WAITING_FOR_USER_FINAL = 6
    COMPLETE = 7


class CommandDispatcherDirection(IntEnum):
    FORWARD = 0
    BACK = 1
    SET = 2


class ProfileNameInputMode(IntEnum):
    INACTIVE = 0
    CAPTURE = 1
    RENAME = 2


class SelectionListMode(IntEnum):
    INACTIVE = 0
    DEVICE = 1
    PROFILE_SELECTOR = 2
    PROFILE_BROWSER = 3


class ExitConfirmationScreen(ModalScreen[bool]):
    """Ask the user to confirm exiting Configuration Engine."""

    ESCAPE_TO_MINIMIZE = False

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "stay", "Stay", show=False, priority=True),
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


class ConfigurationApp(App[None]):
    """Interactive Configuration Engine terminal application."""

    TITLE = "Configuration Engine"
    CSS_PATH = "tui.tcss"

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "back", "Back"),
        Binding("question_mark", "help", "Help"),
        Binding("r", "refresh_devices", "Refresh"),
        Binding("R", "refresh_devices", "Refresh"),
    ]

    def __init__(self) -> None:
        super().__init__()

        self.active_command: Command = Command.NOT_DEFINED
        self._command_progress: CommandProgress = CommandProgress.INACTIVE
        self.configuration_directory = default_configuration_directory()
        self.help_returns_to_startup = False
        self.help_previous_workspace: list[str] = []
        self.help_previous_focus: str | None = None
        self.help_previous_title: str | None = None
        self.help_previous_instruction: str | None = None
        self.operation_failed = False
        self.operation_abandoned = False
        self.operation_task: asyncio.Task[None] | None = None
        self.exit_confirmation_open = False
        self.device_status: dict[str, str] = {}
        self.application_lock: FileLock | None = None
        self.devices_available: list[DeviceSummary] = []
        self.profiles_available: list[str] = []
        self.profile_list_selected_profile: str | None = None
        self.profile_compare_first: str = ""
        self.profile_compare_second: str = ""
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.profile_deleting_active = False
        self.selection_list_mode = SelectionListMode.INACTIVE
        self.snapshot_device: str | None = None
        self.capture_device: str | None = None
        self.capture_profile_name = ""
        self.compare_model_mismatch_pending = False
        self.compare_device: str | None = None
        self.compare_device_profile: str | None = None
        self.apply_device: str | None = None
        self.apply_profile: str | None = None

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

    def make_device_list_item(
        self,
        number: int,
        device: DeviceSummary,
    ) -> ListItem:
        """Create a device list item with its current session status."""

        return ListItem(
            Label(f"{number:>2}  {device.friendly_name}"),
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

    def update_command_title(
        self,
        command_name: str | None = None,
        device: str | None = None,  # if PROFILES_COMPARE, first profile name
        profile: str | None = None,  # if PROFILES_COMPARE, second profile name
    ) -> None:
        """Update the command and context displayed at the top of the pane."""

        title = self.query_one("#command-title", Static)
        if command_name is None:
            title.update("")
            return

        lines = [f"Command: [cyan]{command_name.replace('_', ' ').title()}[/cyan]"]
        if device is not None:
            if profile is None:
                if command_name == Command.PROFILES_COMPARE.name:
                    lines.append(f"Profile: [cyan]{device}[/cyan]")
                else:
                    lines.append(f"Device: [cyan]{device}[/cyan]")
            else:
                match command_name:
                    case Command.PROFILES_COMPARE.name:
                        lines.append(f"Profiles: [cyan]{device}[/cyan] vs [cyan]{profile}[/cyan]")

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
            "Press Esc to return."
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

        for item in items:
            await selection_list.append(ListItem(Label(item)))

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

    async def _command_dispatcher_initialize(
        self,
        command: Command,
    ) -> None:
        """Initialize a new command after checking its requirements."""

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

        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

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

    async def _command_dispatcher(
        self,
        direction: CommandDispatcherDirection,
        progress: CommandProgress = CommandProgress.INACTIVE,
    ) -> None:
        """Manage command handling."""

        if direction == CommandDispatcherDirection.SET:
            if progress != CommandProgress.INACTIVE:
                self._command_progress = progress

            return

        command_list = self.query_one("#command-list", ListView)

        match direction:
            case CommandDispatcherDirection.FORWARD:
                if (  # ignore Enter when command is waiting for Esc
                    self.operation_failed
                    or self.command_progress == CommandProgress.WAITING_FOR_USER_FINAL
                    or self.command_progress == CommandProgress.COMPLETE
                ):
                    return

                command_title = self.query_one("#command-title", Static)

                match self.active_command:
                    case Command.PROFILE_LIST:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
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
                                    self.profile_list_selected_profile = None
                                    if await self._populate_profile_list():
                                        self.update_instruction("Select a profile.")
                                    else:
                                        self._command_progress = (
                                            CommandProgress.WAITING_FOR_USER_FINAL
                                        )

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  case "selection-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_2
                                self.show_profile()

                            case CommandProgress.WAITING_FOR_USER_2:
                                # on_key()  profile_delete_1()
                                self._command_progress = CommandProgress.WAITING_FOR_USER_3

                            case CommandProgress.WAITING_FOR_USER_3:  # deleted a profile
                                # on_key()  if await self.profile_delete_2(event)
                                self.profiles_available = []
                                self._command_progress = CommandProgress.INACTIVE
                                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

                    case Command.PROFILES_COMPARE:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                self.query_one("#compare-view").display = False
                                self.profile_compare_first = ""
                                self.profile_compare_second = ""
                                if not await self._show_profile_selector():
                                    self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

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

                                if await self.show_profile_differences():
                                    self._command_progress = CommandProgress.WAITING_FOR_USER_3
                                else:
                                    self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                            case CommandProgress.WAITING_FOR_USER_3:
                                # on_key()  case Command.PROFILES_COMPARE:
                                await self.show_profiles_compare()
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                    case Command.DEVICE_INFO:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                self.query_one("#detail-view").display = False
                                self.update_instruction("Select the device.")
                                if self.snapshot_device is None:
                                    await self._show_device_selector()
                                else:
                                    self.selection_list_mode = SelectionListMode.DEVICE
                                    selector = self.query_one("#selection-list", ListView)
                                    selector.display = True
                                    self.call_after_refresh(selector.focus)

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  _handle_device_selection()
                                if self.snapshot_device is None:
                                    return

                                self.query_one("#selection-view").display = False
                                self.update_command_title(
                                    self.active_command.name,
                                    self.snapshot_device,
                                )

                                self.update_instruction("Please wait...")
                                self._start_operation(
                                    self.show_device_info(),
                                    CommandProgress.WAITING_FOR_READ_1,
                                )

                            case (
                                CommandProgress.WAITING_FOR_READ_1
                                | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                            ):
                                # show_device_info()
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                    case Command.DEVICE_SNAPSHOT:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                self.query_one("#detail-view").display = False
                                self.update_instruction("Select the device.")
                                if self.snapshot_device is None:
                                    await self._show_device_selector()
                                else:
                                    self.selection_list_mode = SelectionListMode.DEVICE
                                    selector = self.query_one("#selection-list", ListView)
                                    selector.display = True
                                    self.call_after_refresh(selector.focus)

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  _handle_device_selection()
                                if self.snapshot_device is None:
                                    return

                                self.query_one("#selection-view").display = False
                                self.update_command_title(
                                    self.active_command.name,
                                    self.snapshot_device,
                                )

                                self.update_instruction("Please wait...")
                                self._start_operation(
                                    self.show_device_snapshot(),
                                    CommandProgress.WAITING_FOR_READ_WRITE_FINAL,
                                )

                            case (
                                CommandProgress.WAITING_FOR_READ_1
                                | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                            ):
                                # show_device_snapshot()
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                    case Command.DEVICE_ANALYZE:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                self.query_one("#detail-view").display = False
                                self.update_instruction("Select the device.")
                                if self.snapshot_device is None:
                                    await self._show_device_selector()
                                else:
                                    self.selection_list_mode = SelectionListMode.DEVICE
                                    selector = self.query_one("#selection-list", ListView)
                                    selector.display = True
                                    self.call_after_refresh(selector.focus)

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  _handle_device_selection()
                                if self.snapshot_device is None:
                                    return

                                self.query_one("#selection-view").display = False
                                self.update_command_title(
                                    self.active_command.name,
                                    self.snapshot_device,
                                )

                                self.update_instruction("Please wait...")
                                self._start_operation(
                                    self.show_device_analyze(),
                                    CommandProgress.WAITING_FOR_READ_WRITE_FINAL,
                                )

                            case (
                                CommandProgress.WAITING_FOR_READ_1
                                | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                            ):
                                # show_device_analyze()
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                    case Command.DEVICE_CAPTURE:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                profile_name_input = self.query_one("#profile-name-input", Input)
                                profile_name_input.display = False
                                profile_name_input.value = ""
                                self.capture_profile_name = ""
                                self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
                                self.update_instruction("Select the device.")
                                if self.capture_device is None:
                                    await self._show_device_selector()
                                else:
                                    self.selection_list_mode = SelectionListMode.DEVICE
                                    selector = self.query_one("#selection-list", ListView)
                                    selector.display = True
                                    self.call_after_refresh(selector.focus)

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  case "selection-list"
                                if self.capture_device is None:
                                    return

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
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                    case Command.DEVICE_COMPARE:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                self.query_one("#compare-view").display = False
                                self.compare_model_mismatch_pending = False
                                self.compare_device_profile = None
                                self.update_instruction("Select the device.")
                                await self._show_device_selector()

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  _handle_device_selection()
                                if self.compare_device is None:
                                    return

                                self._command_progress = CommandProgress.WAITING_FOR_USER_2
                                self.query_one("#selection-view").display = True
                                self.update_instruction("Select the profile.")
                                self.update_command_title(
                                    self.active_command.name,
                                    self.compare_device,
                                )

                                if not await self._show_profile_selector():
                                    self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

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
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                    case Command.DEVICE_APPLY:
                        match self.command_progress:
                            case CommandProgress.INACTIVE:
                                # on_list_view_selected()  case "command-list"
                                self._command_progress = CommandProgress.WAITING_FOR_USER_1
                                command_list.display = False
                                command_title.display = True
                                self.update_command_title(self.active_command.name)
                                self.query_one("#selection-view").display = True
                                self.query_one("#compare-view").display = False
                                self.apply_device = None
                                self.apply_profile = None
                                self.update_instruction("Select the device.")
                                await self._show_device_selector()

                            case CommandProgress.WAITING_FOR_USER_1:
                                # on_list_view_selected()  _handle_device_selection()
                                if self.apply_device is None:
                                    return

                                self._command_progress = CommandProgress.WAITING_FOR_USER_2
                                self.update_instruction("Select the profile.")
                                self.update_command_title(
                                    self.active_command.name,
                                    self.apply_device,
                                )

                                if not await self._show_profile_selector():
                                    self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

                            case CommandProgress.WAITING_FOR_USER_2:
                                # on_list_view_selected()  _handle_profile_selection()
                                self._command_progress = CommandProgress.WAITING_FOR_USER_3
                                self.query_one("#selection-view").display = False
                                self.update_instruction("Press Enter to apply.")
                                self.update_command_title(
                                    self.active_command.name,
                                    self.apply_device,
                                    self.apply_profile,
                                )

                            case CommandProgress.WAITING_FOR_USER_3:
                                # on_key()  case Command.DEVICE_APPLY:
                                self._start_operation(
                                    self.show_apply(),
                                    CommandProgress.WAITING_FOR_READ_1,
                                )

                            case (
                                CommandProgress.WAITING_FOR_READ_1
                                | CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                            ):
                                self._command_progress = CommandProgress.WAITING_FOR_USER_FINAL

            case CommandDispatcherDirection.BACK:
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
                        if (
                            self.command_progress == CommandProgress.WAITING_FOR_READ_1
                            or self.command_progress == CommandProgress.WAITING_FOR_READ_WRITE_FINAL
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
                        if (
                            self.command_progress == CommandProgress.WAITING_FOR_READ_1
                            or self.command_progress == CommandProgress.WAITING_FOR_READ_WRITE_FINAL
                        ):
                            return

                match self.active_command:
                    case Command.PROFILE_LIST:
                        match self.command_progress:
                            case (
                                CommandProgress.WAITING_FOR_USER_2
                                | CommandProgress.WAITING_FOR_USER_FINAL
                            ):
                                if self.profiles_available:
                                    self._command_progress = CommandProgress.INACTIVE
                                    await self._command_dispatcher(
                                        CommandDispatcherDirection.FORWARD
                                    )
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
                                | CommandProgress.WAITING_FOR_USER_FINAL
                            ):
                                if self.profiles_available and len(self.profiles_available) >= 2:
                                    self._command_progress = CommandProgress.INACTIVE
                                    await self._command_dispatcher(
                                        CommandDispatcherDirection.FORWARD
                                    )
                                else:
                                    self._return_to_command_list()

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
                                | CommandProgress.WAITING_FOR_USER_FINAL
                            ):
                                self._command_progress = CommandProgress.INACTIVE
                                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

                    case Command.DEVICE_COMPARE | Command.DEVICE_APPLY:
                        match self.command_progress:
                            case (
                                CommandProgress.WAITING_FOR_USER_2
                                | CommandProgress.WAITING_FOR_USER_3
                                | CommandProgress.WAITING_FOR_USER_FINAL
                            ):
                                if self.profiles_available:
                                    self._command_progress = CommandProgress.INACTIVE
                                    await self._command_dispatcher(
                                        CommandDispatcherDirection.FORWARD
                                    )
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
        self.devices_available = []
        self.profiles_available = []
        self.profile_list_selected_profile = None
        self.profile_compare_first = ""
        self.profile_compare_second = ""
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.profile_deleting_active = False
        self.snapshot_device = None
        self.capture_device = None
        self.capture_profile_name = ""
        self.compare_model_mismatch_pending = False
        self.compare_device = None
        self.compare_device_profile = None
        self.apply_device = None
        self.apply_profile = None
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

    def show_profile(self) -> bool:
        """Display the selected profile."""

        if self.profile_list_selected_profile is None:
            return False

        repository = self.profile_repository()

        try:
            profile = repository.read(self.profile_list_selected_profile)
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
                f"{property_name}: {profile.values[property_name]}",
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

        if self.profile_list_selected_profile is None:
            return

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

        if self.profile_list_selected_profile is None:
            return

        repository = self.profile_repository()
        new_name = profile_name_input.value.strip()

        try:
            repository.validate_profile_name(new_name)
        except ValueError as exc:
            event.prevent_default()
            self.update_instruction(
                f"Profile rename failed: {exc}\nUse a new name and press Enter OR press Esc."
            )

            return

        try:
            repository.rename_profile(
                self.profile_list_selected_profile,
                new_name,
            )
        except (
            FileExistsError,
            FileNotFoundError,
            OSError,
        ) as exc:
            event.prevent_default()
            self.update_instruction(
                f"Rename failed: {exc}\nUse a new name and press Enter OR press Esc."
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

        self.show_profile()

    async def profile_deleting_1(self, event: events.Key) -> None:
        """Initialize profile deletion."""

        if self.profile_list_selected_profile is None:
            return

        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
        self.profile_deleting_active = True
        self.profile_name_input_mode = ProfileNameInputMode.INACTIVE
        self.update_instruction(
            f"Delete profile {self.profile_list_selected_profile}?\nEnter: Confirm   Esc: Cancel"
        )

    async def profile_deleting_2(self, event: events.Key) -> bool:
        """Execute profile deletion."""

        if self.profile_list_selected_profile is None:
            return False

        if event.key == "escape":
            event.prevent_default()
            self.profile_deleting_active = False
            await self._command_dispatcher(CommandDispatcherDirection.BACK)
            self.update_instruction("N: Rename   D: Delete   Esc: Back")
            detail_view = self.query_one("#detail-view", VerticalScroll)
            self.call_after_refresh(detail_view.focus)
            return False

        if event.key != "enter":
            return False

        profile_name = self.profile_list_selected_profile
        repository = self.profile_repository()

        try:
            repository.delete_profile(profile_name)
        except (
            FileNotFoundError,
            OSError,
        ) as exc:
            event.prevent_default()
            self.show_profile()
            self.update_instruction(f"Delete failed: {exc}.\nPress Esc.")
            return False

        self.profile_deleting_active = False
        self.profile_list_selected_profile = None
        return True

    async def show_profile_differences(self) -> bool:
        """Display only the differences between two profiles."""

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_1
            )

            repository = self.profile_repository()
            first_profile = repository.read(self.profile_compare_first)
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

            second_profile = repository.read(self.profile_compare_second)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.show_operation_failure(f"Unable to read profiles: {exc}")
            return False

        difference = first_profile.compare(second_profile)
        table = self.query_one("#compare-view", DataTable)
        table.clear(columns=True)
        table.add_column("Property", width=32)
        table.add_column(self.profile_compare_first, width=30)
        table.add_column(self.profile_compare_second, width=30)
        if difference.is_empty:
            table.add_row("Profiles match.", "", "")
        else:
            for item in difference.differences:
                table.add_row(
                    item.property_name,
                    str(item.current_value),
                    str(item.desired_value),
                )

        self.update_instruction("Press Esc to close OR Enter for complete.")
        table.display = True
        self.call_after_refresh(table.focus)
        return True

    async def show_profiles_compare(self) -> bool:
        """Display the complete comparison of two profiles."""

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_1
            )

            repository = self.profile_repository()
            first_profile = repository.read(self.profile_compare_first)
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

            second_profile = repository.read(self.profile_compare_second)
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

    async def show_device_info(self) -> None:
        """Display device information."""

        if self.snapshot_device is None:
            return

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_1
            )

            await asyncio.sleep(0)
            if self._finish_abandoned_operation():
                return

            engine = ConfigurationEngine.from_file(self.configuration_path())
            info = await asyncio.to_thread(engine.info, self.snapshot_device)
            if self._finish_abandoned_operation():
                return

            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

            definition = await asyncio.to_thread(engine.definition, self.snapshot_device)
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

            self.show_operation_failure(f"DeviceInfo failed: {exc}")
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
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
            f"Network Address : {info.network_address}",
            f"Power Source    : {info.power_source}",
            f"Type            : {info.type}",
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
        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
        self.call_after_refresh(detail_view.focus)

    async def show_device_snapshot(self) -> None:
        """Capture and display the current snapshot."""

        if self.snapshot_device is None:
            return

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

            await asyncio.sleep(0)
            if self._finish_abandoned_operation():
                return

            engine = ConfigurationEngine.from_file(self.configuration_path())
            snapshot = await asyncio.to_thread(
                engine.snapshot,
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
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            return

        lines = [
            f"Backend : {snapshot.backend}",
            f"Device  : {snapshot.device_id}",
        ]

        if snapshot.model is not None:
            lines.append(f"Model   : {snapshot.model}")

        lines.extend(
            [
                "Properties",
                "----------",
            ]
        )

        for property_name in sorted(snapshot.values):
            lines.append(f"{property_name:<28} {snapshot.values[property_name]}")

        content = self.query_one("#detail-content", Static)
        content.update("\n".join(lines))
        detail_view = self.query_one("#detail-view", VerticalScroll)
        detail_view.display = True
        detail_view.scroll_home(animate=False)
        self.update_instruction("Press Esc to return.")
        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
        self.call_after_refresh(detail_view.focus)

    async def show_device_analyze(self) -> None:
        """Display device analysis."""

        if self.snapshot_device is None:
            return

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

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
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            return

        lines = []

        if analysis.model:
            lines.append(f"Model: {analysis.model}")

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
        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
        self.call_after_refresh(detail_view.focus)

    async def capture_profile_naming(self, event: events.Key) -> None:
        """Execute captured profile naming."""

        if event.key == "escape":
            event.prevent_default()
            await self._command_dispatcher(CommandDispatcherDirection.BACK)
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
                f"Profile name failed: {exc}\nUse a new name and press Enter OR press Esc."
            )

            return

        if repository.exists(profile_name):
            if self.capture_profile_name == profile_name:  # overwrite existing profile
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            else:
                self.capture_profile_name = profile_name
                self.update_instruction(
                    f"Profile {profile_name} is already in use.\n"
                    "Press Enter to overwrite the existing profile OR\n"
                    "use a new name and press Enter OR press Esc."
                )
        else:
            self.capture_profile_name = profile_name
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

        event.prevent_default()

    async def device_capture_profile(self) -> None:
        """Capture the selected device and save the profile."""

        if self.capture_device is None:
            return

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_1
            )

            engine = ConfigurationEngine.from_file(self.configuration_path())
            profile = await asyncio.to_thread(engine.capture, self.capture_device)
            self.mark_device_success(self.capture_device)
            if self._finish_abandoned_operation():
                return

            repository = self.profile_repository()
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

            repository.write(self.capture_profile_name, profile)
        except (
            ValueError,
            OSError,
            TimeoutError,
        ) as exc:
            self.mark_device_unavailable(self.capture_device)
            if self._finish_abandoned_operation():
                return

            self.show_operation_failure(f"Capture failed: {exc}")
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            return

        self.update_instruction(
            f'Profile "{self.capture_profile_name}" captured successfully.\nPress Esc to return.',
        )

        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

    def _get_compare_models(
        self,
    ) -> tuple[str | None, str | None]:
        """Return the selected device and profile model numbers."""

        device_model = None

        if self.compare_device is not None:
            for device in self.devices_available:
                if device.friendly_name == self.compare_device:
                    device_model = device.model_id
                    break

        profile_model = None

        if self.compare_device_profile is not None:
            repository = self.profile_repository()

            try:
                profile = repository.read(self.compare_device_profile)
            except (
                OSError,
                ValueError,
            ):
                return device_model, None

            profile_model = profile.model

        return device_model, profile_model

    async def show_compare_device(self) -> None:
        """Compare the selected device with the selected profile."""

        if self.compare_device is None:
            return

        if self.compare_device_profile is None:
            return

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_1
            )

            engine = ConfigurationEngine.from_file(self.configuration_path())
            repository = self.profile_repository()
            profile = repository.read(self.compare_device_profile)
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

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
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            return

        table = self.query_one("#compare-view", DataTable)
        table.clear(columns=True)
        table.add_column("Property", width=32)
        table.add_column("Current", width=30)
        table.add_column("Profile", width=30)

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
        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
        self.call_after_refresh(table.focus)

    async def show_apply(self) -> None:
        """Apply the selected profile to the selected device."""

        if self.apply_device is None:
            return

        if self.apply_profile is None:
            return

        apply_device = (
            self.apply_device
        )  # FIXME unnecessary variable when self.apply_device is a str

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_1
            )

            repository = self.profile_repository()
            profile = repository.read(self.apply_profile)
        except (
            OSError,
            ValueError,
        ) as exc:
            self.show_operation_failure(f"Unable to read profile: {exc}")
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            return

        device_model = ""
        for device in self.devices_available:
            if device.friendly_name == apply_device:
                device_model = device.model_id
                break

        if device_model and profile.model and device_model != profile.model:
            self.update_instruction(
                "Cannot apply profile.\n"
                f"Device model: {device_model}   Profile model: {profile.model}\n"
                "Press Esc to return."
            )

            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
            return

        self.update_instruction(
            "Please wait... Note that Esc is ignored until the command completes.",
        )

        await asyncio.sleep(0)

        try:
            await self._command_dispatcher(
                CommandDispatcherDirection.SET, CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            )

            engine = ConfigurationEngine.from_file(self.configuration_path())

            def update_apply_progress(message: str) -> None:
                self.call_from_thread(self.update_instruction, message)

            def run_apply() -> ProfileApplyResult:
                return engine.apply(
                    apply_device,
                    profile,
                    on_progress=update_apply_progress,
                )

            apply_result = await asyncio.to_thread(run_apply)
            difference = apply_result.difference

            if apply_result.verified:
                self.mark_device_success(apply_device)

        except (
            ValueError,
            OSError,
            TimeoutError,
        ):
            self.mark_device_unavailable(apply_device)
            await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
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

        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
        self.call_after_refresh(table.focus)

    def _load_devices_from_configuration(self) -> list[DeviceSummary]:
        """Load devices from the current configuration."""

        engine = ConfigurationEngine.from_file(self.configuration_path())
        return list(engine.devices())

    def load_devices(self) -> None:
        """Load and display the available devices."""

        load_error: Exception | None = None

        try:
            devices = self._load_devices_from_configuration()
            self.devices_available = sorted(
                devices,
                key=lambda device: (device.friendly_name or device.ieee_address).lower(),
            )
        except (
            OSError,
            ValueError,
            RuntimeError,
            TimeoutError,
        ) as exc:
            self.devices_available = []
            load_error = exc

        device_list = self.query_one("#device-inventory-list", ListView)
        device_list.clear()

        for index, device in enumerate(
            self.devices_available,
            start=1,
        ):
            name = device.friendly_name or device.ieee_address
            device_list.append(ListItem(Label(f"{index:>2}  {name}")))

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
        elif self.devices_available:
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
        """Refresh and alphabetize the device list."""

        device_list = self.query_one("#device-inventory-list", ListView)
        devices_had_focus = device_list.has_focus

        try:
            devices = sorted(
                self._load_devices_from_configuration(),
                key=lambda device: device.friendly_name.casefold(),
            )

        except (
            OSError,
            ValueError,
            RuntimeError,
            TimeoutError,
        ) as exc:
            self.update_instruction(f"Refresh failed: {exc}", error=True)
            return False

        selected_name: str | None = None
        if device_list.index is not None:
            index = device_list.index
            if 0 <= index < len(self.devices_available):
                selected_name = self.devices_available[index].friendly_name

        await device_list.clear()
        self.devices_available = devices

        for number, device in enumerate(self.devices_available, start=1):
            await device_list.append(self.make_device_list_item(number, device))

        if not self.devices_available:
            device_list.index = None
            self.update_instruction("No devices found.")

            if devices_had_focus:
                self.call_after_refresh(device_list.focus)

            return True

        new_index = 0
        if selected_name is not None:
            for index, device in enumerate(self.devices_available):
                if device.friendly_name == selected_name:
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
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_CAPTURE:
                self.capture_device = device.friendly_name
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_COMPARE:
                self.compare_device = device.friendly_name
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_APPLY:
                self.apply_device = device.friendly_name
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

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
                        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)
                    case CommandProgress.WAITING_FOR_USER_2:
                        self.profile_compare_second = profile_name
                        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_COMPARE:
                self.compare_device_profile = profile_name
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_APPLY:
                self.apply_profile = profile_name
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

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
                        await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

    async def on_key(
        self,
        event: events.Key,
    ) -> None:
        """Handle keyboard input for command selection and command actions."""

        # Give an active text field first chance to receive ordinary keystrokes.
        if self.profile_name_input_mode == ProfileNameInputMode.RENAME:
            await self.profile_renaming_2(event)
            return

        if self.profile_name_input_mode == ProfileNameInputMode.CAPTURE:
            await self.capture_profile_naming(event)
            return

        if self.profile_deleting_active:
            if await self.profile_deleting_2(event):
                await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            return

        if event.key == "question mark":
            event.prevent_default()
            if (
                self.command_progress == CommandProgress.INACTIVE
                or self.command_progress == CommandProgress.WAITING_FOR_USER_1
            ):
                self.action_help()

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

        #        event.prevent_default() - FIXME Examine all paths for correct usage
        if event.key != "enter":
            return

        match self.active_command:
            case Command.PROFILES_COMPARE:  # show complete profile
                if self.command_progress == CommandProgress.WAITING_FOR_USER_3:
                    event.prevent_default()
                    await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_COMPARE:  # compare mismatched models
                if (
                    self.command_progress == CommandProgress.WAITING_FOR_USER_3
                    and self.compare_model_mismatch_pending
                ):
                    event.prevent_default()
                    await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

            case Command.DEVICE_APPLY:  # DEVICE_APPLY execute request
                if self.command_progress == CommandProgress.WAITING_FOR_USER_3:
                    event.prevent_default()
                    await self._command_dispatcher(CommandDispatcherDirection.FORWARD)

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
            self.configuration_directory = active_configuration_directory()
        except (OSError, TypeError, ValueError) as exc:
            self.hide_navigation_chrome()
            self.update_instruction(
                f"Unable to determine the active configuration directory: {exc}",
                error=True,
            )

            return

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

        self.hide_navigation_chrome()
        self.push_screen(StartupScreen(), self._startup_complete)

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
        self.push_screen(StartupScreen(), self._startup_complete)

    def _startup_complete(
        self,
        result: object,
    ) -> None:
        """Finish startup and load the main application."""

        self.show_navigation_chrome()

        if result == "help":
            self.help_returns_to_startup = True
            self.show_help()
            return

        self.load_devices()

    def action_help(self) -> None:
        """Show Help unless a command is waiting for a read."""

        if self.command_progress == CommandProgress.WAITING_FOR_READ_1:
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
        if self.help_returns_to_startup:
            self.help_returns_to_startup = False
            self.query_one("#command-title").display = False
            self.push_screen(StartupScreen(), self._startup_complete)
            return

        for widget_id in self.help_previous_workspace:
            self.query_one(f"#{widget_id}").display = True

        command_title = self.query_one("#command-title", Static)
        instruction = self.query_one("#instruction", Static)

        if self.help_previous_title is not None:
            command_title.update(self.help_previous_title)

        if self.help_previous_instruction is not None:
            instruction.update(self.help_previous_instruction)

        self.help_previous_workspace = []
        self.help_previous_focus = None
        self.help_previous_title = None
        self.help_previous_instruction = None

        if self.help_previous_focus is not None:
            previous_focus = self.query_one(f"#{self.help_previous_focus}")
            self.call_after_refresh(previous_focus.focus)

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
            self.update_instruction("Select a device, then choose a command.")
            self.call_after_refresh(command_list.focus)
            return

        self.configuration_directory = configuration_directory
        command_list.index = Command.PROGRAM_SETUP
        self.update_instruction("Select a device, then choose a command.")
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
            await self._command_dispatcher(CommandDispatcherDirection.BACK)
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
