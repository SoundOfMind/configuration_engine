from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIRECTORY_NAME = "logs"
LOG_FILE_NAME = "configuration_engine.log"

MAX_LOG_SIZE = 1_000_000
LOG_BACKUP_COUNT = 3

_LOGGER_NAME = "configuration_engine"


def configure_logging(configuration_directory: Path) -> None:
    """Configure file logging in the active configuration directory."""
    log_directory = configuration_directory / LOG_DIRECTORY_NAME
    log_directory.mkdir(parents=True, exist_ok=True)

    log_path = log_directory / LOG_FILE_NAME
    logger = logging.getLogger(_LOGGER_NAME)

    # Avoid reopening the same file when startup resolves the same directory.
    for handler in logger.handlers:
        if (
            isinstance(handler, RotatingFileHandler)
            and Path(handler.baseFilename) == log_path.resolve()
        ):
            return

    handler = RotatingFileHandler(
        log_path,
        maxBytes=MAX_LOG_SIZE,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s.%(module)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)

    for existing_handler in tuple(logger.handlers):
        logger.removeHandler(existing_handler)
        existing_handler.close()

    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)

    logger.info("File logging initialized.")


def close_logging() -> None:
    """Flush and close all application file log handlers."""
    logger = logging.getLogger(_LOGGER_NAME)

    for handler in tuple(logger.handlers):
        logger.removeHandler(handler)
        handler.flush()
        handler.close()
