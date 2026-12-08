# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and UI tests for SingleInstanceGuard and external window reactivation."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QSystemTrayIcon

from pontis.app import parse_gui_args
from pontis.domain.models import (
    Endpoint,
    RunResult,
    RunStatus,
    Schedule,
    ScheduleKind,
    SyncProfile,
)
from pontis.infra.repositories import RunRepository
from pontis.infra.settings import AppSettings, SettingsManager
from pontis.services.profile_service import ProfileService
from pontis.services.remote_service import RemoteService
from pontis.services.run_service import RunService
from pontis.ui.main_window import MainWindow
from pontis.ui.single_instance import SingleInstanceGuard

if TYPE_CHECKING:
    from pathlib import Path

    from pytestqt.qtbot import QtBot

os.environ["QT_QPA_PLATFORM"] = "offscreen"


def _spawn_secondary_notify(lock_dir: Path, *, show_window: bool) -> subprocess.Popen[bytes]:
    """Run secondary SingleInstanceGuard acquire + notify_existing in a real child process."""
    script = (
        "from pathlib import Path; "
        "from pontis.ui.single_instance import SingleInstanceGuard; "
        f"g = SingleInstanceGuard(lock_dir=Path({str(lock_dir)!r})); "
        "assert g.acquire() is False; "
        f"assert g.notify_existing(show_window={show_window!r}) is True"
    )
    return subprocess.Popen([sys.executable, "-c", script])


def test_single_instance_guard_acquire_notify_and_release(qtbot: QtBot, tmp_path: Path) -> None:
    """Primary acquires lock, receives SHOW/PING IPC from child processes, and releases cleanly."""
    primary = SingleInstanceGuard(lock_dir=tmp_path)

    assert primary.acquire() is True
    assert primary.is_primary is True

    try:
        # 1. Secondary child fails acquire() and SHOW triggers activation_requested
        with qtbot.waitSignal(primary.activation_requested, timeout=5000):
            show_proc = _spawn_secondary_notify(tmp_path, show_window=True)
        assert show_proc.wait(timeout=5) == 0

        # 2. PING succeeds without triggering activation_requested
        activations: list[None] = []
        primary.activation_requested.connect(lambda: activations.append(None))

        ping_proc = _spawn_secondary_notify(tmp_path, show_window=False)
        qtbot.waitUntil(lambda: ping_proc.poll() is not None, timeout=5000)
        assert ping_proc.returncode == 0
        assert activations == []
    finally:
        primary.release()
        assert primary.is_primary is False

    # 3. After release, another guard can acquire cleanly
    tertiary = SingleInstanceGuard(lock_dir=tmp_path)
    try:
        assert tertiary.acquire() is True
    finally:
        tertiary.release()


def test_single_instance_guard_cleans_stale_socket(tmp_path: Path) -> None:
    """A leftover server socket without an active lock does not block acquire()."""
    probe = SingleInstanceGuard(lock_dir=tmp_path)
    stale_server = QLocalServer()
    assert stale_server.listen(probe.server_name) is True
    stale_server.close()

    guard = SingleInstanceGuard(lock_dir=tmp_path)
    try:
        assert guard.acquire() is True
    finally:
        guard.release()


def test_parse_gui_args_ignores_empty_desktop_placeholders() -> None:
    """Empty %U placeholders from desktop launchers do not route to CLI."""
    assert parse_gui_args([""]) == (True, False)
    assert parse_gui_args(["", "--minimized"]) == (True, True)


def test_main_window_activate_from_external_launch_restores_tray_window(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """External launch signal restores a tray-hidden window and clears _started_minimized."""
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args, **kwargs: None)

    db_path = tmp_path / "single.db"
    settings_mgr = SettingsManager(tmp_path / "settings.json")
    settings_mgr.save(AppSettings(minimize_to_tray=True, tray_notifications=False))

    service = ProfileService(db_path=db_path)
    local_dir = tmp_path / "sync_dir"
    local_dir.mkdir()
    profile = service.add_profile(
        SyncProfile(
            name="SingleInst",
            side_a=Endpoint.local(str(local_dir)),
            side_b=Endpoint.cloud("gdrive", "Single"),
            schedule=Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=15),
        )
    )
    assert profile.id is not None
    RunRepository(service.connection).add(
        RunResult(profile_id=profile.id, status=RunStatus.SUCCESS, dry_run=False)
    )

    win = MainWindow(
        service=service,
        remote_service=MagicMock(spec=RemoteService),
        run_service=MagicMock(spec=RunService),
        db_path=db_path,
        settings_manager=settings_mgr,
    )
    qtbot.addWidget(win)

    try:
        win.start_minimized_to_tray()
        assert not win.isVisible()
        assert win._started_minimized is True

        win.activate_from_external_launch()
        assert win.isVisible()
        assert win._started_minimized is False
    finally:
        win.quit_application()
