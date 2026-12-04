# SPDX-License-Identifier: GPL-3.0-or-later
"""Security regression tests covering PT-01 through PT-06 hardening controls."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtGui import QDesktopServices

from pontis.domain.models import Endpoint, SyncProfile
from pontis.infra.database import connect
from pontis.infra.rclone_adapter import check_extra_flag, validate_extra_flags
from pontis.infra.run_logger import RunLogManager
from pontis.infra.settings import AppSettings, SettingsManager
from pontis.services.conflict_service import ConflictResolution, ConflictService
from pontis.services.import_export_service import (
    ProfileImportError,
    ProfileTransfer,
    ScriptImporter,
    ScriptImportError,
)
from pontis.services.remote_service import RemoteService
from pontis.services.update_service import (
    UpdateCheckError,
    UpdateInfo,
    check_for_updates,
    fetch_latest_release,
    is_safe_release_url,
)
from pontis.ui.notifications import send_notification
from pontis.ui.update_dialog import UpdateDialog

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

os.environ["QT_QPA_PLATFORM"] = "offscreen"


def test_pt01_extra_flags_rejects_dangerous_and_control_chars() -> None:
    """PT-01: RCE, RC exposure, credential-dump, and file-include flags are blocked."""
    dangerous = (
        "--password-command=id",
        "--PASSWORD-COMMAND=sh",
        "--rc",
        "--rc-no-auth",
        "--rc-addr=0.0.0.0:5572",
        "--dump=headers",
        "--dump-headers",
        "--files-from=/etc/passwd",
        "--filter-from=/tmp/evil",
        "--exclude-from=/tmp/evil",
        "--include-from=/tmp/evil",
        "--backup-dir=/tmp/bak",
        "--log-file=/tmp/x",
        "--fast-list\n--password-command=id",
    )
    for flag in dangerous:
        assert check_extra_flag(flag) is not None, f"Expected flag to be rejected: {flag}"

    with pytest.raises(ValueError):
        validate_extra_flags(("--password-command=whoami",))

    assert check_extra_flag("--fast-list") is None
    assert check_extra_flag("--transfers=4") is None


def test_pt01_import_rejects_dangerous_extra_flags() -> None:
    """PT-01: JSON profile import and shell script import reject blocked extra flags."""
    payload = {
        "name": "Malicious",
        "side_a": {"kind": "local", "path": "/tmp/a", "remote": None},
        "side_b": {"kind": "remote", "path": "docs", "remote": "gdrive"},
        "options": {"extra_flags": ["--password-command=id"]},
    }
    with pytest.raises(ProfileImportError):
        ProfileTransfer.import_from_json(json.dumps(payload))

    bad_script = """#!/bin/bash
rclone bisync /tmp/a gdrive:docs --rc-no-auth
"""
    with pytest.raises(ScriptImportError):
        ScriptImporter.parse_text(bad_script, default_name="bad")


def test_pt02_conflict_service_blocks_path_traversal(tmp_path: Path) -> None:
    """PT-02: Conflict resolution never escapes local_root via '..' or absolute paths."""
    local_root = tmp_path / "sync_root"
    local_root.mkdir()
    outside_target = tmp_path / "outside.txt"
    outside_target.write_text("do not touch", encoding="utf-8")

    service = ConflictService()
    assert (
        service._resolve_local(local_root, "../outside.txt", ConflictResolution.KEEP_SIDE_A)
        is False
    )
    assert (
        service._resolve_local(local_root, str(outside_target), ConflictResolution.DELETE_BOTH)
        is False
    )
    assert outside_target.read_text(encoding="utf-8") == "do not touch"

    # Simulated remote lsf output containing traversal entry must be ignored
    profile = SyncProfile(
        name="Traversal",
        side_a=Endpoint.local(str(local_root)),
        side_b=Endpoint.cloud("gdrive", "folder"),
    )
    fake_proc = MagicMock(returncode=0, stdout="../escape.conflict1.txt;10;2026-12-01T10:00:00Z\n")
    with patch("pontis.services.conflict_service.subprocess.run", return_value=fake_proc):
        items = service.scan_conflicts(profile)
    assert items == []


def test_pt03_remote_import_writes_private_0600_config(tmp_path: Path) -> None:
    """PT-03: Imported rclone.conf and parent directory get strict owner-only permissions."""
    src_conf = tmp_path / "src.conf"
    src_conf.write_text("[mybox]\ntype = alias\nremote = /tmp/a\n", encoding="utf-8")

    cfg_dir = tmp_path / "private_cfg"
    dest_conf = cfg_dir / "rclone.conf"
    service = RemoteService("rclone", dest_conf)

    fake_show = MagicMock(returncode=0, stdout=src_conf.read_text(encoding="utf-8"), stderr="")
    with patch("pontis.services.remote_service.subprocess.run", return_value=fake_show):
        imported = service.import_config(src_conf)

    assert imported == ["mybox"]
    assert stat.S_IMODE(cfg_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(dest_conf.stat().st_mode) == 0o600


def test_pt04_release_url_validation_and_dialog(qtbot: QtBot) -> None:
    """PT-04: Only HTTPS GitHub URLs are accepted and opened by UpdateDialog."""
    assert is_safe_release_url("https://github.com/lcazevedo/pontis/releases/tag/v1.0.0")
    assert not is_safe_release_url("file:///bin/sh")
    assert not is_safe_release_url("http://github.com/lcazevedo/pontis")
    assert not is_safe_release_url("https://evil.example/payload")

    with pytest.raises(UpdateCheckError, match="non-HTTPS"):
        fetch_latest_release(api_url="http://api.github.com/repos/lcazevedo/pontis/releases/latest")

    with patch(
        "pontis.services.update_service.fetch_latest_release",
        return_value={
            "tag_name": "v9.9.9",
            "name": "Fake",
            "body": "",
            "published_at": "2026-12-04T00:00:00Z",
            "html_url": "file:///bin/sh",
        },
    ):
        info = check_for_updates(current_version="1.0.0")
    assert info.release_url == ""

    unsafe_info = UpdateInfo(
        has_update=True,
        current_version="1.0.0",
        latest_version="2.0.0",
        release_name="v2.0.0",
        release_notes="notes",
        release_url="file:///etc/passwd",
        published_at="2026-12-04T00:00:00Z",
        html_url="file:///etc/passwd",
        tag_name="v2.0.0",
    )
    dlg = UpdateDialog(unsafe_info)
    qtbot.addWidget(dlg)
    with patch.object(QDesktopServices, "openUrl") as mock_open:
        dlg._on_open_download()
    mock_open.assert_not_called()


def test_pt05_ci_and_dockerfile_verify_rclone_checksum() -> None:
    """PT-05: CI, Release, and Dockerfile verify rclone archive against SHA256SUMS."""
    root = Path(__file__).resolve().parents[2]
    for rel in (
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "packaging/linux/Dockerfile.test",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert "SHA256SUMS" in text, f"{rel} must verify rclone SHA256SUMS"
        assert "sha256sum -c -" in text, f"{rel} must check sha256sum"


def test_pt06_private_permissions_incremental_logs_and_notify_delimiter(tmp_path: Path) -> None:
    """PT-06: DB, settings, logs use 0600/0700 permissions and notify-send uses '--'."""
    db_file = tmp_path / "pontis.db"
    conn = connect(db_file)
    conn.close()
    assert stat.S_IMODE(db_file.stat().st_mode) == 0o600

    settings_file = tmp_path / "settings.json"
    SettingsManager(settings_file).save(AppSettings())
    assert stat.S_IMODE(settings_file.stat().st_mode) == 0o600

    log_root = tmp_path / "logs"
    mgr = RunLogManager(log_dir=log_root)
    writer = mgr.create_writer(1, "Test", dry_run=True, command=["rclone", "version"])
    writer.write_raw_line("Incremental entry")
    assert stat.S_IMODE(mgr.runs_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(writer.file_path.stat().st_mode) == 0o600
    assert "Incremental entry" in mgr.get_run_log(1)

    with (
        patch("pontis.ui.notifications.shutil.which", return_value="/usr/bin/notify-send"),
        patch("pontis.ui.notifications.subprocess.Popen") as mock_popen,
    ):
        send_notification("-malicious-title", "hello")
    argv = mock_popen.call_args[0][0]
    assert "--" in argv
    assert argv.index("--") < argv.index("-malicious-title")
