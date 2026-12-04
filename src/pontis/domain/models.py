# SPDX-License-Identifier: GPL-3.0-or-later
"""Domain models for sync profiles and run results.

These classes are pure data: no Qt, no database and no subprocess access.
Each model knows how to convert itself to and from plain JSON-friendly dicts,
which the storage layer uses to persist nested values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any


def utcnow() -> datetime:
    """Return the current timezone-aware UTC time."""
    return datetime.now(UTC)


class EndpointKind(StrEnum):
    """Where one side of a sync lives."""

    LOCAL = "local"
    REMOTE = "remote"


class SyncDirection(StrEnum):
    """Direction of a sync profile."""

    BIDIRECTIONAL = "bidirectional"
    A_TO_B = "a_to_b"
    B_TO_A = "b_to_a"


class ConflictPolicy(StrEnum):
    """How bisync resolves a file changed on both sides."""

    KEEP_BOTH = "keep_both"
    NEWER = "newer"
    LARGER = "larger"
    PATH1 = "path1"
    PATH2 = "path2"


class ScheduleKind(StrEnum):
    """Profile automation / schedule modes."""

    MANUAL = "manual"
    AUTOMATIC = "automatic"  # Real-time local watch + optional periodic cloud check
    SCHEDULED = "scheduled"  # Periodic interval, daily, or weekly schedule only


class RunStatus(StrEnum):
    """Final state of a run."""

    RUNNING = "running"
    SUCCESS = "success"
    ERROR = "error"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class Endpoint:
    """One side of a sync: a local folder or a path inside an rclone remote."""

    kind: EndpointKind
    path: str
    remote: str | None = None

    def __post_init__(self) -> None:
        if self.kind is EndpointKind.REMOTE and not self.remote:
            raise ValueError("A remote endpoint requires a remote name.")
        if self.kind is EndpointKind.LOCAL and self.remote:
            raise ValueError("A local endpoint cannot have a remote name.")
        if not self.path and self.kind is EndpointKind.LOCAL:
            raise ValueError("A local endpoint requires a path.")

    @classmethod
    def local(cls, path: str) -> Endpoint:
        """Build a local endpoint."""
        return cls(EndpointKind.LOCAL, path)

    @classmethod
    def cloud(cls, remote: str, path: str = "") -> Endpoint:
        """Build an endpoint inside an rclone remote."""
        return cls(EndpointKind.REMOTE, path, remote)

    def to_rclone(self) -> str:
        """Return the rclone path string (``remote:path`` or a local path)."""
        if self.kind is EndpointKind.REMOTE:
            return f"{self.remote}:{self.path}"
        return self.path

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict."""
        return {"kind": self.kind.value, "path": self.path, "remote": self.remote}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Endpoint:
        """Deserialize from :meth:`to_dict` output."""
        return cls(EndpointKind(data["kind"]), data["path"], data.get("remote"))


@dataclass(frozen=True, slots=True)
class SyncOptions:
    """Tunable options of a profile (safe defaults)."""

    direction: SyncDirection = SyncDirection.BIDIRECTIONAL
    conflict_policy: ConflictPolicy = ConflictPolicy.KEEP_BOTH
    max_delete_files: int = 25
    check_access: bool = False
    excludes: tuple[str, ...] = ()
    includes: tuple[str, ...] = ()
    bandwidth_limit: str | None = None
    transfers: int | None = None
    extra_flags: tuple[str, ...] = ()
    watch_enabled: bool = False
    watch_debounce_seconds: float = 5.0

    def __init__(
        self,
        direction: SyncDirection = SyncDirection.BIDIRECTIONAL,
        conflict_policy: ConflictPolicy = ConflictPolicy.KEEP_BOTH,
        max_delete_files: int = 25,
        check_access: bool = False,
        excludes: tuple[str, ...] = (),
        includes: tuple[str, ...] = (),
        bandwidth_limit: str | None = None,
        transfers: int | None = None,
        extra_flags: tuple[str, ...] = (),
        max_delete_percent: int | None = None,
        watch_enabled: bool = False,
        watch_debounce_seconds: float = 5.0,
    ) -> None:
        effective_max_delete = (
            max_delete_percent if max_delete_percent is not None else max_delete_files
        )
        if effective_max_delete < 0:
            raise ValueError("max_delete_files must be non-negative.")
        if transfers is not None and transfers < 1:
            raise ValueError("transfers must be at least 1.")
        if watch_debounce_seconds < 0.5:
            raise ValueError("watch_debounce_seconds must be at least 0.5.")

        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "conflict_policy", conflict_policy)
        object.__setattr__(self, "max_delete_files", effective_max_delete)
        object.__setattr__(self, "check_access", check_access)
        object.__setattr__(self, "excludes", tuple(excludes))
        object.__setattr__(self, "includes", tuple(includes))
        object.__setattr__(self, "bandwidth_limit", bandwidth_limit)
        object.__setattr__(self, "transfers", transfers)
        object.__setattr__(self, "extra_flags", tuple(extra_flags))
        object.__setattr__(self, "watch_enabled", bool(watch_enabled))
        object.__setattr__(self, "watch_debounce_seconds", float(watch_debounce_seconds))

    @property
    def max_delete_percent(self) -> int:
        """Backwards compatibility alias for max_delete_files."""
        return self.max_delete_files

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict."""
        return {
            "direction": self.direction.value,
            "conflict_policy": self.conflict_policy.value,
            "max_delete_files": self.max_delete_files,
            "max_delete_percent": self.max_delete_files,
            "check_access": self.check_access,
            "excludes": list(self.excludes),
            "includes": list(self.includes),
            "bandwidth_limit": self.bandwidth_limit,
            "transfers": self.transfers,
            "extra_flags": list(self.extra_flags),
            "watch_enabled": self.watch_enabled,
            "watch_debounce_seconds": self.watch_debounce_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncOptions:
        """Deserialize; missing keys fall back to defaults."""
        defaults = cls()
        max_del = data.get(
            "max_delete_files", data.get("max_delete_percent", defaults.max_delete_files)
        )
        return cls(
            direction=SyncDirection(data.get("direction", defaults.direction)),
            conflict_policy=ConflictPolicy(data.get("conflict_policy", defaults.conflict_policy)),
            max_delete_files=int(max_del),
            check_access=data.get("check_access", defaults.check_access),
            excludes=tuple(data.get("excludes", ())),
            includes=tuple(data.get("includes", ())),
            bandwidth_limit=data.get("bandwidth_limit"),
            transfers=data.get("transfers"),
            extra_flags=tuple(data.get("extra_flags", ())),
            watch_enabled=bool(data.get("watch_enabled", defaults.watch_enabled)),
            watch_debounce_seconds=float(
                data.get("watch_debounce_seconds", defaults.watch_debounce_seconds)
            ),
        )


_VALID_FREQUENCIES = ("interval", "daily", "weekly")


@dataclass(frozen=True, slots=True)
class Schedule:
    """Unified automation and schedule configuration for a profile."""

    kind: ScheduleKind = ScheduleKind.MANUAL
    interval_minutes: int | None = None
    frequency: str = "interval"
    time_of_day: str = "22:00"
    weekdays: tuple[int, ...] = (0,)

    def __post_init__(self) -> None:
        if self.interval_minutes is not None and self.interval_minutes < 1:
            raise ValueError("interval_minutes must be at least 1.")
        if self.frequency not in _VALID_FREQUENCIES:
            raise ValueError(f"frequency must be one of {_VALID_FREQUENCIES}.")

        parts = self.time_of_day.strip().split(":")
        if len(parts) != 2:
            raise ValueError("time_of_day must use HH:MM format.")
        try:
            hour, minute = int(parts[0]), int(parts[1])
        except ValueError as exc:
            raise ValueError("time_of_day must use numeric HH:MM format.") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("time_of_day hours must be 00-23 and minutes 00-59.")
        object.__setattr__(self, "time_of_day", f"{hour:02d}:{minute:02d}")

        norm_days = tuple(sorted({int(d) for d in self.weekdays}))
        for day in norm_days:
            if not (0 <= day <= 6):
                raise ValueError("weekdays entries must be between 0 (Mon) and 6 (Sun).")
        if self.kind is ScheduleKind.SCHEDULED and self.frequency == "weekly" and not norm_days:
            raise ValueError("Weekly schedule requires at least one weekday.")
        object.__setattr__(self, "weekdays", norm_days)

    def is_automated(self) -> bool:
        """Return True if any automatic or scheduled mode is active."""
        return self.kind is not ScheduleKind.MANUAL

    def uses_watchdog(self) -> bool:
        """Return True when local filesystem monitoring should be active."""
        return self.kind is ScheduleKind.AUTOMATIC

    def uses_periodic_timer(self) -> bool:
        """Return True when periodic/scheduled timer triggers should run."""
        if self.kind is ScheduleKind.SCHEDULED:
            return True
        return self.kind is ScheduleKind.AUTOMATIC and self.interval_minutes is not None

    def next_run_after(self, now: datetime) -> datetime | None:
        """Compute the next scheduled execution time strictly after ``now``."""
        if not self.uses_periodic_timer():
            return None

        if self.kind is ScheduleKind.AUTOMATIC or self.frequency == "interval":
            minutes = self.interval_minutes if self.interval_minutes is not None else 15
            return now + timedelta(minutes=minutes)

        hour_s, minute_s = self.time_of_day.split(":")
        hour, minute = int(hour_s), int(minute_s)

        if self.frequency == "daily":
            candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate <= now:
                candidate += timedelta(days=1)
            return candidate

        # Weekly
        for offset in range(8):
            day_dt = now + timedelta(days=offset)
            if day_dt.weekday() in self.weekdays:
                candidate = day_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if candidate > now:
                    return candidate
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict."""
        return {
            "kind": self.kind.value,
            "interval_minutes": self.interval_minutes,
            "frequency": self.frequency,
            "time_of_day": self.time_of_day,
            "weekdays": list(self.weekdays),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Schedule:
        """Deserialize from :meth:`to_dict` output."""
        if not data:
            return cls()
        raw_interval = data.get("interval_minutes")
        interval = int(raw_interval) if raw_interval is not None else None
        raw_days = data.get("weekdays", (0,))
        weekdays = tuple(int(d) for d in raw_days) if raw_days is not None else (0,)
        return cls(
            kind=ScheduleKind(data.get("kind", ScheduleKind.MANUAL)),
            interval_minutes=interval,
            frequency=str(data.get("frequency", "interval")),
            time_of_day=str(data.get("time_of_day", "22:00")),
            weekdays=weekdays,
        )


@dataclass(slots=True)
class SyncProfile:
    """A named pair of endpoints plus options."""

    name: str
    side_a: Endpoint
    side_b: Endpoint
    options: SyncOptions = field(default_factory=SyncOptions)
    schedule: Schedule = field(default_factory=Schedule)
    id: int | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Profile name must not be empty.")


@dataclass(slots=True)
class RunResult:
    """Outcome of one execution of a profile."""

    profile_id: int
    started_at: datetime = field(default_factory=utcnow)
    status: RunStatus = RunStatus.RUNNING
    dry_run: bool = False
    finished_at: datetime | None = None
    files_transferred: int = 0
    files_deleted: int = 0
    errors: int = 0
    message: str = ""
    id: int | None = None


@dataclass(frozen=True, slots=True)
class RemoteInfo:
    """A configured cloud remote in rclone."""

    name: str
    type: str
    parameters: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict."""
        return {
            "name": self.name,
            "type": self.type,
            "parameters": dict(self.parameters),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoteInfo:
        """Deserialize from :meth:`to_dict` output."""
        return cls(
            name=str(data["name"]),
            type=str(data.get("type", "")),
            parameters={str(k): str(v) for k, v in data.get("parameters", {}).items()},
        )


@dataclass(frozen=True, slots=True)
class RemoteTestResult:
    """Outcome of testing a remote connection."""

    remote: str
    success: bool
    message: str = ""
    storage_info: dict[str, Any] | None = None
