"""Shared filesystem operations for protected application files."""

from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path


def require_read_only(path: Path) -> None:
    """Require an existing file to have no write permissions."""

    if not path.is_file():
        raise FileNotFoundError(path)

    mode = stat.S_IMODE(path.stat().st_mode)

    if mode & 0o222:
        raise PermissionError(f"File must be read-only before persistence: {path}")


def make_read_only(path: Path) -> None:
    """Remove all write permissions and verify the result."""

    current_mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(current_mode & ~0o222)

    require_read_only(path)


def make_writable(path: Path) -> None:
    """Temporarily grant the owner write permission."""

    current_mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(current_mode | stat.S_IWUSR)


def replace_file(path: Path, replacement: Path) -> None:
    """Atomically replace a file, handling a read-only Windows destination."""

    original_mode: int | None = None

    try:
        os.replace(replacement, path)
        return

    except PermissionError:
        if not path.exists():
            raise

        original_mode = stat.S_IMODE(path.stat().st_mode)

    try:
        make_writable(path)
        os.replace(replacement, path)

    except Exception:
        if path.exists() and original_mode is not None:
            path.chmod(original_mode)

        raise


def temporary_path(path: Path, purpose: str) -> Path:
    """Create a temporary file alongside the target file."""

    file_descriptor, name = tempfile.mkstemp(
        prefix=f".{path.name}.{purpose}.",
        suffix=".tmp",
        dir=path.parent,
    )
    os.close(file_descriptor)

    return Path(name)


def write_backup(path: Path) -> None:
    """Create or atomically replace a read-only backup."""

    backup = path.with_name(f"{path.name}.bak")
    temporary = temporary_path(path, "backup")

    try:
        with path.open("rb") as source, temporary.open("wb") as destination:
            while True:
                chunk = source.read(1024 * 1024)

                if not chunk:
                    break

                destination.write(chunk)

            destination.flush()
            os.fsync(destination.fileno())

        make_read_only(temporary)
        replace_file(backup, temporary)
        make_read_only(backup)

    finally:
        if temporary.exists():
            make_writable(temporary)
            temporary.unlink()


def write_atomic(
    path: Path,
    purpose: str,
    writer: Callable[[Path], None],
    validator: Callable[[Path], None],
) -> None:
    """Write, validate, and atomically install a protected file."""

    temporary = temporary_path(path, purpose)

    try:
        writer(temporary)
        validator(temporary)

        make_read_only(temporary)
        replace_file(path, temporary)
        make_read_only(path)

    finally:
        if temporary.exists():
            make_writable(temporary)
            temporary.unlink()
