# Changelog

All notable changes to **Pontis** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-08

### Added
- **Conditional Login Autostart (Linux XDG):**
  - Optional XDG autostart management (`~/.config/autostart/io.github.lcazevedo.Pontis.desktop`) that starts Pontis automatically on system login only while at least one initialized profile has automation enabled, removing the entry when all profiles are set to Manual.
  - AppImage-aware `$APPIMAGE` command resolution with automatic path reconciliation on startup across relocated or updated AppImage builds, plus safe Flatpak/non-Linux detection.
  - Added `--minimized` / `--start-minimized` GUI launch flags to start directly in the system tray when automated profiles are active.
  - Synchronized global *Start Pontis in the system tray on system login* toggle in both **Preferences → Automation & Tray** and the **Automation** dialog (`Ctrl+W`), persisted via `start_on_login` in `settings.json` with complete `en` and `pt_BR` translations.

### Fixed
- **Single-Instance GUI & System Tray:**
  - Added `SingleInstanceGuard` (`QLockFile` + owner-restricted `QLocalServer` IPC) so launching Pontis again while it is running in the system tray activates the existing window instead of spawning duplicate processes, duplicate tray icons, and duplicate watchers.
  - Improved tray quit handling (`app.quit()`) and empty `%U` desktop launcher argument handling.

## [1.0.0] - 2026-12-04

### Added
- **Project Foundation & Architecture:**
  - Python 3.12 package layout (`src/pontis/`) licensed under `GPL-3.0-or-later` with SPDX headers across all source files.
  - Pure domain models (`SyncProfile`, `Endpoint`, `SyncOptions`, `Schedule`, `RunResult`) and `SchedulerBackend` extension protocol.
  - Versioned SQLite persistence via `sqlite3` (`PRAGMA user_version` migrations) and XDG paths via `platformdirs`.
- **rclone Sync Engine & CLI:**
  - Hybrid `rclone` locator (configured path, app bin directory, or `PATH`) enforcing minimum version `1.66.0`.
  - `RcloneAdapter` supporting `rclone bisync` (default) and one-way `rclone sync`, `--use-json-log` parsing, `--workdir` isolation per profile, `flock` per-profile locking, and `FORBIDDEN_EXTRA_FLAGS` / prefix protection.
  - First-run safety gate requiring a successful `--dry-run` before the first real sync, and explicit confirmation without automatic `--resync` after failures.
  - CLI subcommands: `pontis profile add|list|remove|export|import|import-script`, `pontis remote add|list|test|remove|import|password`, `pontis run`, and `pontis watch`.
- **Cloud Remotes Management:**
  - `RemoteService` managing an isolated `~/.config/pontis/rclone.conf` (`0600`), OAuth creation, connectivity tests, external `rclone.conf` import, and encrypted config password storage via system `keyring`.
- **Desktop GUI (PySide6):**
  - Main window with profiles table, empty state, Light/Dark/System themes, and live status indicators.
  - Step-by-step Profile Wizard (`QWizard`) with local and cloud directory browser (`rclone lsf --dirs-only`).
  - Advanced Options dialog (`--include`/`--exclude` filters, conflict policy, mass-deletion threshold, `--check-access`, `--bwlimit`, `--transfers`, free flags validator, and live shell command preview).
  - Asynchronous sync execution (`SyncWorker`), real-time `SyncProgressDialog`, `DryRunSummaryDialog`, and friendly mass-deletion safety confirmation (default threshold: 25 files).
  - Execution history viewer (`HistoryDialog`) with rotating run logs (`RunLogManager`), log export, and manual `--resync` recovery prompt.
  - Interactive `ConflictResolutionDialog` for `*.conflict1`/`*.conflict2` files on local and cloud endpoints.
  - Shell script importer, credential-free JSON profile import/export, and complete English (`en`) and Brazilian Portuguese (`pt_BR`) i18n catalog with live runtime language switching, persistent `settings.json`, `PreferencesDialog`, GitHub Releases update checker, keyboard shortcuts, and accessible high-contrast focus styles.
- **Unified Automation & System Tray:**
  - Single jargon-free **Automation** dialog (`Automation...` / `Ctrl+W`) with three modes: **Manual (default)**, **Automatic — real-time + cloud** (local file watching plus periodic cloud checks), and **Scheduled times only** (regular intervals, daily, or selected weekdays), plus a collapsible *Advanced options & live log* panel.
  - Human-readable automation summaries in the main table status column and system tray menu (including next scheduled check timestamp).
  - Continuous background automation with `QSystemTrayIcon`, configurable tray notifications, **Automation & Tray** preferences tab, smart close-to-tray behavior when automated profiles are active, and native `QPainter`-rendered icons.
  - Virgin-profile safety guard keeping Automation disabled until a profile completes at least one real sync (`dry_run=False`), plus sync-in-progress suppression, post-sync cooldown, and `*.partial` ignore rules in `WatchService`.
- **Security Hardening:**
  - Strict validation of extra flags across adapter, UI, JSON import, and script import (`FORBIDDEN_EXTRA_FLAGS`, `--rc-*` / `--dump-*` prefix blocks, control-character rejection).
  - Path-traversal protection on remote/local conflict resolution paths and `clean_subprocess_env` protection.
  - Atomic `0600` config writes (`0700` private directories) preserving `RCLONE_ENCRYPT_V0` encrypted configs via `rclone config create`.
  - HTTPS-only release URL validation against `github.com`, TLS 1.2+ and `SHA256SUMS` verification for `rclone` in CI/Docker/build scripts, and `0700`/`0600` permissions on local app data/logs/DB/settings.
- **Documentation & Voluntary Support:**
  - Bilingual documentation (`README.md`, `README.pt-BR.md`, user guides, Google `client_id` setup guide, FAQ, ADRs, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `THIRD_PARTY_LICENSES.md`).
  - Application screenshots generated with fictional profiles in `docs/screenshots/`.
  - `.github/FUNDING.yml` and discreet, non-intrusive voluntary support links (GitHub Sponsors, Ko-fi) in the status bar, Help menu, and About dialog.
- **Linux Packaging, Locale Default & CI/CD:**
  - Default language set to `"system"` (detects OS locale with English fallback), while allowing explicit `en` or `pt_BR` selection in Preferences.
  - Linux `x86_64` AppImage packaging via PyInstaller (`onedir`, without bundling `rclone`) with embedded `gh-releases-zsync` metadata and `.AppImage.zsync` delta updates, desktop entry, SVG/PNG icons, AppStream metadata, `clean_subprocess_env` guard for external `rclone`, starter Flatpak manifest, and clean Docker verification without Python.
  - GitHub Actions CI (`ruff`, `mypy`, `pytest`, AppImage build + smoke test), tag-triggered automated GitHub Releases (`v*`), issue/PR templates, and Dependabot.

[Unreleased]: https://github.com/lcazevedo/pontis/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/lcazevedo/pontis/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/lcazevedo/pontis/releases/tag/v1.0.0
