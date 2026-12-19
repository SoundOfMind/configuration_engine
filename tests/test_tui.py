import asyncio
from pathlib import Path
from threading import Event
from unittest.mock import PropertyMock, patch

from textual.widgets import Button

from configuration_engine.device_compliance import DeviceCompliance
from configuration_engine.profile import Profile
from configuration_engine.profile_repository import ProfileRepository
from configuration_engine.tui import (
    Command,
    CommandProgress,
    ConfigurationApp,
    ExitConfirmationScreen,
)


async def _test_escape_requests_abandonment_without_cancelling_the_task() -> None:
    app = ConfigurationApp()

    worker_started = Event()
    release_worker = Event()

    def pending_worker() -> None:
        worker_started.set()
        release_worker.wait(timeout=2)

    async def pending_operation() -> None:
        await asyncio.to_thread(pending_worker)

    async with app.run_test():
        app.active_command = Command.DEVICE_SNAPSHOT
        app._start_operation(
            pending_operation(),
            CommandProgress.WAITING_FOR_READ_WRITE_FINAL,
        )
        operation_task = app.operation_task
        assert await asyncio.to_thread(worker_started.wait, 2)

        with patch.object(app, "_return_to_command_list") as return_to_command_list:
            await app._command_dispatcher_backward()

            assert app.operation_abandoned
            assert app.command_progress == CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            assert operation_task is not None
            assert not operation_task.cancelled()
            return_to_command_list.assert_not_called()

            # Repeated Esc does not cancel the task or return before it finishes.
            await app._command_dispatcher_backward()
            assert not operation_task.cancelled()
            return_to_command_list.assert_not_called()

            release_worker.set()
            await operation_task
            return_to_command_list.assert_called_once()


def test_escape_requests_abandonment_without_cancelling_the_task() -> None:
    asyncio.run(_test_escape_requests_abandonment_without_cancelling_the_task())


async def _test_exit_confirmation_defaults_to_staying(
    configuration_directory: Path,
) -> None:
    configuration_file = configuration_directory / "config.yaml"
    configuration_file.touch()

    app = ConfigurationApp()

    with (
        patch(
            "configuration_engine.tui.active_configuration_directory",
            return_value=configuration_directory,
        ),
        patch(
            "configuration_engine.tui.application_lock_file",
            return_value=configuration_directory / "application.lock",
        ),
        patch.object(ConfigurationApp, "load_devices"),
    ):
        async with app.run_test() as pilot:
            await pilot.press("escape")
            await pilot.pause()

            assert isinstance(app.screen, ExitConfirmationScreen)
            assert app.screen.query_one("#stay", Button).has_focus

            await pilot.press("enter")
            await pilot.pause()

            assert app.is_running
            assert not isinstance(app.screen, ExitConfirmationScreen)


def test_exit_confirmation_defaults_to_staying(tmp_path: Path) -> None:
    asyncio.run(_test_exit_confirmation_defaults_to_staying(tmp_path))


async def _test_escape_on_confirmation_cancels_exit(
    configuration_directory: Path,
) -> None:
    (configuration_directory / "config.yaml").touch()
    app = ConfigurationApp()

    with (
        patch(
            "configuration_engine.tui.active_configuration_directory",
            return_value=configuration_directory,
        ),
        patch(
            "configuration_engine.tui.application_lock_file",
            return_value=configuration_directory / "application.lock",
        ),
        patch.object(ConfigurationApp, "load_devices"),
    ):
        async with app.run_test() as pilot:
            with patch.object(app, "exit") as exit_application:
                await pilot.press("escape")
                await pilot.pause()

                assert isinstance(app.screen, ExitConfirmationScreen)

                await pilot.press("escape")
                await pilot.pause()

                assert app.is_running
                assert not isinstance(app.screen, ExitConfirmationScreen)
                exit_application.assert_not_called()


def test_escape_on_confirmation_cancels_exit(tmp_path: Path) -> None:
    asyncio.run(_test_escape_on_confirmation_cancels_exit(tmp_path))


async def _test_exit_requires_explicit_confirmation(
    configuration_directory: Path,
) -> None:
    (configuration_directory / "config.yaml").touch()
    app = ConfigurationApp()

    with (
        patch(
            "configuration_engine.tui.active_configuration_directory",
            return_value=configuration_directory,
        ),
        patch(
            "configuration_engine.tui.application_lock_file",
            return_value=configuration_directory / "application.lock",
        ),
        patch.object(ConfigurationApp, "load_devices"),
    ):
        async with app.run_test() as pilot:
            with patch.object(app, "exit") as exit_application:
                await pilot.press("escape")
                await pilot.pause()

                assert isinstance(app.screen, ExitConfirmationScreen)

                await pilot.click("#exit")
                await pilot.pause()

                exit_application.assert_called_once()


def test_exit_requires_explicit_confirmation(tmp_path: Path) -> None:
    asyncio.run(_test_exit_requires_explicit_confirmation(tmp_path))


def test_read_profile_preserves_vendor_for_ambiguous_model(
    tmp_path: Path,
) -> None:
    app = ConfigurationApp()
    repository = ProfileRepository(tmp_path)

    original_profile = Profile(
        vendor="Original Manufacturer",
        model="SHARED_MODEL",
        values={},
    )
    repository.write("Test Profile", original_profile)

    with patch.object(
        ConfigurationApp,
        "devices_compliant",
        new_callable=PropertyMock,
    ) as compliance_property:
        compliance_property.return_value = {
            "SHARED_MODEL": DeviceCompliance(
                manufacturer="Manufacturer A",
                valid=False,
            ),
        }

        profile = app._read_profile(repository, "Test Profile")

    profile = app._read_profile(repository, "Test Profile")

    assert profile.vendor == "Original Manufacturer"
    assert repository.read("Test Profile").vendor == "Original Manufacturer"


def test_read_profile_corrects_vendor_for_compliant_model(
    tmp_path: Path,
) -> None:
    app = ConfigurationApp()
    repository = ProfileRepository(tmp_path)

    original_profile = Profile(
        vendor="Old Manufacturer",
        model="KNOWN_MODEL",
        values={},
    )
    repository.write("Test Profile", original_profile)

    with patch.object(
        ConfigurationApp,
        "devices_compliant",
        new_callable=PropertyMock,
    ) as compliance_property:
        compliance_property.return_value = {
            "KNOWN_MODEL": DeviceCompliance(
                manufacturer="Correct Manufacturer",
                valid=True,
            ),
        }

        profile = app._read_profile(repository, "Test Profile")

    assert profile.vendor == "Correct Manufacturer"
    assert repository.read("Test Profile").vendor == "Correct Manufacturer"


def test_read_profile_migrates_version_and_corrects_vendor(
    tmp_path: Path,
) -> None:
    app = ConfigurationApp()
    repository = ProfileRepository(tmp_path)

    profile_path = tmp_path / "Legacy Profile.yaml"
    profile_path.write_text(
        "vendor: Old Manufacturer\nmodel: KNOWN_MODEL\nvalues:\n  oldProperty: value\n",
        encoding="utf-8",
    )

    with patch.object(
        ConfigurationApp,
        "devices_compliant",
        new_callable=PropertyMock,
    ) as compliance_property:
        compliance_property.return_value = {
            "KNOWN_MODEL": DeviceCompliance(
                manufacturer="Correct Manufacturer",
                valid=True,
            ),
        }

        profile = app._read_profile(repository, "Legacy Profile")

    assert profile.vendor == "Correct Manufacturer"
    assert profile.version == 1
    assert repository.read("Legacy Profile") == profile
