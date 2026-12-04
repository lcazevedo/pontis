# SPDX-License-Identifier: GPL-3.0-or-later
"""Background automation controller managing real-time Watchdog and periodic schedules."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal

from pontis.domain.models import Schedule, ScheduleKind
from pontis.i18n import tr
from pontis.services.watch_service import WatchService
from pontis.ui.sync_worker import SyncWorker

if TYPE_CHECKING:
    from pathlib import Path

    from pontis.domain.models import RunResult, SyncProfile
    from pontis.infra.rclone_adapter import AdapterOutcome
    from pontis.services.run_service import RunService

_MAX_LOG_LINES = 200
_HEARTBEAT_INTERVAL_MS = 15_000


class _ThreadBridge(QObject):
    """Thread-safe signal bridge from watchdog threads to the Qt main thread."""

    file_changed = Signal(int, str, str)
    sync_requested = Signal(int)


class BackgroundWatchController(QObject):
    """Coordinates background Watchdog observers, scheduled checks, and sync workers."""

    watching_changed = Signal()
    log_appended = Signal(int, str)
    sync_started = Signal(int, str)
    sync_finished = Signal(int, str, object)  # (profile_id, profile_name, RunResult)
    sync_error = Signal(int, str, str)  # (profile_id, profile_name, error_message)

    def __init__(
        self,
        run_service: RunService,
        watch_service: WatchService | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._run_service = run_service
        self._watch_service = watch_service if watch_service is not None else WatchService()

        self._profiles: dict[int, SyncProfile] = {}
        self._effective_schedules: dict[int, Schedule] = {}
        self._dry_run_modes: dict[int, bool] = {}
        self._workers: dict[int, SyncWorker] = {}
        self._pending_sync: set[int] = set()
        self._scheduled_next_run: dict[int, datetime] = {}
        self._logs: dict[int, list[str]] = {}

        self._bridge = _ThreadBridge(self)
        self._bridge.file_changed.connect(self._on_file_changed)
        self._bridge.sync_requested.connect(self._on_sync_requested)

        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.setInterval(_HEARTBEAT_INTERVAL_MS)
        self._heartbeat_timer.timeout.connect(self._on_heartbeat_tick)

    @property
    def watch_service(self) -> WatchService:
        """Return the underlying WatchService instance."""
        return self._watch_service

    @staticmethod
    def _profile_key(profile: SyncProfile) -> int:
        return profile.id if profile.id is not None else hash(profile.name)

    def _append_log(self, profile_id: int, text: str) -> None:
        now = datetime.now().strftime("%H:%M:%S")
        line = f"[{now}] {text}"
        buf = self._logs.setdefault(profile_id, [])
        buf.append(line)
        if len(buf) > _MAX_LOG_LINES:
            del buf[: len(buf) - _MAX_LOG_LINES]
        self.log_appended.emit(profile_id, line)

    def _start_local_observer(
        self,
        profile: SyncProfile,
        debounce_seconds: float | None = None,
    ) -> list[Path]:
        pid = self._profile_key(profile)
        effective_debounce = (
            debounce_seconds
            if debounce_seconds is not None
            else profile.options.watch_debounce_seconds
        )

        def _emit_change(etype: str, path: str) -> None:
            self._bridge.file_changed.emit(pid, etype, path)

        def _emit_sync(_profile: SyncProfile) -> None:
            self._bridge.sync_requested.emit(pid)

        return self._watch_service.start_watching(
            profile,
            debounce_seconds=effective_debounce,
            on_change=_emit_change,
            on_sync_triggered=_emit_sync,
        )

    def _sync_heartbeat_timer(self) -> None:
        if self._scheduled_next_run:
            if not self._heartbeat_timer.isActive():
                self._heartbeat_timer.start()
        elif self._heartbeat_timer.isActive():
            self._heartbeat_timer.stop()

    def _stop_internal(self, profile_id: int) -> bool:
        was_watching = self._watch_service.stop_watching(profile_id)
        was_scheduled = self._scheduled_next_run.pop(profile_id, None) is not None
        self._profiles.pop(profile_id, None)
        self._effective_schedules.pop(profile_id, None)
        self._dry_run_modes.pop(profile_id, None)
        self._pending_sync.discard(profile_id)
        self._sync_heartbeat_timer()
        return was_watching or was_scheduled

    def start_profile(
        self,
        profile: SyncProfile,
        debounce_seconds: float | None = None,
        dry_run: bool = False,
    ) -> list[Path]:
        """Start observing local folders for ``profile`` (direct Watchdog start)."""
        pid = self._profile_key(profile)
        self._stop_internal(pid)
        folders = self._start_local_observer(profile, debounce_seconds=debounce_seconds)
        self._profiles[pid] = profile
        self._effective_schedules[pid] = (
            profile.schedule
            if profile.schedule.is_automated()
            else Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=None)
        )
        self._dry_run_modes[pid] = dry_run

        folder_names = ", ".join(f.name for f in folders)
        self._append_log(pid, tr("ui.dialog.watch.started_log", folders=folder_names))
        self.watching_changed.emit()
        return folders

    def apply_automation(
        self,
        profile: SyncProfile,
        *,
        dry_run: bool = False,
    ) -> None:
        """Apply unified automation (real-time Watchdog and/or periodic schedule)."""
        pid = self._profile_key(profile)
        was_active = self._stop_internal(pid)

        schedule = profile.schedule
        if schedule.kind is ScheduleKind.MANUAL and profile.options.watch_enabled:
            # Backwards compatibility for profiles created before unified Automation
            schedule = Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=None)

        if schedule.kind is ScheduleKind.MANUAL:
            if was_active:
                self._append_log(pid, tr("ui.dialog.watch.stopped_log"))
                self.watching_changed.emit()
            return

        started_anything = False
        self._profiles[pid] = profile
        self._effective_schedules[pid] = schedule
        self._dry_run_modes[pid] = dry_run

        if (
            schedule.uses_watchdog()
            and WatchService.supports_local_watch(profile)
            and WatchService.get_watchable_paths(profile)
        ):
            folders = self._start_local_observer(profile)
            folder_names = ", ".join(f.name for f in folders)
            self._append_log(pid, tr("ui.dialog.watch.started_log", folders=folder_names))
            started_anything = True

        if schedule.uses_periodic_timer():
            now = datetime.now().astimezone()
            nxt = schedule.next_run_after(now)
            if nxt is not None:
                self._scheduled_next_run[pid] = nxt
                self._sync_heartbeat_timer()
                self._append_log(
                    pid,
                    tr("ui.dialog.automation.schedule_started", time=nxt.strftime("%H:%M")),
                )
                started_anything = True

        if not started_anything:
            self._profiles.pop(pid, None)
            self._effective_schedules.pop(pid, None)
            self._dry_run_modes.pop(pid, None)
            if was_active:
                self.watching_changed.emit()
            return

        self.watching_changed.emit()

    def stop_profile(self, profile_id: int) -> bool:
        """Stop all automation (Watchdog and scheduled timer) for ``profile_id``."""
        stopped = self._stop_internal(profile_id)
        if stopped:
            self._append_log(profile_id, tr("ui.dialog.watch.stopped_log"))
            self.watching_changed.emit()
        return stopped

    def stop_automation(self, profile_id: int) -> bool:
        """Alias for :meth:`stop_profile`."""
        return self.stop_profile(profile_id)

    def is_watching(self, profile_id: int) -> bool:
        """Return True if ``profile_id`` has an active filesystem Watchdog observer."""
        return self._watch_service.is_watching(profile_id)

    def is_scheduled(self, profile_id: int) -> bool:
        """Return True if ``profile_id`` has an active periodic schedule timer."""
        return profile_id in self._scheduled_next_run

    def is_automated(self, profile_id: int) -> bool:
        """Return True if ``profile_id`` has Watchdog or periodic schedule active."""
        return self.is_watching(profile_id) or self.is_scheduled(profile_id)

    def next_run_time(self, profile_id: int) -> datetime | None:
        """Return the next scheduled check timestamp for ``profile_id``, if any."""
        return self._scheduled_next_run.get(profile_id)

    def effective_schedule(self, profile_id: int) -> Schedule | None:
        """Return the active effective schedule for ``profile_id``, if automated."""
        return self._effective_schedules.get(profile_id)

    def is_syncing(self, profile_id: int) -> bool:
        """Return True if ``profile_id`` has a background sync worker running."""
        worker = self._workers.get(profile_id)
        return worker is not None and worker.isRunning()

    def is_any_syncing(self) -> bool:
        """Return True if any automated profile is currently syncing."""
        return any(w.isRunning() for w in self._workers.values())

    def active_profiles(self) -> list[SyncProfile]:
        """Return currently automated profiles ordered by name."""
        active_ids = set(self._watch_service.active_keys()) | set(self._scheduled_next_run.keys())
        profiles = [p for pid, p in self._profiles.items() if pid in active_ids]
        return sorted(profiles, key=lambda p: p.name.casefold())

    def active_count(self) -> int:
        """Return the number of actively automated profiles."""
        active_ids = set(self._watch_service.active_keys()) | set(self._scheduled_next_run.keys())
        return len(active_ids)

    def get_logs(self, profile_id: int) -> list[str]:
        """Return stored log lines for ``profile_id``."""
        return list(self._logs.get(profile_id, ()))

    def clear_logs(self, profile_id: int) -> None:
        """Clear stored log lines for ``profile_id``."""
        self._logs.pop(profile_id, None)

    def notify_external_sync_started(self, profile_id: int) -> None:
        """Suppress watchdog events while a manual sync runs for ``profile_id``."""
        self._watch_service.notify_sync_started(profile_id)

    def notify_external_sync_finished(self, profile_id: int) -> None:
        """Start post-sync cooldown after a manual sync finishes for ``profile_id``."""
        self._watch_service.notify_sync_finished(profile_id)

    def _on_heartbeat_tick(self) -> None:
        """Check scheduled profiles and trigger sync when due."""
        now = datetime.now().astimezone()
        for pid, next_dt in list(self._scheduled_next_run.items()):
            if now < next_dt:
                continue
            schedule = self._effective_schedules.get(pid)
            if schedule is None:
                continue
            next_after = schedule.next_run_after(now)
            if next_after is not None:
                self._scheduled_next_run[pid] = next_after
            self._append_log(pid, tr("ui.dialog.automation.schedule_triggered"))
            self._trigger_sync(pid)

    def _on_file_changed(self, profile_id: int, event_type: str, path: str) -> None:
        if not self.is_watching(profile_id):
            return
        self._append_log(
            profile_id, tr("ui.dialog.watch.change_detected", type=event_type, path=path)
        )

    def _on_sync_requested(self, profile_id: int) -> None:
        if not self.is_automated(profile_id):
            return
        self._trigger_sync(profile_id)

    def _trigger_sync(self, profile_id: int) -> None:
        if not self.is_automated(profile_id):
            return
        profile = self._profiles.get(profile_id)
        if profile is None:
            return

        existing = self._workers.get(profile_id)
        if existing is not None and existing.isRunning():
            self._pending_sync.add(profile_id)
            self._append_log(profile_id, tr("ui.dialog.watch.sync_queued_busy"))
            return

        is_dry = self._dry_run_modes.get(profile_id, False)
        self._append_log(
            profile_id,
            tr("ui.dialog.watch.sync_starting", mode="(dry-run)" if is_dry else ""),
        )
        self._watch_service.notify_sync_started(profile_id)

        worker = SyncWorker(
            profile=profile,
            run_service=self._run_service,
            dry_run=is_dry,
            parent=self,
        )
        self._workers[profile_id] = worker
        worker.finished_signal.connect(self._handle_worker_finished)
        worker.error_signal.connect(self._handle_worker_error)
        self.sync_started.emit(profile_id, profile.name)
        worker.start()

    def _profile_id_for_sender(self) -> int | None:
        sender = self.sender()
        for pid, worker in self._workers.items():
            if worker is sender:
                return pid
        return None

    def _handle_worker_finished(
        self,
        result: RunResult,
        outcome: AdapterOutcome | None,
    ) -> None:
        pid = self._profile_id_for_sender()
        if pid is not None:
            self._on_worker_finished(pid, result, outcome)

    def _handle_worker_error(self, err_msg: str) -> None:
        pid = self._profile_id_for_sender()
        if pid is not None:
            self._on_worker_error(pid, err_msg)

    def _on_worker_finished(
        self,
        profile_id: int,
        result: RunResult,
        _outcome: AdapterOutcome | None,
    ) -> None:
        self._watch_service.notify_sync_finished(profile_id)
        self._workers.pop(profile_id, None)
        profile = self._profiles.get(profile_id)
        profile_name = profile.name if profile is not None else str(profile_id)

        status = result.status.value if result else "finished"
        self._append_log(
            profile_id,
            tr(
                "ui.dialog.watch.sync_finished",
                status=status,
                transferred=result.files_transferred if result else 0,
                deleted=result.files_deleted if result else 0,
            ),
        )
        self.sync_finished.emit(profile_id, profile_name, result)

        if profile_id in self._pending_sync and self.is_automated(profile_id):
            self._pending_sync.discard(profile_id)
            self._trigger_sync(profile_id)

    def _on_worker_error(self, profile_id: int, err_msg: str) -> None:
        self._watch_service.notify_sync_finished(profile_id)
        self._workers.pop(profile_id, None)
        profile = self._profiles.get(profile_id)
        profile_name = profile.name if profile is not None else str(profile_id)

        self._append_log(profile_id, tr("ui.dialog.watch.sync_error", error=err_msg))
        self.sync_error.emit(profile_id, profile_name, err_msg)

        if profile_id in self._pending_sync and self.is_automated(profile_id):
            self._pending_sync.discard(profile_id)
            self._trigger_sync(profile_id)

    def stop_all(self) -> None:
        """Stop all active watchers, scheduled timers, and background workers."""
        had_any = self.active_count() > 0
        self._heartbeat_timer.stop()
        self._scheduled_next_run.clear()
        self._watch_service.stop_all()
        self._profiles.clear()
        self._effective_schedules.clear()
        self._dry_run_modes.clear()
        self._pending_sync.clear()

        for worker in list(self._workers.values()):
            if worker.isRunning():
                worker.cancel()
                worker.wait(2000)
        self._workers.clear()

        if had_any:
            self.watching_changed.emit()
