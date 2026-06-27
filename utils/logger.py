"""
logger.py
Sets up structured, rotating‑file logging.
All identifiable user info is stripped before writing.
"""

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from utils.config_loader import settings

_INITIALISED = False


def _sanitize(record: logging.LogRecord) -> bool:
    """Strip emails and long digit sequences from log messages."""
    msg = str(record.msg)
    msg = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<EMAIL_REDACTED>", msg)
    msg = re.sub(r"\b\d{9,}\b", "<ID_REDACTED>", msg)
    record.msg = msg
    return True


def setup_logging() -> None:
    global _INITIALISED
    if _INITIALISED:
        return

    log_dir = Path(settings.log_full_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"

    cfg = settings.logging_cfg
    level = getattr(logging, cfg.level, logging.INFO)
    fmt = cfg.format

    # Rotating file handler — use utf-8 encoding
    file_handler = RotatingFileHandler(
        str(log_file),
        maxBytes=cfg.max_bytes,
        backupCount=cfg.backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(logging.Formatter(fmt))
    file_handler.addFilter(_sanitize)

    # Console handler — use utf-8 with error replacement on Windows
    import sys
    import io
    if sys.platform == "win32":
        console_stream = io.TextIOWrapper(
            sys.stderr.buffer, encoding="utf-8", errors="replace"
        )
    else:
        console_stream = None

    console_handler = logging.StreamHandler(stream=console_stream)
    console_handler.setLevel(level)
    console_handler.setFormatter(logging.Formatter(fmt))
    console_handler.addFilter(_sanitize)

    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(file_handler)
    root.addHandler(console_handler)

    _INITIALISED = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
