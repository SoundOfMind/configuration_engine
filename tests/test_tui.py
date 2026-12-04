import asyncio
from threading import Event
from unittest.mock import patch

from textual.widgets import Button

from configuration_engine.tui import (
    Command,
    CommandDispatcherDirection,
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
            await app._command_dispatcher(CommandDispatcherDirection.BACK)

            assert app.operation_abandoned
            assert app.command_progress == CommandProgress.WAITING_FOR_READ_WRITE_FINAL
            assert operation_task is not None
            assert not operation_task.cancelled()
            return_to_command_list.assert_not_called()

            # Repeated Esc does not cancel the task or return before it finishes.
            await app._command_dispatcher(CommandDispatcherDirection.BACK)
            assert not operation_task.cancelled()
            return_to_command_list.assert_not_called()

            release_worker.set()
            await operation_task
            return_to_command_list.assert_called_once()


def test_escape_requests_abandonment_without_cancelling_the_task() -> None:
    asyncio.run(_test_escape_requests_abandonment_without_cancelling_the_task())


async def _test_exit_confirmation_defaults_to_staying() -> None:
    app = ConfigurationApp()

    async with app.run_test() as pilot:
        with patch.object(app, "load_devices"):
            await pilot.press("enter")
            await pilot.pause()

        await pilot.press("escape")
        await pilot.pause()

        assert isinstance(app.screen, ExitConfirmationScreen)
        assert app.screen.query_one("#stay", Button).has_focus

        await pilot.press("enter")
        await pilot.pause()

        assert app.is_running
        assert not isinstance(app.screen, ExitConfirmationScreen)


def test_exit_confirmation_defaults_to_staying() -> None:
    asyncio.run(_test_exit_confirmation_defaults_to_staying())


async def _test_escape_on_confirmation_cancels_exit() -> None:
    app = ConfigurationApp()

    async with app.run_test() as pilot:
        with patch.object(app, "load_devices"):
            await pilot.press("enter")
            await pilot.pause()

        with patch.object(app, "exit") as exit_application:
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, ExitConfirmationScreen)

            await pilot.press("escape")
            await pilot.pause()

            assert app.is_running
            assert not isinstance(app.screen, ExitConfirmationScreen)
            exit_application.assert_not_called()


def test_escape_on_confirmation_cancels_exit() -> None:
    asyncio.run(_test_escape_on_confirmation_cancels_exit())


async def _test_exit_requires_explicit_confirmation() -> None:
    app = ConfigurationApp()

    async with app.run_test() as pilot:
        with patch.object(app, "load_devices"):
            await pilot.press("enter")
            await pilot.pause()

        with patch.object(app, "exit") as exit_application:
            await pilot.press("escape")
            await pilot.pause()

            assert isinstance(app.screen, ExitConfirmationScreen)
            await pilot.click("#exit")
            await pilot.pause()

            exit_application.assert_called_once()


def test_exit_requires_explicit_confirmation() -> None:
    asyncio.run(_test_exit_requires_explicit_confirmation())
