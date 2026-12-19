from __future__ import annotations

import logging
from collections.abc import Generator

import pytest

from configuration_engine.app_logging import (
    LOG_DIRECTORY_NAME,
    LOG_FILE_NAME,
    close_logging,
    configure_logging,
)


@pytest.fixture(autouse=True)
def cleanup_logging() -> Generator[None]:
    close_logging()
    yield
    close_logging()


def test_configure_logging_creates_log_file(tmp_path):
    configure_logging(tmp_path)

    logger = logging.getLogger("configuration_engine")
    logger.info("Test log message.")

    log_file = tmp_path / LOG_DIRECTORY_NAME / LOG_FILE_NAME

    assert log_file.is_file()
    assert "File logging initialized." in log_file.read_text(encoding="utf-8")
    assert "Test log message." in log_file.read_text(encoding="utf-8")


def test_configure_logging_does_not_add_duplicate_handlers(tmp_path):
    configure_logging(tmp_path)
    configure_logging(tmp_path)

    logger = logging.getLogger("configuration_engine")

    assert len(logger.handlers) == 1


def test_configure_logging_switches_directories(tmp_path):
    first_directory = tmp_path / "first"
    second_directory = tmp_path / "second"

    configure_logging(first_directory)
    logging.getLogger("configuration_engine").info("First directory message.")

    configure_logging(second_directory)
    logging.getLogger("configuration_engine").info("Second directory message.")

    first_log = first_directory / LOG_DIRECTORY_NAME / LOG_FILE_NAME
    second_log = second_directory / LOG_DIRECTORY_NAME / LOG_FILE_NAME

    assert "First directory message." in first_log.read_text(encoding="utf-8")
    assert "Second directory message." in second_log.read_text(encoding="utf-8")
    assert "Second directory message." not in first_log.read_text(encoding="utf-8")
