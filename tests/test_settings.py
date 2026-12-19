from pathlib import Path

import pytest

from configuration_engine.settings import (
    SettingsScreen,
)


def test_remove_old_configuration_directory_removes_empty_directory(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "old-configuration"
    directory.mkdir()

    settings = SettingsScreen.__new__(SettingsScreen)

    settings._remove_old_configuration_directory(directory)

    assert not directory.exists()


def test_remove_old_configuration_directory_refuses_non_empty_directory(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "old-configuration"
    directory.mkdir()

    (directory / "credentials.yaml").write_text(
        "important data\n",
        encoding="utf-8",
    )

    settings = SettingsScreen.__new__(SettingsScreen)

    with pytest.raises(
        OSError,
        match="The directory is not empty. Remaining items: credentials.yaml",
    ):
        settings._remove_old_configuration_directory(directory)

    assert directory.exists()
    assert (directory / "credentials.yaml").exists()


def test_move_configuration_moves_logs_directory(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"

    logs = source / "logs"
    logs.mkdir(parents=True)

    log_file = logs / "configuration_engine.log"
    log_file.write_text(
        "Existing diagnostic entry\n",
        encoding="utf-8",
    )

    settings = SettingsScreen.__new__(SettingsScreen)

    settings._move_configuration(source, destination)

    assert not logs.exists()
    assert (destination / "logs" / "configuration_engine.log").read_text(
        encoding="utf-8"
    ) == "Existing diagnostic entry\n"


def test_move_configuration_rolls_back_when_logs_destination_exists(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"

    source.mkdir()
    (source / "config.yaml").write_text(
        "source configuration\n",
        encoding="utf-8",
    )

    source_logs = source / "logs"
    source_logs.mkdir()
    (source_logs / "configuration_engine.log").write_text(
        "source log\n",
        encoding="utf-8",
    )

    destination_logs = destination / "logs"
    destination_logs.mkdir(parents=True)
    (destination_logs / "existing.log").write_text(
        "destination log\n",
        encoding="utf-8",
    )

    settings = SettingsScreen.__new__(SettingsScreen)

    with pytest.raises(FileExistsError, match="logs"):
        settings._move_configuration(source, destination)

    assert (source / "config.yaml").read_text(encoding="utf-8") == ("source configuration\n")
    assert (source_logs / "configuration_engine.log").read_text(encoding="utf-8") == "source log\n"
    assert (destination_logs / "existing.log").read_text(encoding="utf-8") == "destination log\n"


def test_save_failure_rolls_back_and_restores_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import configuration_engine.settings as settings_module

    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()

    settings = SettingsScreen.__new__(SettingsScreen)
    settings.original_configuration_directory = source
    settings.configuration_directory = destination

    move_calls: list[tuple[Path, Path]] = []
    logging_directories: list[Path] = []
    close_calls: list[bool] = []
    errors: list[str] = []

    monkeypatch.setattr(
        settings,
        "_validate_move_destination",
        lambda *_: None,
    )
    monkeypatch.setattr(
        settings,
        "_move_configuration",
        lambda src, dst: move_calls.append((src, dst)),
    )
    monkeypatch.setattr(
        settings,
        "_save_configuration",
        lambda _: (_ for _ in ()).throw(OSError("Simulated save failure")),
    )
    monkeypatch.setattr(
        settings_module,
        "configure_logging",
        lambda directory: logging_directories.append(directory),
    )
    monkeypatch.setattr(
        settings_module,
        "close_logging",
        lambda: close_calls.append(True),
    )
    monkeypatch.setattr(
        settings_module,
        "write_location_pointer",
        lambda _: None,
    )
    monkeypatch.setattr(settings, "_show_error", errors.append)

    settings.save()

    assert move_calls == [
        (source, destination),
        (destination, source),
    ]
    assert logging_directories == [destination, source]
    assert len(close_calls) == 2
    assert errors == ["Unable to save settings: Simulated save failure"]
