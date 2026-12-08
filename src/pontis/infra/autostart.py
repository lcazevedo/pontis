# SPDX-License-Identifier: GPL-3.0-or-later
"""XDG autostart management for launching Pontis minimized on system login."""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DESKTOP_FILENAME = "io.github.lcazevedo.Pontis.desktop"
DESKTOP_ICON_NAME = "io.github.lcazevedo.Pontis"

_DESKTOP_RESERVED_CHARS = set(" \t\n\"'\\><~|&;$*?#()")


@dataclass(frozen=True)
class AutostartStatus:
    """Snapshot of desktop autostart support and current state."""

    supported: bool
    reason: str = ""
    enabled: bool = False
    desktop_path: Path | None = None
    exec_command: str = ""


def default_autostart_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Return the XDG autostart directory (``~/.config/autostart`` by default)."""
    env = os.environ if environ is None else environ
    xdg_config = env.get("XDG_CONFIG_HOME", "").strip()
    if xdg_config:
        return Path(xdg_config) / "autostart"
    return Path.home() / ".config" / "autostart"


def resolve_autostart_exec(
    extra_args: Sequence[str] = ("--minimized",),
    *,
    environ: Mapping[str, str] | None = None,
    executable: str | None = None,
    frozen: bool | None = None,
) -> list[str]:
    """Resolve the command vector used to launch Pontis on login.

    Inside an AppImage, ``$APPIMAGE`` points to the persistent ``.AppImage`` file
    on disk rather than the ephemeral ``/tmp/.mount_*`` mountpoint.
    """
    env = os.environ if environ is None else environ
    appimage = env.get("APPIMAGE", "").strip()
    if appimage:
        return [appimage, *extra_args]

    exe = sys.executable if executable is None else executable
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    if is_frozen:
        return [exe, *extra_args]

    pontis_bin = Path(exe).parent / "pontis"
    if pontis_bin.is_file() and os.access(pontis_bin, os.X_OK):
        return [str(pontis_bin), *extra_args]

    return [exe, "-m", "pontis", *extra_args]


def _escape_desktop_arg(arg: str) -> str:
    """Escape a single argument according to the XDG Desktop Entry Exec spec."""
    escaped_percent = arg.replace("%", "%%")
    if not escaped_percent or any(ch in _DESKTOP_RESERVED_CHARS for ch in escaped_percent):
        quoted = (
            escaped_percent.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("`", "\\`")
            .replace("$", "\\$")
        )
        return f'"{quoted}"'
    return escaped_percent


def format_desktop_exec(argv: Sequence[str]) -> str:
    """Format an argument vector into a valid ``Exec=`` line value."""
    return " ".join(_escape_desktop_arg(part) for part in argv)


def build_desktop_entry(exec_cmd: str) -> str:
    """Build the XDG ``.desktop`` file content for Pontis autostart."""
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        "Name=Pontis",
        "GenericName=Cloud Folder Sync",
        "GenericName[pt_BR]=Sincronização de Pastas na Nuvem",
        "Comment=Safe bidirectional sync between local folders and the cloud via rclone",
        "Comment[pt_BR]=Sincronização bidirecional segura entre pastas locais e nuvem via rclone",
        f"Exec={exec_cmd}",
        f"Icon={DESKTOP_ICON_NAME}",
        "Terminal=false",
        "StartupNotify=false",
        "X-GNOME-Autostart-enabled=true",
    ]
    return "\n".join(lines) + "\n"


class AutostartManager:
    """Manage Pontis's XDG ``~/.config/autostart`` desktop entry."""

    def __init__(
        self,
        autostart_dir: Path | None = None,
        *,
        platform_name: str | None = None,
        environ: Mapping[str, str] | None = None,
        executable: str | None = None,
        frozen: bool | None = None,
    ) -> None:
        self._environ = os.environ if environ is None else environ
        self._autostart_dir = (
            autostart_dir if autostart_dir is not None else default_autostart_dir(self._environ)
        )
        self._platform = sys.platform if platform_name is None else platform_name
        self._executable = executable
        self._frozen = frozen

    @property
    def desktop_path(self) -> Path:
        """Return the target ``.desktop`` file path inside the autostart directory."""
        return self._autostart_dir / DESKTOP_FILENAME

    def unsupported_reason(self) -> str:
        """Return ``""`` when supported, or ``"unsupported_platform"`` / ``"flatpak"``."""
        if not self._platform.startswith("linux"):
            return "unsupported_platform"
        if self._environ.get("FLATPAK_ID", "").strip():
            return "flatpak"
        return ""

    def is_supported(self) -> bool:
        """Return True when XDG autostart management is supported in this environment."""
        return self.unsupported_reason() == ""

    def is_enabled(self) -> bool:
        """Return True if the autostart ``.desktop`` entry currently exists on disk."""
        return self.desktop_path.is_file()

    def resolved_exec(self) -> str:
        """Return the formatted ``Exec=`` command string for the current runtime."""
        argv = resolve_autostart_exec(
            ("--minimized",),
            environ=self._environ,
            executable=self._executable,
            frozen=self._frozen,
        )
        return format_desktop_exec(argv)

    def status(self) -> AutostartStatus:
        """Return a snapshot of autostart support, path, and enabled state."""
        reason = self.unsupported_reason()
        supported = reason == ""
        return AutostartStatus(
            supported=supported,
            reason=reason,
            enabled=self.is_enabled() if supported else False,
            desktop_path=self.desktop_path,
            exec_command=self.resolved_exec() if supported else "",
        )

    def enable(self) -> bool:
        """Create or update the autostart ``.desktop`` entry atomically."""
        if not self.is_supported():
            return False

        desired = build_desktop_entry(self.resolved_exec())
        target = self.desktop_path
        if target.is_file():
            try:
                if target.read_text(encoding="utf-8") == desired:
                    return True
            except OSError:
                pass

        self._autostart_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            dir=self._autostart_dir,
            delete=False,
            encoding="utf-8",
            prefix="pontis_autostart_",
            suffix=".tmp",
        ) as tmp:
            tmp.write(desired)
            tmp_path = Path(tmp.name)

        os.chmod(tmp_path, 0o644)
        tmp_path.replace(target)
        return True

    def disable(self) -> bool:
        """Remove the autostart ``.desktop`` entry if it exists."""
        target = self.desktop_path
        if not target.exists():
            return False
        target.unlink()
        return True

    def reconcile(self, *, start_on_login: bool, has_automated_profiles: bool) -> bool:
        """Enable autostart iff enabled by user, supported, and profiles are automated."""
        try:
            if start_on_login and has_automated_profiles and self.is_supported():
                return self.enable()
            self.disable()
            return False
        except OSError as exc:
            logger.warning("Failed to reconcile autostart entry %s: %s", self.desktop_path, exc)
            return False
