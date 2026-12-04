# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds and runs rclone commands for a sync profile."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pontis.domain.models import ConflictPolicy, SyncDirection, SyncProfile
from pontis.infra.rclone import clean_subprocess_env

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

FORBIDDEN_EXTRA_FLAGS: frozenset[str] = frozenset(
    {
        "--resync",
        "--resync-mode",
        "--force",
        "--config",
        "--workdir",
        "--max-delete",
        "--dry-run",
        "-n",
        "--use-json-log",
        "--log-file",
        "--log-format",
        "--log-level",
        "--remove-empty-dirs",
        "--suffix-keep-extension",
        "--password-command",
        "--ask-password",
        "--obscure",
        "--rc",
        "--rc-addr",
        "--rc-no-auth",
        "--rc-serve",
        "--rc-web-gui",
        "--dump",
        "--dump-headers",
        "--dump-bodies",
        "--filter-from",
        "--files-from",
        "--files-from-raw",
        "--exclude-from",
        "--include-from",
        "--backup-dir",
    }
)
"""Flags the app controls itself or blocks for security; users may not pass them."""

FORBIDDEN_EXTRA_FLAG_PREFIXES: tuple[str, ...] = ("--rc-", "--dump-")

_CONFLICT_ARGS: dict[ConflictPolicy, str] = {
    ConflictPolicy.KEEP_BOTH: "none",
    ConflictPolicy.NEWER: "newer",
    ConflictPolicy.LARGER: "larger",
    ConflictPolicy.PATH1: "path1",
    ConflictPolicy.PATH2: "path2",
}


@dataclass(frozen=True, slots=True)
class LogEvent:
    """One parsed line of rclone's ``--use-json-log`` output."""

    level: str
    message: str
    obj: str | None = None
    stats: dict[str, Any] | None = None
    raw: str = ""


@dataclass(slots=True)
class AdapterOutcome:
    """Result of one rclone process."""

    returncode: int
    command: list[str]
    transfers: int = 0
    deletes: int = 0
    errors: int = 0
    error_messages: list[str] = field(default_factory=list)
    needs_resync: bool = False
    planned_copies: int = 0
    planned_deletes: int = 0
    planned_copy_files: list[str] = field(default_factory=list)
    planned_delete_files: list[str] = field(default_factory=list)
    transferred_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    bytes_transferred: int = 0
    total_bytes: int = 0
    speed: float = 0.0
    eta: int | None = None
    is_too_many_deletes: bool = False
    detected_deletes_count: int = 0
    conflicts_detected: list[str] = field(default_factory=list)

    @property
    def has_conflicts(self) -> bool:
        """True if any conflicts were detected during synchronization."""
        return len(self.conflicts_detected) > 0


EventCallback = Callable[[LogEvent], None]


def parse_log_line(line: str) -> LogEvent | None:
    """Parse one JSON log line; return ``None`` for blank or non-JSON lines."""
    text = line.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return LogEvent(level="info", message=_ANSI_RE.sub("", text), raw=line)
    if not isinstance(data, dict):
        return None
    stats = data.get("stats")
    return LogEvent(
        level=str(data.get("level", "info")),
        message=_ANSI_RE.sub("", str(data.get("msg", ""))),
        obj=data.get("object"),
        stats=stats if isinstance(stats, dict) else None,
        raw=line,
    )


def check_extra_flag(flag: str) -> str | None:
    """Check a single flag. Returns an error message if invalid, or None if valid."""
    cleaned = flag.strip()
    if not cleaned:
        return None
    if any(ch in cleaned for ch in ("\n", "\r", "\x00")):
        return "Flag contains forbidden control characters."
    if not cleaned.startswith("-"):
        return f"Flag must start with '-' or '--': '{cleaned}'"
    name = cleaned.split("=", 1)[0].lower()
    if name in FORBIDDEN_EXTRA_FLAGS or any(
        name.startswith(prefix) for prefix in FORBIDDEN_EXTRA_FLAG_PREFIXES
    ):
        return f"Flag '{name}' is managed or blocked by Pontis and cannot be added manually."
    return None


def validate_extra_flags(flags: tuple[str, ...]) -> None:
    """Reject free-form flags that the app manages itself or that have invalid formats."""
    for flag in flags:
        err = check_extra_flag(flag)
        if err is not None:
            raise ValueError(err)


class RcloneAdapter:
    """Translates a :class:`SyncProfile` into rclone invocations.

    Bidirectional profiles use ``rclone bisync`` with a per-profile working
    directory (so the app knows whether the first ``--resync`` is still needed).
    One-way profiles use ``rclone sync``.
    """

    def __init__(
        self,
        binary: Path | str,
        state_root: Path,
        config_path: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self._binary = str(binary)
        self._state_root = state_root
        self._config_path = config_path
        self._env = dict(env) if env is not None else None
        self._current_process: subprocess.Popen[str] | None = None

    def cancel(self) -> None:
        """Terminate the active rclone process, if one is currently running."""
        proc = self._current_process
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def workdir(self, profile: SyncProfile) -> Path:
        """Bisync state directory of a profile."""
        pid = profile.id if profile.id is not None else "<profile-id>"
        return self._state_root / str(pid)

    def needs_resync(self, profile: SyncProfile) -> bool:
        """True when bisync has no saved listings yet (first run)."""
        if profile.options.direction is not SyncDirection.BIDIRECTIONAL:
            return False
        if profile.id is None:
            return True
        workdir = self.workdir(profile)
        return not (workdir.is_dir() and any(workdir.glob("*.lst")))

    def build_command(
        self,
        profile: SyncProfile,
        *,
        dry_run: bool = False,
        resync: bool | None = None,
        force: bool = False,
    ) -> list[str]:
        """Build the full rclone command line.

        ``resync=None`` decides automatically from the saved state. A resync is
        never added by anything other than first-run detection or an explicit
        ``resync=True``.
        """
        opts = profile.options
        validate_extra_flags(opts.extra_flags)
        a = profile.side_a.to_rclone()
        b = profile.side_b.to_rclone()
        cmd = [self._binary]
        if self._config_path is not None:
            cmd += ["--config", str(self._config_path)]

        if opts.direction is SyncDirection.BIDIRECTIONAL:
            cmd += ["bisync", a, b, "--workdir", str(self.workdir(profile))]
            if "--suffix-keep-extension" not in cmd:
                cmd.append("--suffix-keep-extension")
            do_resync = self.needs_resync(profile) if resync is None else resync
            if do_resync:
                cmd += ["--resync", "--resync-mode", "newer"]
            else:
                cmd += [
                    "--conflict-resolve",
                    _CONFLICT_ARGS[opts.conflict_policy],
                    "--max-delete",
                    str(opts.max_delete_files),
                ]
            if opts.check_access:
                cmd.append("--check-access")
            if force:
                cmd.append("--force")
        else:
            src, dst = (a, b) if opts.direction is SyncDirection.A_TO_B else (b, a)
            cmd += ["sync", src, dst]

        for pattern in opts.includes:
            cmd += ["--include", pattern]
        for pattern in opts.excludes:
            cmd += ["--exclude", pattern]
        if opts.bandwidth_limit:
            cmd += ["--bwlimit", opts.bandwidth_limit]
        if opts.transfers is not None:
            cmd += ["--transfers", str(opts.transfers)]
        cmd += list(opts.extra_flags)
        if "--drive-skip-gdocs" not in cmd:
            cmd.append("--drive-skip-gdocs")
        cmd += ["--use-json-log", "-v", "--stats", "1s"]
        if dry_run:
            cmd.append("--dry-run")
        return cmd

    def run(
        self,
        profile: SyncProfile,
        *,
        dry_run: bool = False,
        force: bool = False,
        resync: bool | None = None,
        on_event: EventCallback | None = None,
    ) -> AdapterOutcome:
        """Run rclone for the profile, streaming parsed log events to ``on_event``.

        Does not retry or escalate to ``--resync`` on failure. On
        ``KeyboardInterrupt`` the child process is terminated and the
        exception propagates.
        """
        if profile.id is None:
            raise ValueError("Profile must be saved before running.")
        command = self.build_command(profile, dry_run=dry_run, force=force, resync=resync)
        if profile.options.direction is SyncDirection.BIDIRECTIONAL:
            self.workdir(profile).mkdir(parents=True, exist_ok=True)
        outcome = AdapterOutcome(returncode=-1, command=command)
        proc = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            env=clean_subprocess_env(self._env),
        )
        assert proc.stderr is not None
        self._current_process = proc
        try:
            for line in proc.stderr:
                event = parse_log_line(line)
                if event is None:
                    continue
                self._absorb(event, outcome)
                if on_event is not None:
                    on_event(event)
            outcome.returncode = proc.wait()
        except BaseException:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise
        finally:
            self._current_process = None
        return outcome

    @staticmethod
    def _absorb(event: LogEvent, outcome: AdapterOutcome) -> None:
        if event.stats is not None:
            stats = event.stats
            outcome.transfers = int(stats.get("transfers", outcome.transfers))
            outcome.deletes = int(stats.get("deletes", outcome.deletes))
            outcome.errors = int(stats.get("errors", outcome.errors))
            outcome.bytes_transferred = int(stats.get("bytes", outcome.bytes_transferred))
            outcome.total_bytes = int(stats.get("totalBytes", outcome.total_bytes))
            outcome.speed = float(stats.get("speed", outcome.speed))
            eta = stats.get("eta")
            if isinstance(eta, int | float):
                outcome.eta = int(eta)

        msg = event.message
        if "Skipped copy" in msg:
            outcome.planned_copies += 1
            if event.obj and event.obj not in outcome.planned_copy_files:
                outcome.planned_copy_files.append(event.obj)
        elif "Skipped delete" in msg:
            outcome.planned_deletes += 1
            if event.obj and event.obj not in outcome.planned_delete_files:
                outcome.planned_delete_files.append(event.obj)
        elif (
            msg.startswith("Copied (new)")
            or msg.startswith("Copied (replaced")
            or msg.startswith("Copied")
        ):
            if event.obj and event.obj not in outcome.transferred_files:
                outcome.transferred_files.append(event.obj)
        elif msg.startswith("Deleted") and event.obj and event.obj not in outcome.deleted_files:
            outcome.deleted_files.append(event.obj)

        # Detect files reported as deleted in bisync diff listings
        m_del_file = re.search(r"File was deleted\s+-\s+(.+)", msg)
        if m_del_file:
            del_name = m_del_file.group(1).strip()
            if del_name and del_name not in outcome.planned_delete_files:
                outcome.planned_delete_files.append(del_name)
            outcome.detected_deletes_count = max(
                outcome.detected_deletes_count, len(outcome.planned_delete_files)
            )

        # Detect summary line: e.g. "Path2: 2 changes: 1 new, 0 modified, 1 deleted"
        m_changes = re.search(r"(\d+)\s+deleted", msg)
        if m_changes:
            outcome.detected_deletes_count = max(
                outcome.detected_deletes_count, int(m_changes.group(1))
            )

        # Detect safety abort with numbers: "too many deletes (>50%, 1 of 1)"
        m_abort = re.search(r"too many deletes \([^,]+,\s*(\d+)\s+of\s+(\d+)\)", msg)
        if m_abort:
            outcome.detected_deletes_count = max(
                outcome.detected_deletes_count, int(m_abort.group(1))
            )
            outcome.is_too_many_deletes = True

        # Detect conflicts reported by bisync
        m_conflict = re.search(r"New or changed in both paths\s+-\s+(.+)", msg)
        if m_conflict:
            cfile = m_conflict.group(1).strip()
            if cfile and cfile not in outcome.conflicts_detected:
                outcome.conflicts_detected.append(cfile)

        m_rename = re.search(r"Renaming Path\d+ copy\s+-\s+(.+)", msg)
        if m_rename:
            renamed_path = m_rename.group(1).strip()
            # Extract base name from conflict path
            # (e.g. ".../file.conflict1.txt" or ".../file.txt.conflict1" -> "file.txt")
            base_cand = Path(renamed_path).name
            clean_cand = re.sub(r"\.conflict\d+(\.[^.]+)?$", r"\1", base_cand)
            clean_cand = re.sub(r"\.conflict\d+$", "", clean_cand)
            if clean_cand and clean_cand not in outcome.conflicts_detected:
                outcome.conflicts_detected.append(clean_cand)

        msg_lower = msg.lower()
        if (
            "too many deletes" in msg_lower
            or "safety abort" in msg_lower
            or "max-delete" in msg_lower
        ):
            outcome.is_too_many_deletes = True
            if outcome.detected_deletes_count == 0:
                outcome.detected_deletes_count = max(1, len(outcome.planned_delete_files))

        if any(
            p in msg_lower
            for p in (
                "must run --resync",
                "--resync to recover",
                "run with --resync",
                "require --resync",
            )
        ):
            outcome.needs_resync = True

        if event.level in ("error", "critical") and event.message:
            outcome.error_messages.append(event.message)
            if "too many deletes" in msg_lower or "max-delete" in msg_lower:
                outcome.is_too_many_deletes = True
