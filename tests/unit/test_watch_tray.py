# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and UI tests for Watchdog tray mode, virgin-profile guard, and sync cooldown."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QSystemTrayIcon

from pontis.domain.models import (
    Endpoint,
    RunResult,
    RunStatus,
    Schedule,
    ScheduleKind,
    SyncDirection,
    SyncOptions,
    SyncProfile,
)
from pontis.i18n import set_language, tr
from pontis.infra.repositories import RunRepository
from pontis.infra.settings import AppSettings, SettingsManager
from pontis.services.profile_service import ProfileService
from pontis.services.remote_service import RemoteService
from pontis.services.run_service import RunService
from pontis.services.watch_service import ProfileWatchHandler, WatchService
from pontis.ui.background_watch import BackgroundWatchController
from pontis.ui.icons import get_app_icon
from pontis.ui.main_window import MainWindow
from pontis.ui.preferences_dialog import PreferencesDialog
from pontis.ui.watch_dialog import WatchDialog

if TYPE_CHECKING:
    from pathlib import Path

    from pytestqt.qtbot import QtBot

os.environ["QT_QPA_PLATFORM"] = "offscreen"


@dataclass
class _DummyEvent:
    event_type: str
    src_path: str
    is_directory: bool = False


def test_sync_options_watch_fields_roundtrip() -> None:
    """SyncOptions persists watch_enabled and watch_debounce_seconds with backwards defaults."""
    defaults = SyncOptions.from_dict({})
    assert defaults.watch_enabled is False
    assert defaults.watch_debounce_seconds == 5.0

    opts = SyncOptions(watch_enabled=True, watch_debounce_seconds=12.5)
    data = opts.to_dict()
    assert data["watch_enabled"] is True
    assert data["watch_debounce_seconds"] == 12.5

    restored = SyncOptions.from_dict(data)
    assert restored.watch_enabled is True
    assert restored.watch_debounce_seconds == 12.5

    with pytest.raises(ValueError, match="watch_debounce_seconds"):
        SyncOptions(watch_debounce_seconds=0.1)


def test_app_settings_tray_fields_roundtrip(tmp_path: Path) -> None:
    """AppSettings persists minimize_to_tray and tray_notifications."""
    manager = SettingsManager(tmp_path / "settings.json")
    loaded_defaults = manager.load()
    assert loaded_defaults.minimize_to_tray is True
    assert loaded_defaults.tray_notifications is True

    manager.save(AppSettings(minimize_to_tray=False, tray_notifications=False))
    reloaded = manager.load()
    assert reloaded.minimize_to_tray is False
    assert reloaded.tray_notifications is False


def test_watch_handler_suppresses_events_during_sync_and_cooldown(tmp_path: Path) -> None:
    """Events generated while syncing or during cooldown do not trigger a redundant sync."""
    base_dir = tmp_path / "watched"
    base_dir.mkdir()
    profile = SyncProfile(
        name="CooldownTest",
        side_a=Endpoint.local(str(base_dir)),
        side_b=Endpoint.cloud("remote", "folder"),
        id=1,
    )

    changes: list[tuple[str, str]] = []
    syncs: list[SyncProfile] = []

    handler = ProfileWatchHandler(
        profile=profile,
        base_dir=base_dir,
        debounce_seconds=0.05,
        cooldown_seconds=0.15,
        on_change=lambda etype, path: changes.append((etype, path)),
        on_sync_triggered=lambda p: syncs.append(p),
    )

    try:
        # 1. Partial temporary rclone downloads are always ignored
        handler.dispatch(_DummyEvent("created", str(base_dir / "file.partial")))
        assert len(changes) == 0

        # 2. While sync is in progress, local writes (e.g. cloud download) are suppressed
        handler.begin_sync()
        handler.dispatch(_DummyEvent("created", str(base_dir / "downloaded_from_cloud.txt")))
        assert len(changes) == 0

        # 3. Immediately after sync ends, cooldown still suppresses residual inotify events
        handler.end_sync()
        handler.dispatch(_DummyEvent("modified", str(base_dir / "downloaded_from_cloud.txt")))
        assert len(changes) == 0

        time.sleep(0.08)
        assert len(syncs) == 0

        # 4. After cooldown expires, new real user edits trigger normally
        time.sleep(0.12)
        handler.dispatch(_DummyEvent("modified", str(base_dir / "user_edit.txt")))
        assert len(changes) == 1

        time.sleep(0.1)
        assert len(syncs) == 1
    finally:
        handler.stop()


def test_watch_service_notify_sync_lifecycle(tmp_path: Path) -> None:
    """WatchService.notify_sync_started/finished delegates suppression to active handlers."""
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    profile = SyncProfile(
        name="ServiceSuppress",
        side_a=Endpoint.local(str(local_dir)),
        side_b=Endpoint.cloud("rem", "path"),
        id=77,
    )

    service = WatchService()
    events: list[str] = []
    try:
        service.start_watching(
            profile,
            debounce_seconds=0.5,
            cooldown_seconds=2.0,
            on_change=lambda _t, p: events.append(p),
        )
        assert service.active_keys() == [77]

        service.notify_sync_started(77)
        for h in service._handlers[77]:
            h.dispatch(_DummyEvent("modified", str(local_dir / "during.txt")))
        assert events == []

        service.notify_sync_finished(77, cooldown_seconds=0.5)
        for h in service._handlers[77]:
            h.dispatch(_DummyEvent("modified", str(local_dir / "cooldown.txt")))
        assert events == []
    finally:
        service.stop_all()


def test_preferences_watchdog_tab_and_limitations(qtbot: QtBot, tmp_path: Path) -> None:
    """PreferencesDialog includes the Watchdog & Tray tab, limitations text, and saves toggles."""
    set_language("pt_BR")
    try:
        manager = SettingsManager(tmp_path / "settings.json")
        dialog = PreferencesDialog(settings_manager=manager)
        qtbot.addWidget(dialog)

        tab_titles = [dialog._tabs.tabText(i) for i in range(dialog._tabs.count())]
        assert tr("ui.dialog.preferences.tab_watchdog") in tab_titles
        assert "nuvem" in dialog._lbl_watchdog_limitations.text().lower()

        dialog._chk_minimize_to_tray.setChecked(False)
        dialog._chk_tray_notifications.setChecked(False)
        dialog.apply_settings()

        saved = manager.load()
        assert saved.minimize_to_tray is False
        assert saved.tray_notifications is False
    finally:
        set_language(None)


def test_app_icon_renders_without_qtsvg(qtbot: QtBot) -> None:
    """get_app_icon renders valid non-null icons with QPainter across badge variants."""
    for badge in (None, "watching", "syncing"):
        icon = get_app_icon(badge)
        assert not icon.isNull()
        assert not icon.pixmap(32, 32).isNull()


def test_main_window_tray_close_behavior(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing hides to tray only when watching and minimize_to_tray=True; quit exits fully."""
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args, **kwargs: None)

    db_path = tmp_path / "tray.db"
    settings_mgr = SettingsManager(tmp_path / "settings.json")
    settings_mgr.save(AppSettings(minimize_to_tray=True, tray_notifications=True))

    service = ProfileService(db_path=db_path)
    watch_dir = tmp_path / "watched_folder"
    watch_dir.mkdir()
    profile = service.add_profile(
        SyncProfile(
            name="TrayProfile",
            side_a=Endpoint.local(str(watch_dir)),
            side_b=Endpoint.cloud("gdrive", "PontisTest"),
        )
    )
    assert profile.id is not None
    RunRepository(service.connection).add(
        RunResult(profile_id=profile.id, status=RunStatus.SUCCESS, dry_run=False)
    )

    remote_service = MagicMock(spec=RemoteService)
    run_service = MagicMock(spec=RunService)

    win = MainWindow(
        service=service,
        remote_service=remote_service,
        run_service=run_service,
        db_path=db_path,
        settings_manager=settings_mgr,
    )
    qtbot.addWidget(win)
    win.show()

    # 1. With no active watcher, closing exits normally (does NOT minimize to tray)
    assert win._watch_controller.active_count() == 0
    assert win._should_minimize_to_tray() is False

    # 2. Start watching: closing hides window to tray and keeps watcher active
    win._watch_controller.start_profile(profile, debounce_seconds=2.0)
    assert win._watch_controller.active_count() == 1
    assert win._should_minimize_to_tray() is True

    win.close()
    assert not win.isVisible()
    assert win._watch_controller.is_watching(profile.id)

    # 3. Restore and explicitly quit: stops all watchers and closes window
    win._restore_from_tray()
    assert win.isVisible()

    win.quit_application()
    assert not win.isVisible()
    assert win._watch_controller.active_count() == 0


def test_main_window_close_exits_when_no_profiles_watched(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When no profile has watchdog active, clicking close exits immediately even with tray on."""
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)

    db_path = tmp_path / "no_watch.db"
    settings_mgr = SettingsManager(tmp_path / "settings.json")
    settings_mgr.save(AppSettings(minimize_to_tray=True))

    win = MainWindow(
        db_path=db_path,
        remote_service=MagicMock(spec=RemoteService),
        run_service=MagicMock(spec=RunService),
        settings_manager=settings_mgr,
    )
    qtbot.addWidget(win)
    win.show()

    closed = win.close()
    assert closed is True
    assert not win.isVisible()


def test_main_window_restores_only_initialized_persistent_watchers(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """On startup, watch_enabled=True only starts profiles with a completed real sync."""
    db_path = tmp_path / "restore.db"
    service = ProfileService(db_path=db_path)

    dir_ready = tmp_path / "ready"
    dir_ready.mkdir()
    dir_virgin = tmp_path / "virgin"
    dir_virgin.mkdir()

    p_ready = service.add_profile(
        SyncProfile(
            name="ReadyAutoWatch",
            side_a=Endpoint.local(str(dir_ready)),
            side_b=Endpoint.cloud("gdrive", "A"),
            options=SyncOptions(watch_enabled=True, watch_debounce_seconds=3.0),
        )
    )
    p_virgin = service.add_profile(
        SyncProfile(
            name="VirginAutoWatch",
            side_a=Endpoint.local(str(dir_virgin)),
            side_b=Endpoint.cloud("gdrive", "B"),
            options=SyncOptions(watch_enabled=True, watch_debounce_seconds=3.0),
        )
    )
    assert p_ready.id is not None and p_virgin.id is not None

    RunRepository(service.connection).add(
        RunResult(profile_id=p_ready.id, status=RunStatus.SUCCESS, dry_run=False)
    )

    win = MainWindow(
        service=service,
        remote_service=MagicMock(spec=RemoteService),
        run_service=MagicMock(spec=RunService),
        db_path=db_path,
    )
    qtbot.addWidget(win)

    try:
        assert win._watch_controller.is_watching(p_ready.id)
        assert not win._watch_controller.is_watching(p_virgin.id)
    finally:
        win.quit_application()


def test_watch_dialog_persists_background_watch(qtbot: QtBot, tmp_path: Path) -> None:
    """Unified Automation WatchDialog starts background automation and persists settings."""
    local_dir = tmp_path / "bg_dialog"
    local_dir.mkdir()

    profile = SyncProfile(
        name="BgProfile",
        side_a=Endpoint.local(str(local_dir)),
        side_b=Endpoint.cloud("gdrive", "Folder"),
        id=21,
    )
    controller = BackgroundWatchController(MagicMock(spec=RunService))
    persisted: list[tuple[Schedule, float, bool]] = []

    def _on_save(_p: SyncProfile, sched: Schedule, debounce: float, dry: bool) -> None:
        persisted.append((sched, debounce, dry))
        _p.schedule = sched
        controller.apply_automation(_p, dry_run=dry)

    dialog = WatchDialog(
        profile=profile,
        run_service=MagicMock(spec=RunService),
        watch_controller=controller,
        on_save_automation=_on_save,
    )
    qtbot.addWidget(dialog)
    dialog.show()

    try:
        assert not dialog._advanced_panel.isVisible()
        dialog._btn_advanced_toggle.click()
        assert dialog._advanced_panel.isVisible()

        dialog._rb_automatic.setChecked(True)
        idx = dialog._combo_cloud_interval.findData(15)
        dialog._combo_cloud_interval.setCurrentIndex(idx)
        dialog._debounce_spin.setValue(4.0)
        dialog._btn_save_apply.click()

        assert controller.is_watching(21)
        assert controller.is_scheduled(21)
        assert persisted[-1][0] == Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=15)
        assert persisted[-1][1] == 4.0
    finally:
        controller.stop_all()


def test_schedule_roundtrip_and_validation() -> None:
    """Schedule serializes, deserializes backwards-compatibly, and validates inputs."""
    assert Schedule.from_dict({}) == Schedule(kind=ScheduleKind.MANUAL)

    sched = Schedule(
        kind=ScheduleKind.SCHEDULED,
        frequency="weekly",
        time_of_day="08:30",
        weekdays=(4, 0, 4),
    )
    assert sched.weekdays == (0, 4)
    assert sched.is_automated() is True
    assert sched.uses_watchdog() is False
    assert sched.uses_periodic_timer() is True

    restored = Schedule.from_dict(sched.to_dict())
    assert restored == sched

    with pytest.raises(ValueError, match="interval_minutes"):
        Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=0)
    with pytest.raises(ValueError, match="time_of_day"):
        Schedule(kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="25:99")
    with pytest.raises(ValueError, match="Weekly"):
        Schedule(kind=ScheduleKind.SCHEDULED, frequency="weekly", weekdays=())


def test_schedule_next_run_after() -> None:
    """next_run_after calculates accurate timestamps for automatic, daily, and weekly modes."""
    now = datetime(2026, 12, 3, 10, 0, 0).astimezone()  # Thursday (weekday=3)

    assert Schedule(kind=ScheduleKind.MANUAL).next_run_after(now) is None
    assert Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=None).next_run_after(now) is None

    auto_15 = Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=15)
    assert auto_15.next_run_after(now) == now + timedelta(minutes=15)

    daily_later = Schedule(kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="22:00")
    assert daily_later.next_run_after(now) == now.replace(hour=22, minute=0)

    daily_passed = Schedule(kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="09:00")
    assert daily_passed.next_run_after(now) == (now + timedelta(days=1)).replace(hour=9, minute=0)

    weekly_today = Schedule(
        kind=ScheduleKind.SCHEDULED, frequency="weekly", time_of_day="14:30", weekdays=(3,)
    )
    assert weekly_today.next_run_after(now) == now.replace(hour=14, minute=30)

    weekly_next = Schedule(
        kind=ScheduleKind.SCHEDULED, frequency="weekly", time_of_day="08:00", weekdays=(3,)
    )
    assert weekly_next.next_run_after(now) == (now + timedelta(days=7)).replace(hour=8, minute=0)


def test_watch_service_supports_local_watch_directions(tmp_path: Path) -> None:
    """supports_local_watch respects sync direction when deciding if local changes apply."""
    local = tmp_path / "dir"
    local.mkdir()

    bi = SyncProfile("bi", Endpoint.local(str(local)), Endpoint.cloud("g", "f"))
    assert WatchService.supports_local_watch(bi) is True

    up = SyncProfile(
        "up",
        Endpoint.local(str(local)),
        Endpoint.cloud("g", "f"),
        options=SyncOptions(direction=SyncDirection.A_TO_B),
    )
    assert WatchService.supports_local_watch(up) is True

    down = SyncProfile(
        "down",
        Endpoint.local(str(local)),
        Endpoint.cloud("g", "f"),
        options=SyncOptions(direction=SyncDirection.B_TO_A),
    )
    assert WatchService.supports_local_watch(down) is False

    down_rev = SyncProfile(
        "down_rev",
        Endpoint.cloud("g", "f"),
        Endpoint.local(str(local)),
        options=SyncOptions(direction=SyncDirection.B_TO_A),
    )
    assert WatchService.supports_local_watch(down_rev) is True


def test_controller_apply_automation_modes_and_heartbeat(qtbot: QtBot, tmp_path: Path) -> None:
    """apply_automation toggles Watchdog and periodic schedules cleanly and runs due jobs."""
    local_dir = tmp_path / "auto"
    local_dir.mkdir()

    run_service = MagicMock(spec=RunService)
    run_service.last_outcome = None
    run_service.run.return_value = RunResult(
        profile_id=50,
        status=RunStatus.SUCCESS,
        files_transferred=1,
        files_deleted=0,
    )
    controller = BackgroundWatchController(run_service)

    try:
        # 1. Automatic (local + 15 min cloud check)
        profile = SyncProfile(
            name="AutoFull",
            side_a=Endpoint.local(str(local_dir)),
            side_b=Endpoint.cloud("gdrive", "A"),
            schedule=Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=15),
            id=50,
        )
        controller.apply_automation(profile)
        assert controller.is_watching(50)
        assert controller.is_scheduled(50)
        assert controller.is_automated(50)
        assert controller.next_run_time(50) is not None

        # 2. Automatic (local only)
        profile.schedule = Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=None)
        controller.apply_automation(profile)
        assert controller.is_watching(50)
        assert not controller.is_scheduled(50)
        assert controller.next_run_time(50) is None

        # 3. Scheduled only (daily 22:00) -> no watchdog, only timer
        profile.schedule = Schedule(
            kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="22:00"
        )
        controller.apply_automation(profile)
        assert not controller.is_watching(50)
        assert controller.is_scheduled(50)
        assert controller.is_automated(50)
        assert controller.active_count() == 1

        # Simulate due timestamp and trigger heartbeat tick
        controller._scheduled_next_run[50] = datetime.now().astimezone() - timedelta(seconds=5)
        with qtbot.waitSignal(controller.sync_finished, timeout=3000):
            controller._on_heartbeat_tick()
        assert run_service.run.called

        # 4. Manual stops everything
        profile.schedule = Schedule(kind=ScheduleKind.MANUAL)
        controller.apply_automation(profile)
        assert not controller.is_automated(50)
        assert controller.active_count() == 0
    finally:
        controller.stop_all()


def test_automation_dialog_disables_automatic_for_cloud_to_local(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """Cloud-to-local profiles cannot pick real-time local watch and use scheduled instead."""
    local_dir = tmp_path / "down_only"
    local_dir.mkdir()

    profile = SyncProfile(
        name="CloudDown",
        side_a=Endpoint.cloud("gdrive", "Inbox"),
        side_b=Endpoint.local(str(local_dir)),
        options=SyncOptions(direction=SyncDirection.A_TO_B),
        id=33,
    )
    controller = BackgroundWatchController(MagicMock(spec=RunService))
    dialog = WatchDialog(
        profile=profile,
        run_service=MagicMock(spec=RunService),
        watch_controller=controller,
    )
    qtbot.addWidget(dialog)
    dialog.show()

    try:
        assert not dialog._rb_automatic.isEnabled()
        assert dialog._lbl_auto_unavailable.isVisible()

        dialog._rb_scheduled.setChecked(True)
        freq_idx = dialog._combo_frequency.findData("daily")
        dialog._combo_frequency.setCurrentIndex(freq_idx)
        dialog._time_edit.setTime(QTime(19, 45))

        built = dialog.build_schedule()
        assert built == Schedule(
            kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="19:45"
        )
    finally:
        dialog.close()
        controller.stop_all()


def test_main_window_tray_minimizes_when_only_scheduled_active(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing hides to tray when a scheduled-only profile is active, and exits when Manual."""
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args, **kwargs: None)

    db_path = tmp_path / "sched_tray.db"
    settings_mgr = SettingsManager(tmp_path / "settings.json")
    settings_mgr.save(AppSettings(minimize_to_tray=True, tray_notifications=False))

    service = ProfileService(db_path=db_path)
    local_dir = tmp_path / "sched_folder"
    local_dir.mkdir()
    profile = service.add_profile(
        SyncProfile(
            name="NightlyBackup",
            side_a=Endpoint.local(str(local_dir)),
            side_b=Endpoint.cloud("gdrive", "Backup"),
            schedule=Schedule(kind=ScheduleKind.SCHEDULED, frequency="daily", time_of_day="23:00"),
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
    win.show()

    try:
        # Restored automatically on startup as scheduled-only (no watchdog, but active)
        assert not win._watch_controller.is_watching(profile.id)
        assert win._watch_controller.is_scheduled(profile.id)
        assert win._watch_controller.active_count() == 1
        assert win._should_minimize_to_tray() is True

        # Closing minimizes to tray
        win.close()
        assert not win.isVisible()
        assert win._watch_controller.is_scheduled(profile.id)

        # Switch back to Manual -> closing exits normally
        win._restore_from_tray()
        win._save_and_apply_automation(profile, Schedule(kind=ScheduleKind.MANUAL), 5.0, False)
        assert win._watch_controller.active_count() == 0
        assert win._should_minimize_to_tray() is False

        closed = win.close()
        assert closed is True
        assert not win.isVisible()
    finally:
        win.quit_application()
