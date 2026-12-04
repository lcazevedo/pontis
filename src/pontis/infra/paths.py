# SPDX-License-Identifier: GPL-3.0-or-later
"""Application directories, resolved through ``platformdirs``."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from platformdirs import user_config_path, user_data_path, user_log_path

APP_NAME = "pontis"


def _ensure_private_dir(path: Path) -> Path:
    """Restrict app directory permissions to owner-only (0700)."""
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path


def data_dir() -> Path:
    """Directory for the database and app state."""
    return _ensure_private_dir(user_data_path(APP_NAME, ensure_exists=True))


def config_dir() -> Path:
    """Directory for the app's own configuration (e.g. its rclone.conf)."""
    return _ensure_private_dir(user_config_path(APP_NAME, ensure_exists=True))


def log_dir() -> Path:
    """Directory for rotating logs."""
    return _ensure_private_dir(user_log_path(APP_NAME, ensure_exists=True))


def default_db_path() -> Path:
    """Default location of the SQLite database."""
    return data_dir() / "pontis.db"
