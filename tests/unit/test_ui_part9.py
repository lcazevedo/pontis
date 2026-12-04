# SPDX-License-Identifier: GPL-3.0-or-later
"""UI unit tests for Parte 9 (WatchDialog and MainWindow import/export actions)."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

from pontis.domain.models import Endpoint, RunResult, RunStatus, SyncProfile
from pontis.i18n import tr
from pontis.infra.repositories import RunRepository
from pontis.services.profile_service import ProfileService
from pontis.services.remote_service import RemoteService
from pontis.services.run_service import RunService
from pontis.services.watch_service import WatchService
from pontis.ui.main_window import MainWindow
from pontis.ui.watch_dialog import WatchDialog
from pontis.ui.wizard import ProfileWizard

os.environ["QT_QPA_PLATFORM"] = "offscreen"


def test_watch_dialog_ui(qtbot: object, tmp_path: Path) -> None:
    """Test WatchDialog interaction, start/stop and logging."""
    local_dir = tmp_path / "watch_ui_folder"
    local_dir.mkdir()

    profile = SyncProfile(
        name="UIWatchProfile",
        side_a=Endpoint.local(str(local_dir)),
        side_b=Endpoint.cloud("remote", "folder"),
        id=12,
    )

    mock_run_service = MagicMock(spec=RunService)
    watch_service = WatchService()

    dialog = WatchDialog(
        profile=profile,
        run_service=mock_run_service,
        watch_service=watch_service,
    )
    dialog.show()

    assert dialog._btn_toggle.isEnabled()
    assert dialog._debounce_spin.value() == 5.0

    # Toggle to start watching
    dialog._btn_toggle.click()
    assert dialog._is_watching
    assert watch_service.is_watching(12)
    assert not dialog._debounce_spin.isEnabled()

    # Simulate a file change event
    dialog._bridge.file_changed.emit("modified", str(local_dir / "file.txt"))
    assert "file.txt" in dialog._log_text.toPlainText()

    # Toggle to stop watching
    dialog._btn_toggle.click()
    assert not dialog._is_watching
    assert not watch_service.is_watching(12)
    assert dialog._debounce_spin.isEnabled()

    # Clear log
    dialog._btn_clear_log.click()
    assert dialog._log_text.toPlainText() == ""

    dialog.close()


def test_main_window_part9_actions(qtbot: object, tmp_path: Path) -> None:
    """Test that MainWindow has the new actions and updates enabled state appropriately."""
    db_path = tmp_path / "mw_test.db"
    service = ProfileService(db_path=db_path)

    p = SyncProfile(
        name="TestPart9",
        side_a=Endpoint.local(str(tmp_path)),
        side_b=Endpoint.cloud("remote", "folder"),
    )
    service.add_profile(p)

    remote_service = MagicMock(spec=RemoteService)
    run_service = MagicMock(spec=RunService)

    win = MainWindow(
        service=service,
        remote_service=remote_service,
        run_service=run_service,
        db_path=db_path,
    )
    win.show()

    # Verify actions exist
    assert hasattr(win, "_action_watch")
    assert hasattr(win, "_action_import_profile")
    assert hasattr(win, "_action_export_profile")
    assert hasattr(win, "_action_import_script")

    # When no row is selected:
    win._table.clearSelection()
    win._on_selection_changed()
    assert not win._action_watch.isEnabled()
    assert not win._action_export_profile.isEnabled()
    assert win._action_import_profile.isEnabled()
    assert win._action_import_script.isEnabled()

    # When a virgin row is selected (no real sync yet): Watchdog stays disabled
    win._table.selectRow(0)
    win._on_selection_changed()
    assert not win._action_watch.isEnabled()
    assert win._action_watch.toolTip() == tr("ui.actions.watch.tooltip_virgin")
    assert win._action_export_profile.isEnabled()

    # Even after only a dry-run, Watchdog stays disabled
    assert p.id is not None
    run_repo = RunRepository(service.connection)
    run_repo.add(RunResult(profile_id=p.id, status=RunStatus.SUCCESS, dry_run=True))
    win._on_selection_changed()
    assert not win._action_watch.isEnabled()

    # After a real successful run, Watchdog becomes enabled
    run_repo.add(RunResult(profile_id=p.id, status=RunStatus.SUCCESS, dry_run=False))
    win._on_selection_changed()
    assert win._action_watch.isEnabled()
    assert win._action_watch.toolTip() == tr("ui.actions.watch.tooltip")

    win.close()


def test_wizard_with_unpersisted_imported_profile(qtbot: object, tmp_path: Path) -> None:
    """Test that ProfileWizard handles an imported profile with id=None without error."""
    db_path = tmp_path / "imported_wizard.db"
    service = ProfileService(db_path=db_path)
    remote_service = MagicMock(spec=RemoteService)

    # Unpersisted profile (as produced by ScriptImporter)
    imported = SyncProfile(
        name="ImportedWorkDocs",
        side_a=Endpoint.local(str(tmp_path)),
        side_b=Endpoint.cloud("gdrive", "WorkDocs"),
        id=None,
    )

    wizard = ProfileWizard(
        service=service,
        remote_service=remote_service,
        profile=imported,
    )
    wizard.show()

    # Calling accept should save via add_profile (not update_profile)
    wizard.accept()

    assert wizard.saved_profile is not None
    assert wizard.saved_profile.id is not None
    assert wizard.saved_profile.name == "ImportedWorkDocs"
    assert wizard.saved_profile.side_b.remote == "gdrive"

    # Profile exists in the database
    persisted = service.get_profile(wizard.saved_profile.id)
    assert persisted is not None
    assert persisted.name == "ImportedWorkDocs"

    wizard.close()
