import os
from pathlib import Path

import pytest

from configuration_engine.file_utils import (
    make_read_only,
    make_writable,
    replace_file,
    require_read_only,
    temporary_path,
    write_atomic,
    write_backup,
)


def test_require_read_only_accepts_read_only_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "protected.txt"
    path.write_text("content", encoding="utf-8")
    make_read_only(path)

    require_read_only(path)


def test_require_read_only_rejects_writable_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "writable.txt"
    path.write_text("content", encoding="utf-8")

    with pytest.raises(PermissionError, match="read-only"):
        require_read_only(path)


def test_require_read_only_rejects_missing_file(
    tmp_path: Path,
) -> None:
    with pytest.raises(FileNotFoundError):
        require_read_only(tmp_path / "missing.txt")


def test_make_read_only_removes_all_write_permissions(
    tmp_path: Path,
) -> None:
    path = tmp_path / "protected.txt"
    path.write_text("content", encoding="utf-8")

    make_read_only(path)

    assert path.stat().st_mode & 0o222 == 0


def test_make_writable_grants_owner_write_permission(
    tmp_path: Path,
) -> None:
    path = tmp_path / "protected.txt"
    path.write_text("content", encoding="utf-8")
    make_read_only(path)

    make_writable(path)

    assert path.stat().st_mode & 0o200 != 0


def test_temporary_path_creates_file_in_target_directory(
    tmp_path: Path,
) -> None:
    target = tmp_path / "config.yaml"

    temporary = temporary_path(target, "test")

    assert temporary.parent == tmp_path
    assert temporary.is_file()
    assert temporary.name.startswith(".config.yaml.test.")
    assert temporary.suffix == ".tmp"


def test_replace_file_replaces_read_only_destination(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "target.txt"
    replacement = tmp_path / "replacement.txt"

    destination.write_text("old", encoding="utf-8")
    destination.chmod(destination.stat().st_mode & ~0o222)
    replacement.write_text("new", encoding="utf-8")

    replace_file(destination, replacement)

    assert destination.read_text(encoding="utf-8") == "new"
    assert not replacement.exists()


def test_replace_file_restores_permissions_when_replacement_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "target.txt"
    replacement = tmp_path / "replacement.txt"

    destination.write_text("old", encoding="utf-8")
    destination.chmod(destination.stat().st_mode & ~0o222)
    replacement.write_text("new", encoding="utf-8")
    original_mode = destination.stat().st_mode

    def fail_replace(
        source: Path,
        target: Path,
    ) -> None:
        del source, target
        raise PermissionError("simulated replacement failure")

    monkeypatch.setattr(
        "configuration_engine.file_utils.os.replace",
        fail_replace,
    )

    with pytest.raises(PermissionError, match="simulated"):
        replace_file(destination, replacement)

    assert destination.read_text(encoding="utf-8") == "old"
    assert destination.stat().st_mode == original_mode
    assert replacement.exists()


def test_write_backup_creates_read_only_backup(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("original: true\n", encoding="utf-8")

    write_backup(path)

    backup = tmp_path / "config.yaml.bak"

    assert backup.read_text(encoding="utf-8") == "original: true\n"
    assert backup.stat().st_mode & 0o222 == 0


def test_write_backup_replaces_existing_read_only_backup(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.yaml"
    backup = tmp_path / "config.yaml.bak"

    path.write_text("current: true\n", encoding="utf-8")
    backup.write_text("stale: true\n", encoding="utf-8")
    backup.chmod(backup.stat().st_mode & ~0o222)

    write_backup(path)

    assert backup.read_text(encoding="utf-8") == "current: true\n"
    assert backup.stat().st_mode & 0o222 == 0


def test_write_atomic_installs_validated_read_only_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.yaml"

    def writer(temporary: Path) -> None:
        temporary.write_text("new content\n", encoding="utf-8")

    def validator(temporary: Path) -> None:
        assert temporary.read_text(encoding="utf-8") == "new content\n"

    write_atomic(path, "test", writer, validator)

    assert path.read_text(encoding="utf-8") == "new content\n"
    assert path.stat().st_mode & 0o222 == 0
    assert list(tmp_path.glob(".config.yaml.*.tmp")) == []


def test_write_atomic_preserves_original_when_validation_fails(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("original content\n", encoding="utf-8")
    path.chmod(path.stat().st_mode & ~0o222)
    original_mode = path.stat().st_mode

    def writer(temporary: Path) -> None:
        temporary.write_text("invalid content\n", encoding="utf-8")

    def validator(temporary: Path) -> None:
        del temporary
        raise ValueError("simulated validation failure")

    with pytest.raises(ValueError, match="simulated"):
        write_atomic(path, "test", writer, validator)

    assert path.read_text(encoding="utf-8") == "original content\n"
    assert path.stat().st_mode == original_mode
    assert list(tmp_path.glob(".config.yaml.*.tmp")) == []


def test_replace_file_retries_after_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "target.txt"
    replacement = tmp_path / "replacement.txt"

    destination.write_text("old", encoding="utf-8")
    make_read_only(destination)
    replacement.write_text("new", encoding="utf-8")

    original_replace = os.replace
    attempts = 0

    def fail_once(
        source: Path,
        target: Path,
    ) -> None:
        nonlocal attempts
        attempts += 1

        if attempts == 1:
            raise PermissionError("simulated Windows read-only destination")

        original_replace(source, target)

    monkeypatch.setattr(
        "configuration_engine.file_utils.os.replace",
        fail_once,
    )

    replace_file(destination, replacement)

    assert attempts == 2
    assert destination.read_text(encoding="utf-8") == "new"
    assert not replacement.exists()


def test_write_atomic_cleans_up_after_writer_failure(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("original content\n", encoding="utf-8")

    def writer(temporary: Path) -> None:
        temporary.write_text("partial content\n", encoding="utf-8")
        raise OSError("simulated write failure")

    def validator(temporary: Path) -> None:
        del temporary

    with pytest.raises(OSError, match="simulated write failure"):
        write_atomic(path, "test", writer, validator)

    assert path.read_text(encoding="utf-8") == "original content\n"
    assert list(tmp_path.glob(".config.yaml.*.tmp")) == []


def test_write_backup_cleans_up_after_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("original content\n", encoding="utf-8")

    def fail_fsync(file_descriptor: int) -> None:
        del file_descriptor
        raise OSError("simulated backup failure")

    monkeypatch.setattr(
        "configuration_engine.file_utils.os.fsync",
        fail_fsync,
    )

    with pytest.raises(OSError, match="simulated backup failure"):
        write_backup(path)

    assert not path.with_name("config.yaml.bak").exists()
    assert list(tmp_path.glob(".config.yaml.*.tmp")) == []
