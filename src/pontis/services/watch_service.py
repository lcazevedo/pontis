# SPDX-License-Identifier: GPL-3.0-or-later
"""Real-time file system observation using watchdog with debounce.

Allows monitoring a sync profile's local folders for changes and triggering
synchronization automatically after a configurable debounce period.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pontis.domain.models import Endpoint, EndpointKind, SyncDirection, SyncProfile

logger = logging.getLogger(__name__)

# Patterns always ignored regardless of profile configuration
_IGNORED_SYSTEM_PATTERNS = (
    ".git/*",
    "*/.git/*",
    ".rclone-bisync*",
    "*/.rclone-bisync*",
    "*.swp",
    "*.tmp",
    "*.partial",
    "*~",
    "RCLONE_TEST",
    "*/RCLONE_TEST",
)


class WatchdogUnavailableError(Exception):
    """Raised when watchdog is not installed in the environment."""


class ProfileWatchError(Exception):
    """Raised when a profile cannot be watched (e.g. no local endpoints)."""


class ProfileWatchHandler:
    """Internal file system event handler that applies filters and debounce."""

    def __init__(
        self,
        profile: SyncProfile,
        base_dir: Path,
        debounce_seconds: float = 5.0,
        cooldown_seconds: float = 2.0,
        on_change: Callable[[str, str], None] | None = None,
        on_sync_triggered: Callable[[SyncProfile], None] | None = None,
    ) -> None:
        self.profile = profile
        self.base_dir = base_dir.resolve()
        self.debounce_seconds = max(0.01, debounce_seconds)
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self.on_change = on_change
        self.on_sync_triggered = on_sync_triggered

        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._is_syncing = False
        self._sync_in_progress = False
        self._suppress_until = 0.0
        self._pending_sync_after_finish = False
        self._stopped = False

    def begin_sync(self) -> None:
        """Suppress filesystem events while a sync execution is running."""
        with self._lock:
            self._sync_in_progress = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def end_sync(self, cooldown_seconds: float | None = None) -> None:
        """Keep events suppressed for a short cooldown after sync finishes.

        Prevents local files downloaded by rclone from triggering a redundant
        follow-up sync pass.
        """
        cd = self.cooldown_seconds if cooldown_seconds is None else max(0.0, cooldown_seconds)
        with self._lock:
            self._sync_in_progress = False
            self._suppress_until = time.monotonic() + cd

    def _should_ignore(self, path_str: str) -> bool:
        """Check whether a modified path matches internal or profile exclude patterns."""
        try:
            rel = os.path.relpath(path_str, self.base_dir)
        except ValueError:
            rel = path_str

        # Normalize path separators
        norm_rel = rel.replace("\\", "/")

        for pat in _IGNORED_SYSTEM_PATTERNS:
            if fnmatch.fnmatch(norm_rel, pat) or fnmatch.fnmatch(os.path.basename(path_str), pat):
                return True

        for pat in self.profile.options.excludes:
            clean_pat = pat.strip()
            if not clean_pat:
                continue
            if fnmatch.fnmatch(norm_rel, clean_pat) or fnmatch.fnmatch(
                os.path.basename(path_str), clean_pat
            ):
                return True
        return False

    def dispatch(self, event: Any) -> None:
        """Process a watchdog file system event."""
        with self._lock:
            if self._stopped or self._sync_in_progress or time.monotonic() < self._suppress_until:
                return

        is_directory = getattr(event, "is_directory", False)
        if is_directory:
            return

        src_path = str(getattr(event, "src_path", ""))
        event_type = str(getattr(event, "event_type", "modified"))

        if not src_path or self._should_ignore(src_path):
            return

        if self.on_change:
            try:
                self.on_change(event_type, src_path)
            except Exception as err:
                logger.warning("Error in on_change callback: %s", err)

        self._schedule_sync()

    def _schedule_sync(self) -> None:
        """Reset or schedule the debounce timer."""
        with self._lock:
            if self._stopped:
                return
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_seconds, self._fire_sync)
            self._timer.daemon = True
            self._timer.start()

    def _fire_sync(self) -> None:
        """Debounce timer expired: trigger synchronization."""
        with self._lock:
            if self._stopped:
                return
            if self._is_syncing:
                self._pending_sync_after_finish = True
                return
            self._is_syncing = True

        try:
            if self.on_sync_triggered:
                self.on_sync_triggered(self.profile)
        finally:
            with self._lock:
                self._is_syncing = False
                has_pending = self._pending_sync_after_finish
                self._pending_sync_after_finish = False

            if has_pending and not self._stopped:
                self._schedule_sync()

    def stop(self) -> None:
        """Cancel any pending debounce timer and mark handler as stopped."""
        with self._lock:
            self._stopped = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None


class WatchService:
    """Manages filesystem watchers for sync profiles."""

    def __init__(self) -> None:
        self._observers: dict[int, Any] = {}
        self._handlers: dict[int, list[ProfileWatchHandler]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _source_endpoints(profile: SyncProfile) -> tuple[Endpoint, ...]:
        """Return endpoints whose local changes can be pushed by this profile."""
        direction = profile.options.direction
        if direction is SyncDirection.A_TO_B:
            return (profile.side_a,)
        if direction is SyncDirection.B_TO_A:
            return (profile.side_b,)
        return (profile.side_a, profile.side_b)

    @classmethod
    def supports_local_watch(cls, profile: SyncProfile) -> bool:
        """Return True if at least one source endpoint is a local directory."""
        return any(side.kind == EndpointKind.LOCAL for side in cls._source_endpoints(profile))

    @classmethod
    def get_watchable_paths(cls, profile: SyncProfile) -> list[Path]:
        """Return existing local folder paths relevant for change observation."""
        paths: list[Path] = []
        for side in cls._source_endpoints(profile):
            if side.kind == EndpointKind.LOCAL and side.path:
                p = Path(side.path).expanduser().resolve()
                if p.is_dir():
                    paths.append(p)
        return paths

    def start_watching(
        self,
        profile: SyncProfile,
        debounce_seconds: float = 5.0,
        cooldown_seconds: float = 2.0,
        on_change: Callable[[str, str], None] | None = None,
        on_sync_triggered: Callable[[SyncProfile], None] | None = None,
    ) -> list[Path]:
        """Start monitoring a profile's local directories.

        Returns the list of monitored directories.
        """
        try:
            from watchdog.events import FileSystemEventHandler  # noqa: F401
            from watchdog.observers import Observer
        except ImportError as err:
            raise WatchdogUnavailableError(
                "The 'watchdog' library is required for real-time folder observation."
            ) from err

        profile_key = profile.id if profile.id is not None else hash(profile.name)
        with self._lock:
            if profile_key in self._observers:
                self._stop_watching_locked(profile_key)

            watchable = self.get_watchable_paths(profile)
            if not watchable:
                raise ProfileWatchError(
                    f"Profile '{profile.name}' has no accessible local folder to watch."
                )

            observer = Observer()
            handlers: list[ProfileWatchHandler] = []

            for folder in watchable:
                handler = ProfileWatchHandler(
                    profile=profile,
                    base_dir=folder,
                    debounce_seconds=debounce_seconds,
                    cooldown_seconds=cooldown_seconds,
                    on_change=on_change,
                    on_sync_triggered=on_sync_triggered,
                )

                class _BridgeHandler(FileSystemEventHandler):
                    def __init__(self, target: ProfileWatchHandler) -> None:
                        super().__init__()
                        self._target = target

                    def on_any_event(self, event: Any) -> None:
                        self._target.dispatch(event)

                observer.schedule(_BridgeHandler(handler), str(folder), recursive=True)
                handlers.append(handler)

            observer.daemon = True
            observer.start()

            self._observers[profile_key] = observer
            self._handlers[profile_key] = handlers
            return watchable

    def _stop_watching_locked(self, profile_key: int) -> bool:
        """Stop watching a profile while holding ``self._lock``."""
        observer = self._observers.pop(profile_key, None)
        handlers = self._handlers.pop(profile_key, [])
        if observer is not None:
            for h in handlers:
                h.stop()
            try:
                observer.stop()
                observer.join(timeout=2.0)
            except Exception as err:
                logger.warning("Error stopping observer for profile %s: %s", profile_key, err)
            return True
        return False

    def stop_watching(self, profile_key: int) -> bool:
        """Stop watching a profile by id or key."""
        with self._lock:
            return self._stop_watching_locked(profile_key)

    def notify_sync_started(self, profile_key: int) -> None:
        """Notify handlers for a profile that a sync run has started."""
        with self._lock:
            handlers = list(self._handlers.get(profile_key, ()))
        for handler in handlers:
            handler.begin_sync()

    def notify_sync_finished(self, profile_key: int, cooldown_seconds: float | None = None) -> None:
        """Notify handlers for a profile that a sync run has finished."""
        with self._lock:
            handlers = list(self._handlers.get(profile_key, ()))
        for handler in handlers:
            handler.end_sync(cooldown_seconds=cooldown_seconds)

    def active_keys(self) -> list[int]:
        """Return keys of profiles currently being watched."""
        with self._lock:
            return list(self._observers.keys())

    def is_watching(self, profile_key: int) -> bool:
        """Check if a profile is currently being watched."""
        with self._lock:
            return profile_key in self._observers

    def stop_all(self) -> None:
        """Stop all active watchers."""
        with self._lock:
            keys = list(self._observers.keys())
        for key in keys:
            self.stop_watching(key)
