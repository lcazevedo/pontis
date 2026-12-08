# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and UI tests for XDG autostart, --minimized startup, and dialog integration."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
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
from pontis.infra.autostart import (
    DESKTOP_FILENAME,
    AutostartManager,
    default_autostart_dir,
    format_desktop_exec,
    resolve_autostart_exec,
)
from pontis.infra.repositories import RunRepository
from pontis.infra.settings import AppSettings, SettingsManager
from pontis.services.profile_service import ProfileService
from pontis.services.remote_service import RemoteService
from pontis.services.run_service import RunService
from pontis.ui.background_watch import BackgroundWatchController
from pontis.ui.main_window import MainWindow
from pontis.ui.preferences_dialog import PreferencesDialog
from pontis.ui.watch_dialog import WatchDialog

if TYPE_CHECKING:
    from pathlib import Path

    from pytestqt.qtbot import QtBot

os.environ["QT_QPA_PLATFORM"] = "offscreen"


def test_resolve_autostart_exec_variants(tmp_path: Path) -> None:
    """resolve_autostart_exec prioritizes AppImage, frozen binary, script, then python -m."""
    # 1. AppImage overrides sys.executable (even if path contains spaces)
    appimage_path = "/opt/My Apps/Pontis 1.2.3-x86_64.AppImage"
    argv = resolve_autostart_exec(
        environ={"APPIMAGE": appimage_path},
        executable="/tmp/.mount_PontisXYZ/usr/bin/python3",
        frozen=True,
    )
    assert argv == [appimage_path, "--minimized"]

    # 2. Frozen binary without APPIMAGE
    argv = resolve_autostart_exec(
        environ={},
        executable="/opt/pontis/pontis",
        frozen=True,
    )
    assert argv == ["/opt/pontis/pontis", "--minimized"]

    # 3. Installed console script next to sys.executable
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    py_exe = bin_dir / "python"
    py_exe.write_text("", encoding="utf-8")
    pontis_script = bin_dir / "pontis"
    pontis_script.write_text("#!/bin/sh\n", encoding="utf-8")
    pontis_script.chmod(0o755)

    argv = resolve_autostart_exec(environ={}, executable=str(py_exe), frozen=False)
    assert argv == [str(pontis_script), "--minimized"]

    # 4. Fallback to `python -m pontis --minimized`
    pontis_script.unlink()
    argv = resolve_autostart_exec(environ={}, executable=str(py_exe), frozen=False)
    assert argv == [str(py_exe), "-m", "pontis", "--minimized"]


def test_format_desktop_exec_quoting_and_escaping() -> None:
    """XDG Desktop Entry Exec quoting escapes spaces, %, $, quotes, and backticks."""
    cmd = format_desktop_exec(["/home/user/My Apps/Pontis%1$dev.AppImage", "--minimized"])
    assert cmd == '"/home/user/My Apps/Pontis%%1\\$dev.AppImage" --minimized'

    simple = format_desktop_exec(["/usr/bin/pontis", "--minimized"])
    assert simple == "/usr/bin/pontis --minimized"


def test_default_autostart_dir_uses_xdg_config_home(tmp_path: Path) -> None:
    """XDG_CONFIG_HOME overrides default ~/.config/autostart."""
    assert default_autostart_dir({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "autostart"
    assert default_autostart_dir({}) == default_autostart_dir({"XDG_CONFIG_HOME": ""})


def test_autostart_manager_enable_disable_idempotent_and_reconcile(tmp_path: Path) -> None:
    """AutostartManager creates, updates, and removes the .desktop file cleanly."""
    autostart_dir = tmp_path / "autostart"
    mgr = AutostartManager(
        autostart_dir=autostart_dir,
        platform_name="linux",
        environ={"APPIMAGE": "/home/alice/Apps/Pontis-1.0.0.AppImage"},
    )

    assert mgr.is_supported() is True
    assert mgr.is_enabled() is False

    # Enable writes desktop file
    assert mgr.enable() is True
    desktop_file = autostart_dir / DESKTOP_FILENAME
    assert desktop_file.is_file()
    content = desktop_file.read_text(encoding="utf-8")
    assert "Exec=/home/alice/Apps/Pontis-1.0.0.AppImage --minimized" in content
    assert "X-GNOME-Autostart-enabled=true" in content

    # Idempotent enable does not rewrite identical file
    mtime_before = desktop_file.stat().st_mtime_ns
    assert mgr.enable() is True
    assert desktop_file.stat().st_mtime_ns == mtime_before

    # Reconcile keeps enabled only when BOTH start_on_login and has_automated_profiles are True
    assert mgr.reconcile(start_on_login=True, has_automated_profiles=False) is False
    assert not desktop_file.exists()

    assert mgr.reconcile(start_on_login=False, has_automated_profiles=True) is False
    assert not desktop_file.exists()

    assert mgr.reconcile(start_on_login=True, has_automated_profiles=True) is True
    assert desktop_file.is_file()

    # Updating AppImage path rewrites .desktop automatically on reconcile
    mgr_moved = AutostartManager(
        autostart_dir=autostart_dir,
        platform_name="linux",
        environ={"APPIMAGE": "/home/alice/Apps/Pontis-1.1.0.AppImage"},
    )
    assert mgr_moved.reconcile(start_on_login=True, has_automated_profiles=True) is True
    updated_content = desktop_file.read_text(encoding="utf-8")
    assert "Exec=/home/alice/Apps/Pontis-1.1.0.AppImage --minimized" in updated_content

    assert mgr_moved.disable() is True
    assert mgr_moved.disable() is False


def test_autostart_manager_unsupported_environments(tmp_path: Path) -> None:
    """Flatpak sandbox and non-Linux platforms report unsupported and never write files."""
    flatpak_mgr = AutostartManager(
        autostart_dir=tmp_path / "flatpak_autostart",
        platform_name="linux",
        environ={"FLATPAK_ID": "io.github.lcazevedo.Pontis"},
    )
    assert flatpak_mgr.is_supported() is False
    assert flatpak_mgr.unsupported_reason() == "flatpak"
    assert flatpak_mgr.enable() is False
    assert not flatpak_mgr.desktop_path.exists()

    win_mgr = AutostartManager(
        autostart_dir=tmp_path / "win_autostart",
        platform_name="win32",
        environ={},
    )
    assert win_mgr.is_supported() is False
    assert win_mgr.unsupported_reason() == "unsupported_platform"
    assert win_mgr.reconcile(start_on_login=True, has_automated_profiles=True) is False


def test_app_settings_start_on_login_roundtrip(tmp_path: Path) -> None:
    """start_on_login defaults to False and persists cleanly."""
    manager = SettingsManager(tmp_path / "settings.json")
    assert manager.load().start_on_login is False

    manager.save(AppSettings(start_on_login=True))
    assert manager.load().start_on_login is True


def test_parse_gui_args() -> None:
    """Only empty argv or --minimized/--start-minimized flags trigger GUI mode."""
    assert parse_gui_args([]) == (True, False)
    assert parse_gui_args(["--minimized"]) == (True, True)
    assert parse_gui_args(["--start-minimized"]) == (True, True)
    assert parse_gui_args(["--help"]) == (False, False)
    assert parse_gui_args(["profile", "list"]) == (False, False)
    assert parse_gui_args(["--db", "/tmp/x.db", "run", "foo"]) == (False, False)


def test_preferences_dialog_start_on_login(qtbot: QtBot, tmp_path: Path) -> None:
    """PreferencesDialog loads/saves start_on_login and disables checkbox when unsupported."""
    settings_mgr = SettingsManager(tmp_path / "settings.json")
    settings_mgr.save(AppSettings(start_on_login=True))

    supported_mgr = AutostartManager(
        autostart_dir=tmp_path / "autostart",
        platform_name="linux",
        environ={},
    )
    dlg = PreferencesDialog(settings_manager=settings_mgr, autostart_manager=supported_mgr)
    qtbot.addWidget(dlg)
    assert dlg._chk_start_on_login.isEnabled()
    assert dlg._chk_start_on_login.isChecked() is True

    dlg._chk_start_on_login.setChecked(False)
    saved = dlg.apply_settings()
    assert saved.start_on_login is False
    assert settings_mgr.load().start_on_login is False
    dlg.close()

    flatpak_mgr = AutostartManager(
        autostart_dir=tmp_path / "autostart2",
        platform_name="linux",
        environ={"FLATPAK_ID": "io.github.lcazevedo.Pontis"},
    )
    dlg_unavail = PreferencesDialog(settings_manager=settings_mgr, autostart_manager=flatpak_mgr)
    qtbot.addWidget(dlg_unavail)
    assert not dlg_unavail._chk_start_on_login.isEnabled()
    dlg_unavail.close()


def test_automation_dialog_syncs_start_on_login_with_mode(qtbot: QtBot, tmp_path: Path) -> None:
    """WatchDialog disables start-on-login in Manual mode and saves global state on apply."""
    local_dir = tmp_path / "folder"
    local_dir.mkdir()
    profile = SyncProfile(
        name="SyncWork",
        side_a=Endpoint.local(str(local_dir)),
        side_b=Endpoint.cloud("gdrive", "Work"),
        id=10,
    )
    controller = BackgroundWatchController(MagicMock(spec=RunService))
    recorded: list[bool] = []

    dlg = WatchDialog(
        profile=profile,
        run_service=MagicMock(spec=RunService),
        watch_controller=controller,
        start_on_login=False,
        autostart_supported=True,
        on_start_on_login_changed=recorded.append,
    )
    qtbot.addWidget(dlg)

    try:
        assert dlg._chk_start_on_login is not None
        # Manual mode -> checkbox disabled
        assert dlg._rb_manual.isChecked()
        assert not dlg._chk_start_on_login.isEnabled()

        # Switch to Automatic -> checkbox enabled, toggle on and save
        dlg._rb_automatic.setChecked(True)
        assert dlg._chk_start_on_login.isEnabled()
        dlg._chk_start_on_login.setChecked(True)
        dlg._on_save_and_apply()
        assert recorded == [True]
    finally:
        dlg.close()
        controller.stop_all()


def test_automation_dialog_cancel_does_not_persist_start_on_login(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """Canceling the Automation dialog does not invoke the global autostart callback."""
    local_dir = tmp_path / "folder_cancel"
    local_dir.mkdir()
    profile = SyncProfile(
        name="CancelWork",
        side_a=Endpoint.local(str(local_dir)),
        side_b=Endpoint.cloud("gdrive", "Work"),
        schedule=Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=15),
        id=11,
    )
    controller = BackgroundWatchController(MagicMock(spec=RunService))
    recorded: list[bool] = []

    dlg = WatchDialog(
        profile=profile,
        run_service=MagicMock(spec=RunService),
        watch_controller=controller,
        start_on_login=False,
        autostart_supported=True,
        on_start_on_login_changed=recorded.append,
    )
    qtbot.addWidget(dlg)
    try:
        assert dlg._chk_start_on_login is not None
        assert dlg._chk_start_on_login.isEnabled()
        dlg._chk_start_on_login.setChecked(True)
        dlg.reject()
        assert recorded == []
    finally:
        dlg.close()
        controller.stop_all()


def test_main_window_autostart_reconcile_and_minimized_startup(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MainWindow reconciles .desktop entry across toggles, deletions, and AppImage updates."""
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args, **kwargs: None)

    db_path = tmp_path / "app.db"
    settings_mgr = SettingsManager(tmp_path / "settings.json")
    settings_mgr.save(AppSettings(minimize_to_tray=True, start_on_login=True))
    autostart_dir = tmp_path / "autostart"
    autostart_mgr = AutostartManager(
        autostart_dir=autostart_dir,
        platform_name="linux",
        environ={"APPIMAGE": "/opt/Pontis-1.0.0.AppImage"},
    )

    service = ProfileService(db_path=db_path)
    local_dir = tmp_path / "docs"
    local_dir.mkdir()
    profile = service.add_profile(
        SyncProfile(
            name="Docs",
            side_a=Endpoint.local(str(local_dir)),
            side_b=Endpoint.cloud("gdrive", "Docs"),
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
        autostart_manager=autostart_mgr,
    )
    qtbot.addWidget(win)

    try:
        # Startup created .desktop because start_on_login=True and Docs is automated
        assert autostart_mgr.desktop_path.is_file()
        assert "/opt/Pontis-1.0.0.AppImage --minimized" in autostart_mgr.desktop_path.read_text(
            encoding="utf-8"
        )

        # Minimized startup helper hides window to tray while keeping automation active
        assert win.can_start_minimized() is True
        win.start_minimized_to_tray()
        assert not win.isVisible()
        assert win._started_minimized is True

        # Switch profile back to Manual -> removes .desktop, but preserves start_on_login=True
        win._save_and_apply_automation(profile, Schedule(kind=ScheduleKind.MANUAL), 5.0, False)
        assert not autostart_mgr.desktop_path.exists()
        assert settings_mgr.load().start_on_login is True

        # Re-enabling automation recreates .desktop automatically
        win._save_and_apply_automation(
            profile,
            Schedule(kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="21:00"),
            5.0,
            False,
        )
        assert autostart_mgr.desktop_path.is_file()

        # Deleting the last automated profile removes .desktop
        win._watch_controller.stop_profile(profile.id)
        service.delete_profile(profile.id)
        win._reconcile_autostart()
        assert not autostart_mgr.desktop_path.exists()
    finally:
        win.quit_application()
