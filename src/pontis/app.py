# SPDX-License-Identifier: GPL-3.0-or-later
"""Application bootstrap: CLI when subcommands are given, otherwise the main window."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pontis.ui.main_window import MainWindow

_GUI_MINIMIZED_FLAGS = frozenset({"--minimized", "--start-minimized"})


def parse_gui_args(argv: Sequence[str]) -> tuple[bool, bool]:
    """Classify command-line arguments as GUI startup vs CLI subcommands.

    Returns ``(is_gui, start_minimized)``. Empty arguments (including empty ``%U``
    placeholders from desktop launchers) or only recognized minimized-startup
    flags launch the GUI; everything else dispatches to CLI.
    """
    cleaned = [arg for arg in argv if arg]
    if not cleaned:
        return (True, False)
    if all(arg in _GUI_MINIMIZED_FLAGS for arg in cleaned):
        return (True, True)
    return (False, False)


def create_window(db_path: Path | None = None) -> MainWindow:
    """Create and configure the Pontis main window."""
    from pontis.infra.settings import load_settings
    from pontis.ui.main_window import MainWindow

    settings = load_settings()
    custom_rclone = settings.rclone_path if settings.rclone_path else None
    return MainWindow(
        db_path=db_path,
        rclone_binary=custom_rclone,
        check_updates_on_startup=settings.check_updates_on_startup,
    )


def main() -> int:
    """Dispatch to the CLI if arguments were given, else run the Qt application."""
    is_gui, start_minimized = parse_gui_args(sys.argv[1:])
    if not is_gui:
        # If the user passed CLI subcommands (e.g. profile, run, remote), run the CLI
        from pontis.cli import main as cli_main

        return cli_main(sys.argv[1:])

    from PySide6.QtWidgets import QApplication

    from pontis.i18n import set_language
    from pontis.infra.settings import load_settings
    from pontis.ui.icons import get_app_icon
    from pontis.ui.single_instance import SingleInstanceGuard
    from pontis.ui.theme import ThemeMode, apply_theme

    settings = load_settings()
    set_language(settings.language)

    app = QApplication([sys.argv[0]])
    app.setApplicationName("pontis")
    app.setDesktopFileName("io.github.lcazevedo.Pontis")
    app.setWindowIcon(get_app_icon())
    if settings.theme:
        try:
            apply_theme(app, ThemeMode(settings.theme))
        except ValueError:
            apply_theme(app, ThemeMode.SYSTEM)

    guard = SingleInstanceGuard()
    if not guard.acquire():
        guard.notify_existing(show_window=not start_minimized)
        return 0

    window = create_window()
    guard.activation_requested.connect(window.activate_from_external_launch)
    app.aboutToQuit.connect(guard.release)

    if start_minimized and window.can_start_minimized():
        window.start_minimized_to_tray()
    else:
        window.show()
    try:
        return app.exec()
    finally:
        guard.release()
