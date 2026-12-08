# SPDX-License-Identifier: GPL-3.0-or-later
"""Unified Automation dialog (real-time Watchdog + periodic cloud/scheduled checks)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTime, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from pontis.domain.models import Schedule, ScheduleKind
from pontis.i18n import tr
from pontis.services.watch_service import ProfileWatchError, WatchService
from pontis.ui.icons import get_icon
from pontis.ui.sync_worker import SyncWorker

if TYPE_CHECKING:
    from pontis.domain.models import RunResult, SyncProfile
    from pontis.infra.rclone_adapter import AdapterOutcome
    from pontis.services.run_service import RunService
    from pontis.ui.background_watch import BackgroundWatchController


def _format_interval_unit(minutes: int) -> str:
    if minutes >= 60 and minutes % 60 == 0:
        return tr("ui.automation.unit.hour", n=minutes // 60)
    return tr("ui.automation.unit.min", n=minutes)


def format_schedule_summary(schedule: Schedule) -> str:
    """Return a concise, human-friendly localized summary for ``schedule``."""
    if schedule.kind is ScheduleKind.MANUAL:
        return tr("ui.automation.summary.manual")

    if schedule.kind is ScheduleKind.AUTOMATIC:
        if schedule.interval_minutes is None:
            return tr("ui.automation.summary.auto_local")
        return tr(
            "ui.automation.summary.auto_interval",
            interval=_format_interval_unit(schedule.interval_minutes),
        )

    if schedule.frequency == "daily":
        return tr("ui.automation.summary.daily", time=schedule.time_of_day)
    if schedule.frequency == "weekly":
        return tr("ui.automation.summary.weekly", time=schedule.time_of_day)

    minutes = schedule.interval_minutes if schedule.interval_minutes is not None else 15
    return tr("ui.automation.summary.interval", interval=_format_interval_unit(minutes))


class _WatchEventBridge(QObject):
    """Bridge for safely dispatching events from worker threads to the Qt GUI."""

    file_changed = Signal(str, str)
    sync_requested = Signal()


class WatchDialog(QDialog):
    """Unified Automation dialog (or standalone Watchdog dialog in legacy mode)."""

    def __init__(
        self,
        profile: SyncProfile,
        run_service: RunService,
        watch_service: WatchService | None = None,
        parent: QWidget | None = None,
        *,
        watch_controller: BackgroundWatchController | None = None,
        on_save_automation: Callable[[SyncProfile, Schedule, float, bool], None] | None = None,
        on_persist_watch: Callable[[SyncProfile, bool, float], None] | None = None,
        start_on_login: bool | None = None,
        autostart_supported: bool = True,
        on_start_on_login_changed: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.profile = profile
        self.run_service = run_service
        self._controller = watch_controller
        self._on_save_automation = on_save_automation
        self._on_persist_watch = on_persist_watch
        self._initial_start_on_login = start_on_login
        self._autostart_supported = autostart_supported
        self._on_start_on_login_changed = on_start_on_login_changed
        self._chk_start_on_login: QCheckBox | None = None
        self._lbl_start_on_login_hint: QLabel | None = None

        if watch_controller is not None:
            self.watch_service = watch_controller.watch_service
            self._owned_watch_service = False
        else:
            self.watch_service = watch_service if watch_service is not None else WatchService()
            self._owned_watch_service = watch_service is None

        self._bridge = _WatchEventBridge()
        self._bridge.file_changed.connect(self._on_file_changed)
        self._bridge.sync_requested.connect(self._on_sync_requested)

        self._worker: SyncWorker | None = None
        self._is_watching = False
        self._pending_sync_after_finish = False
        self._controller_connected = False

        if self._controller is not None:
            self.setWindowTitle(tr("ui.dialog.automation.title", name=self.profile.name))
            self.resize(660, 480)
            self.setWindowIcon(get_icon("system-search"))
            self._init_automation_ui()
            self._sync_initial_controller_state()
        else:
            self.setWindowTitle(tr("ui.dialog.watch.title", name=self.profile.name))
            self.resize(700, 480)
            self.setWindowIcon(get_icon("system-search"))
            self._init_standalone_ui()
            self._check_watchable()

    @property
    def _profile_key(self) -> int:
        return self.profile.id if self.profile.id is not None else hash(self.profile.name)

    # ------------------------------------------------------------------
    # Unified Automation UI (used when watch_controller is provided)
    # ------------------------------------------------------------------

    def _init_automation_ui(self) -> None:
        """Construct the clean, user-friendly Automation configuration UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Header
        header_layout = QHBoxLayout()
        icon_label = QLabel(self)
        icon_label.setPixmap(get_icon("system-search").pixmap(34, 34))
        header_layout.addWidget(icon_label)

        info_layout = QVBoxLayout()
        title_label = QLabel(f"<b>{self.profile.name}</b>", self)
        desc_label = QLabel(tr("ui.dialog.automation.description"), self)
        desc_label.setWordWrap(True)
        info_layout.addWidget(title_label)
        info_layout.addWidget(desc_label)
        header_layout.addLayout(info_layout, 1)
        layout.addLayout(header_layout)

        # Mode selection group
        mode_group = QGroupBox(tr("ui.dialog.automation.mode_group"), self)
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setSpacing(10)

        self._mode_btn_group = QButtonGroup(self)

        # 1. Manual
        self._rb_manual = QRadioButton(tr("ui.dialog.automation.mode_manual"), mode_group)
        self._mode_btn_group.addButton(self._rb_manual)
        mode_layout.addWidget(self._rb_manual)

        lbl_manual_desc = QLabel(tr("ui.dialog.automation.mode_manual_desc"), mode_group)
        lbl_manual_desc.setWordWrap(True)
        lbl_manual_desc.setStyleSheet("color: #64748b; font-size: 9pt; margin-left: 22px;")
        mode_layout.addWidget(lbl_manual_desc)

        # 2. Automatic (real-time + periodic cloud check)
        self._rb_automatic = QRadioButton(tr("ui.dialog.automation.mode_automatic"), mode_group)
        self._mode_btn_group.addButton(self._rb_automatic)
        mode_layout.addWidget(self._rb_automatic)

        lbl_auto_desc = QLabel(tr("ui.dialog.automation.mode_automatic_desc"), mode_group)
        lbl_auto_desc.setWordWrap(True)
        lbl_auto_desc.setStyleSheet("color: #64748b; font-size: 9pt; margin-left: 22px;")
        mode_layout.addWidget(lbl_auto_desc)

        self._auto_subpanel = QWidget(mode_group)
        auto_sub_layout = QHBoxLayout(self._auto_subpanel)
        auto_sub_layout.setContentsMargins(22, 0, 0, 0)
        auto_sub_layout.addWidget(QLabel(tr("ui.dialog.automation.cloud_check_label"), self))

        self._combo_cloud_interval = QComboBox(self._auto_subpanel)
        self._combo_cloud_interval.addItem(tr("ui.dialog.automation.interval_minutes", n=5), 5)
        self._combo_cloud_interval.addItem(tr("ui.dialog.automation.interval_minutes", n=15), 15)
        self._combo_cloud_interval.addItem(tr("ui.dialog.automation.interval_minutes", n=30), 30)
        self._combo_cloud_interval.addItem(tr("ui.dialog.automation.interval_hours", n=1), 60)
        self._combo_cloud_interval.addItem(tr("ui.dialog.automation.interval_hours", n=2), 120)
        self._combo_cloud_interval.addItem(tr("ui.dialog.automation.cloud_check_local_only"), None)
        auto_sub_layout.addWidget(self._combo_cloud_interval, 1)
        mode_layout.addWidget(self._auto_subpanel)

        self._lbl_auto_unavailable = QLabel(
            tr("ui.dialog.automation.mode_automatic_unavailable"), mode_group
        )
        self._lbl_auto_unavailable.setWordWrap(True)
        self._lbl_auto_unavailable.setStyleSheet(
            "color: #d97706; font-size: 9pt; margin-left: 22px;"
        )
        mode_layout.addWidget(self._lbl_auto_unavailable)

        # 3. Scheduled times only
        self._rb_scheduled = QRadioButton(tr("ui.dialog.automation.mode_scheduled"), mode_group)
        self._mode_btn_group.addButton(self._rb_scheduled)
        mode_layout.addWidget(self._rb_scheduled)

        lbl_sched_desc = QLabel(tr("ui.dialog.automation.mode_scheduled_desc"), mode_group)
        lbl_sched_desc.setWordWrap(True)
        lbl_sched_desc.setStyleSheet("color: #64748b; font-size: 9pt; margin-left: 22px;")
        mode_layout.addWidget(lbl_sched_desc)

        self._sched_subpanel = QWidget(mode_group)
        sched_form = QFormLayout(self._sched_subpanel)
        sched_form.setContentsMargins(22, 0, 0, 0)

        self._combo_frequency = QComboBox(self._sched_subpanel)
        self._combo_frequency.addItem(tr("ui.dialog.automation.freq_interval"), "interval")
        self._combo_frequency.addItem(tr("ui.dialog.automation.freq_daily"), "daily")
        self._combo_frequency.addItem(tr("ui.dialog.automation.freq_weekly"), "weekly")
        self._combo_frequency.currentIndexChanged.connect(self._update_mode_controls)
        sched_form.addRow(tr("ui.dialog.automation.frequency_label"), self._combo_frequency)

        self._sched_interval_row = QWidget(self._sched_subpanel)
        interval_layout = QHBoxLayout(self._sched_interval_row)
        interval_layout.setContentsMargins(0, 0, 0, 0)
        self._combo_sched_interval = QComboBox(self._sched_interval_row)
        for mins, key in (
            (5, "ui.dialog.automation.interval_minutes"),
            (15, "ui.dialog.automation.interval_minutes"),
            (30, "ui.dialog.automation.interval_minutes"),
        ):
            self._combo_sched_interval.addItem(tr(key, n=mins), mins)
        for hours in (1, 2, 6, 12):
            self._combo_sched_interval.addItem(
                tr("ui.dialog.automation.interval_hours", n=hours), hours * 60
            )
        interval_layout.addWidget(self._combo_sched_interval, 1)
        self._lbl_every = QLabel(tr("ui.dialog.automation.every_label"), self._sched_subpanel)
        sched_form.addRow(self._lbl_every, self._sched_interval_row)

        self._time_edit = QTimeEdit(self._sched_subpanel)
        self._time_edit.setDisplayFormat("HH:mm")
        self._lbl_time = QLabel(tr("ui.dialog.automation.time_label"), self._sched_subpanel)
        sched_form.addRow(self._lbl_time, self._time_edit)

        self._weekdays_widget = QWidget(self._sched_subpanel)
        days_layout = QHBoxLayout(self._weekdays_widget)
        days_layout.setContentsMargins(0, 0, 0, 0)
        self._weekday_checks: list[QCheckBox] = []
        for idx in range(7):
            chk = QCheckBox(tr(f"ui.dialog.automation.weekday_{idx}"), self._weekdays_widget)
            self._weekday_checks.append(chk)
            days_layout.addWidget(chk)
        days_layout.addStretch()
        self._lbl_weekdays = QLabel(tr("ui.dialog.automation.weekdays_label"), self._sched_subpanel)
        sched_form.addRow(self._lbl_weekdays, self._weekdays_widget)

        mode_layout.addWidget(self._sched_subpanel)
        layout.addWidget(mode_group)

        if self._initial_start_on_login is not None:
            self._chk_start_on_login = QCheckBox(tr("ui.dialog.automation.start_on_login"), self)
            self._chk_start_on_login.setChecked(bool(self._initial_start_on_login))
            self._chk_start_on_login.setToolTip(tr("ui.dialog.automation.start_on_login_tooltip"))
            self._chk_start_on_login.setAccessibleName(tr("ui.dialog.automation.start_on_login"))
            layout.addWidget(self._chk_start_on_login)

            hint_key = (
                "ui.dialog.automation.start_on_login_hint"
                if self._autostart_supported
                else "ui.dialog.automation.start_on_login_unsupported"
            )
            self._lbl_start_on_login_hint = QLabel(tr(hint_key), self)
            self._lbl_start_on_login_hint.setWordWrap(True)
            hint_color = "#64748b" if self._autostart_supported else "#d97706"
            self._lbl_start_on_login_hint.setStyleSheet(
                f"color: {hint_color}; font-size: 9pt; margin-left: 22px;"
            )
            layout.addWidget(self._lbl_start_on_login_hint)

        # Status + next run bar
        status_row = QHBoxLayout()
        status_row.addWidget(QLabel(f"<b>{tr('ui.dialog.watch.status_label')}</b>", self))
        self._status_label = QLabel(self)
        status_row.addWidget(self._status_label, 1)
        layout.addLayout(status_row)

        self._next_run_label = QLabel(self)
        self._next_run_label.setStyleSheet("color: #64748b; font-size: 9pt;")
        layout.addWidget(self._next_run_label)

        # Collapsible advanced & live log section
        self._btn_advanced_toggle = QPushButton(
            tr("ui.dialog.automation.advanced_toggle_show"), self
        )
        self._btn_advanced_toggle.setFlat(True)
        self._btn_advanced_toggle.setStyleSheet("text-align: left; font-weight: 500;")
        self._btn_advanced_toggle.clicked.connect(self._on_toggle_advanced)
        layout.addWidget(self._btn_advanced_toggle)

        self._advanced_panel = QWidget(self)
        adv_layout = QVBoxLayout(self._advanced_panel)
        adv_layout.setContentsMargins(0, 4, 0, 0)
        adv_layout.setSpacing(8)

        adv_form = QFormLayout()
        watchable = WatchService.get_watchable_paths(self.profile)
        paths_str = (
            ", ".join(str(p) for p in watchable) if watchable else tr("ui.dialog.watch.none")
        )
        self._paths_display = QLabel(f"<code>{paths_str}</code>", self._advanced_panel)
        self._paths_display.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        adv_form.addRow(tr("ui.dialog.watch.folder_label"), self._paths_display)

        self._debounce_spin = QDoubleSpinBox(self._advanced_panel)
        self._debounce_spin.setRange(0.5, 300.0)
        self._debounce_spin.setSingleStep(1.0)
        self._debounce_spin.setValue(self.profile.options.watch_debounce_seconds)
        self._debounce_spin.setSuffix(f" {tr('ui.dialog.watch.seconds')}")
        self._debounce_spin.setToolTip(tr("ui.dialog.watch.debounce_tooltip"))
        adv_form.addRow(tr("ui.dialog.watch.debounce_label"), self._debounce_spin)

        self._dry_run_check = QCheckBox(tr("ui.dialog.watch.dry_run_label"), self._advanced_panel)
        self._dry_run_check.setToolTip(tr("ui.dialog.watch.dry_run_tooltip"))
        adv_form.addRow("", self._dry_run_check)
        adv_layout.addLayout(adv_form)

        log_header_layout = QHBoxLayout()
        log_header_layout.addWidget(QLabel(f"<b>{tr('ui.dialog.watch.events_log')}</b>", self))
        log_header_layout.addStretch()
        self._btn_clear_log = QPushButton(tr("ui.dialog.watch.clear_log"), self._advanced_panel)
        self._btn_clear_log.clicked.connect(self._on_clear_log)
        log_header_layout.addWidget(self._btn_clear_log)
        adv_layout.addLayout(log_header_layout)

        self._log_text = QTextEdit(self._advanced_panel)
        self._log_text.setReadOnly(True)
        self._log_text.setMinimumHeight(140)
        self._log_text.setStyleSheet(
            "font-family: monospace; font-size: 11px; background-color: palette(base);"
        )
        adv_layout.addWidget(self._log_text, 1)

        self._advanced_panel.setVisible(False)
        layout.addWidget(self._advanced_panel, 1)

        # Bottom action buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self._btn_save_apply = QPushButton(
            get_icon("document-save"), tr("ui.dialog.automation.save_apply"), self
        )
        self._btn_save_apply.setDefault(True)
        self._btn_save_apply.clicked.connect(self._on_save_and_apply)
        btn_layout.addWidget(self._btn_save_apply)

        self._btn_close = QPushButton(tr("ui.dialog.watch.close"), self)
        self._btn_close.clicked.connect(self.reject)
        btn_layout.addWidget(self._btn_close)
        layout.addLayout(btn_layout)

        # Connect mode radio toggles and load initial values
        self._rb_manual.toggled.connect(self._update_mode_controls)
        self._rb_automatic.toggled.connect(self._update_mode_controls)
        self._rb_scheduled.toggled.connect(self._update_mode_controls)

        self._load_schedule_values()
        self._update_mode_controls()
        self._refresh_automation_status_label()

    def _can_use_local_watch(self) -> bool:
        return bool(
            WatchService.supports_local_watch(self.profile)
            and WatchService.get_watchable_paths(self.profile)
        )

    def _load_schedule_values(self) -> None:
        can_local = self._can_use_local_watch()
        self._rb_automatic.setEnabled(can_local)
        self._lbl_auto_unavailable.setVisible(not can_local)

        schedule = self.profile.schedule
        if schedule.kind is ScheduleKind.MANUAL and self.profile.options.watch_enabled:
            schedule = Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=None)

        if schedule.kind is ScheduleKind.AUTOMATIC and can_local:
            self._rb_automatic.setChecked(True)
            idx = self._combo_cloud_interval.findData(schedule.interval_minutes)
            self._combo_cloud_interval.setCurrentIndex(idx if idx >= 0 else 1)
        elif schedule.kind is ScheduleKind.SCHEDULED or (
            schedule.kind is ScheduleKind.AUTOMATIC and not can_local
        ):
            self._rb_scheduled.setChecked(True)
            freq_idx = self._combo_frequency.findData(schedule.frequency)
            self._combo_frequency.setCurrentIndex(freq_idx if freq_idx >= 0 else 0)
            mins = schedule.interval_minutes if schedule.interval_minutes is not None else 15
            int_idx = self._combo_sched_interval.findData(mins)
            self._combo_sched_interval.setCurrentIndex(int_idx if int_idx >= 0 else 1)
            qtime = QTime.fromString(schedule.time_of_day, "HH:mm")
            self._time_edit.setTime(qtime if qtime.isValid() else QTime(22, 0))
            for day_idx, chk in enumerate(self._weekday_checks):
                chk.setChecked(day_idx in schedule.weekdays)
        else:
            self._rb_manual.setChecked(True)
            # Sensible defaults when user switches into Automatic/Scheduled
            idx = self._combo_cloud_interval.findData(15)
            self._combo_cloud_interval.setCurrentIndex(idx if idx >= 0 else 1)
            sched_idx = self._combo_sched_interval.findData(60)
            self._combo_sched_interval.setCurrentIndex(sched_idx if sched_idx >= 0 else 3)
            self._time_edit.setTime(QTime(22, 0))
            self._weekday_checks[0].setChecked(True)

    def _update_mode_controls(self) -> None:
        is_auto = self._rb_automatic.isChecked() and self._rb_automatic.isEnabled()
        is_sched = self._rb_scheduled.isChecked()

        self._auto_subpanel.setVisible(is_auto)
        self._sched_subpanel.setVisible(is_sched)

        if is_sched:
            freq = str(self._combo_frequency.currentData() or "interval")
            show_interval = freq == "interval"
            show_time = freq in ("daily", "weekly")
            show_days = freq == "weekly"

            self._lbl_every.setVisible(show_interval)
            self._sched_interval_row.setVisible(show_interval)
            self._lbl_time.setVisible(show_time)
            self._time_edit.setVisible(show_time)
            self._lbl_weekdays.setVisible(show_days)
            self._weekdays_widget.setVisible(show_days)

        if self._chk_start_on_login is not None:
            self._chk_start_on_login.setEnabled((is_auto or is_sched) and self._autostart_supported)

    def _on_toggle_advanced(self) -> None:
        visible = not self._advanced_panel.isVisible()
        self._advanced_panel.setVisible(visible)
        self._btn_advanced_toggle.setText(
            tr(
                "ui.dialog.automation.advanced_toggle_hide"
                if visible
                else "ui.dialog.automation.advanced_toggle_show"
            )
        )
        if visible:
            self.resize(max(self.width(), 680), max(self.height(), 640))

    def _refresh_automation_status_label(self) -> None:
        if self._controller is None:
            return
        pid = self._profile_key
        if self._controller.is_syncing(pid):
            self._status_label.setText(tr("ui.dialog.watch.status_syncing"))
            self._status_label.setStyleSheet("font-weight: bold; color: #2563eb;")
        elif self._controller.is_automated(pid):
            eff = self._controller.effective_schedule(pid) or self.profile.schedule
            summary = format_schedule_summary(eff)
            self._status_label.setText(tr("ui.dialog.automation.status_active", summary=summary))
            self._status_label.setStyleSheet("font-weight: bold; color: #16a34a;")
        else:
            self._status_label.setText(tr("ui.dialog.automation.status_manual"))
            self._status_label.setStyleSheet("font-weight: bold; color: gray;")

        nxt = self._controller.next_run_time(pid)
        if nxt is not None:
            self._next_run_label.setText(
                tr("ui.dialog.automation.next_run", time=nxt.strftime("%Y-%m-%d %H:%M"))
            )
            self._next_run_label.setVisible(True)
        else:
            self._next_run_label.setVisible(False)

    def build_schedule(self) -> Schedule:
        """Build a :class:`Schedule` object from the current dialog selections."""
        if self._rb_automatic.isChecked() and self._rb_automatic.isEnabled():
            raw_cloud = self._combo_cloud_interval.currentData()
            interval = int(raw_cloud) if raw_cloud is not None else None
            return Schedule(kind=ScheduleKind.AUTOMATIC, interval_minutes=interval)

        if self._rb_scheduled.isChecked():
            freq = str(self._combo_frequency.currentData() or "interval")
            if freq == "interval":
                raw_sched = self._combo_sched_interval.currentData()
                mins = int(raw_sched) if raw_sched is not None else 15
                return Schedule(
                    kind=ScheduleKind.SCHEDULED,
                    frequency="interval",
                    interval_minutes=mins,
                )
            time_str = self._time_edit.time().toString("HH:mm")
            if freq == "daily":
                return Schedule(
                    kind=ScheduleKind.SCHEDULED,
                    frequency="daily",
                    time_of_day=time_str,
                )
            days = tuple(idx for idx, chk in enumerate(self._weekday_checks) if chk.isChecked())
            return Schedule(
                kind=ScheduleKind.SCHEDULED,
                frequency="weekly",
                time_of_day=time_str,
                weekdays=days,
            )

        return Schedule(kind=ScheduleKind.MANUAL)

    def _on_save_and_apply(self) -> None:
        try:
            schedule = self.build_schedule()
        except ValueError:
            QMessageBox.warning(
                self,
                tr("ui.dialog.automation.title", name=self.profile.name),
                tr("ui.dialog.automation.weekday_required"),
            )
            return

        debounce = self._debounce_spin.value()
        is_dry = self._dry_run_check.isChecked()

        if self._on_save_automation is not None:
            try:
                self._on_save_automation(self.profile, schedule, debounce, is_dry)
            except ProfileWatchError as err:
                QMessageBox.warning(
                    self, tr("ui.dialog.automation.title", name=self.profile.name), str(err)
                )
                return
            except Exception as err:
                QMessageBox.critical(
                    self, tr("ui.dialog.automation.title", name=self.profile.name), str(err)
                )
                return
        elif self._controller is not None:
            from pontis.domain.models import SyncOptions

            opts_data = self.profile.options.to_dict()
            opts_data["watch_enabled"] = schedule.uses_watchdog()
            opts_data["watch_debounce_seconds"] = float(debounce)
            self.profile.options = SyncOptions.from_dict(opts_data)
            self.profile.schedule = schedule
            try:
                self._controller.apply_automation(self.profile, dry_run=is_dry)
            except ProfileWatchError as err:
                QMessageBox.warning(
                    self, tr("ui.dialog.automation.title", name=self.profile.name), str(err)
                )
                return
            except Exception as err:
                QMessageBox.critical(
                    self, tr("ui.dialog.automation.title", name=self.profile.name), str(err)
                )
                return
            if self._on_persist_watch is not None:
                self._on_persist_watch(self.profile, schedule.uses_watchdog(), debounce)

        if (
            self._chk_start_on_login is not None
            and self._on_start_on_login_changed is not None
            and self._chk_start_on_login.isEnabled()
        ):
            self._on_start_on_login_changed(self._chk_start_on_login.isChecked())

        self.accept()

    def _sync_initial_controller_state(self) -> None:
        """Connect to controller signals and populate live logs."""
        if self._controller is None:
            return

        self._controller.log_appended.connect(self._on_controller_log)
        self._controller.sync_started.connect(self._on_controller_sync_started)
        self._controller.sync_finished.connect(self._on_controller_sync_finished)
        self._controller.sync_error.connect(self._on_controller_sync_error)
        self._controller.watching_changed.connect(self._on_controller_watching_changed)
        self._controller_connected = True

        pid = self._profile_key
        for line in self._controller.get_logs(pid):
            self._log_text.append(line)

        self._is_watching = self._controller.is_automated(pid)
        self._refresh_automation_status_label()

    def _disconnect_controller(self) -> None:
        """Disconnect signal handlers from the shared controller."""
        if self._controller is None or not self._controller_connected:
            return
        self._controller_connected = False
        self._controller.log_appended.disconnect(self._on_controller_log)
        self._controller.sync_started.disconnect(self._on_controller_sync_started)
        self._controller.sync_finished.disconnect(self._on_controller_sync_finished)
        self._controller.sync_error.disconnect(self._on_controller_sync_error)
        self._controller.watching_changed.disconnect(self._on_controller_watching_changed)

    def _on_controller_log(self, profile_id: int, line: str) -> None:
        if profile_id == self._profile_key:
            self._log_text.append(line)

    def _on_controller_sync_started(self, profile_id: int, _name: str) -> None:
        if profile_id == self._profile_key:
            self._refresh_automation_status_label()

    def _on_controller_sync_finished(self, profile_id: int, _name: str, _result: object) -> None:
        if profile_id == self._profile_key:
            self._refresh_automation_status_label()

    def _on_controller_sync_error(self, profile_id: int, _name: str, _err: str) -> None:
        if profile_id == self._profile_key:
            self._refresh_automation_status_label()

    def _on_controller_watching_changed(self) -> None:
        if self._controller is None:
            return
        self._is_watching = self._controller.is_automated(self._profile_key)
        self._refresh_automation_status_label()

    # ------------------------------------------------------------------
    # Standalone Watchdog UI (legacy mode when watch_controller is None)
    # ------------------------------------------------------------------

    def _init_standalone_ui(self) -> None:
        """Construct dialog widgets for standalone Watchdog testing/use."""
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        header_layout = QHBoxLayout()
        icon_label = QLabel(self)
        icon_label.setPixmap(get_icon("system-search").pixmap(36, 36))
        header_layout.addWidget(icon_label)

        info_layout = QVBoxLayout()
        title_label = QLabel(f"<b>{self.profile.name}</b>", self)
        self._desc_label = QLabel(tr("ui.dialog.watch.description"), self)
        self._desc_label.setWordWrap(True)
        info_layout.addWidget(title_label)
        info_layout.addWidget(self._desc_label)
        header_layout.addLayout(info_layout, 1)
        layout.addLayout(header_layout)

        form_layout = QFormLayout()

        watchable = WatchService.get_watchable_paths(self.profile)
        paths_str = (
            ", ".join(str(p) for p in watchable) if watchable else tr("ui.dialog.watch.none")
        )
        self._paths_display = QLabel(f"<code>{paths_str}</code>", self)
        self._paths_display.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form_layout.addRow(tr("ui.dialog.watch.folder_label"), self._paths_display)

        self._debounce_spin = QDoubleSpinBox(self)
        self._debounce_spin.setRange(0.5, 300.0)
        self._debounce_spin.setSingleStep(1.0)
        self._debounce_spin.setValue(self.profile.options.watch_debounce_seconds)
        self._debounce_spin.setSuffix(f" {tr('ui.dialog.watch.seconds')}")
        self._debounce_spin.setToolTip(tr("ui.dialog.watch.debounce_tooltip"))
        form_layout.addRow(tr("ui.dialog.watch.debounce_label"), self._debounce_spin)

        self._dry_run_check = QCheckBox(tr("ui.dialog.watch.dry_run_label"), self)
        self._dry_run_check.setToolTip(tr("ui.dialog.watch.dry_run_tooltip"))
        form_layout.addRow("", self._dry_run_check)

        self._status_label = QLabel(tr("ui.dialog.watch.status_idle"), self)
        self._status_label.setStyleSheet("font-weight: bold; color: gray;")
        form_layout.addRow(tr("ui.dialog.watch.status_label"), self._status_label)

        layout.addLayout(form_layout)

        log_header_layout = QHBoxLayout()
        log_title = QLabel(f"<b>{tr('ui.dialog.watch.events_log')}</b>", self)
        log_header_layout.addWidget(log_title)
        log_header_layout.addStretch()

        self._btn_clear_log = QPushButton(tr("ui.dialog.watch.clear_log"), self)
        self._btn_clear_log.clicked.connect(self._on_clear_log)
        log_header_layout.addWidget(self._btn_clear_log)
        layout.addLayout(log_header_layout)

        self._log_text = QTextEdit(self)
        self._log_text.setReadOnly(True)
        self._log_text.setStyleSheet(
            "font-family: monospace; font-size: 11px; background-color: palette(base);"
        )
        layout.addWidget(self._log_text, 1)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self._btn_toggle = QPushButton(
            get_icon("media-playback-start"), tr("ui.dialog.watch.start"), self
        )
        self._btn_toggle.clicked.connect(self._on_toggle_watch)
        btn_layout.addWidget(self._btn_toggle)

        self._btn_close = QPushButton(tr("ui.dialog.watch.close"), self)
        self._btn_close.clicked.connect(self.close)
        btn_layout.addWidget(self._btn_close)

        layout.addLayout(btn_layout)

    def _check_watchable(self) -> None:
        """Verify if there are local folders available to observe (standalone mode)."""
        watchable = WatchService.get_watchable_paths(self.profile)
        if not watchable:
            self._btn_toggle.setEnabled(False)
            self._append_log(tr("ui.dialog.watch.no_local_folder_warning"))

    def _append_log(self, text: str) -> None:
        """Append a timestamped line to the log window."""
        now = datetime.now().strftime("%H:%M:%S")
        self._log_text.append(f"[{now}] {text}")

    def _on_clear_log(self) -> None:
        """Clear log contents."""
        self._log_text.clear()
        if self._controller is not None:
            self._controller.clear_logs(self._profile_key)

    def _on_toggle_watch(self) -> None:
        """Start or stop the watchdog observer (standalone mode)."""
        if self._is_watching:
            self._stop_watching_standalone()
        else:
            self._start_watching_standalone()

    def _start_watching_standalone(self) -> None:
        try:
            folders = self.watch_service.start_watching(
                self.profile,
                debounce_seconds=self._debounce_spin.value(),
                on_change=lambda etype, path: self._bridge.file_changed.emit(etype, path),
                on_sync_triggered=lambda _p: self._bridge.sync_requested.emit(),
            )
        except ProfileWatchError as err:
            QMessageBox.warning(self, tr("ui.dialog.watch.title", name=self.profile.name), str(err))
            return
        except Exception as err:
            QMessageBox.critical(
                self, tr("ui.dialog.watch.title", name=self.profile.name), str(err)
            )
            return

        self._is_watching = True
        self._debounce_spin.setEnabled(False)
        self._dry_run_check.setEnabled(False)
        self._btn_toggle.setText(tr("ui.dialog.watch.stop"))
        self._btn_toggle.setIcon(get_icon("media-playback-stop"))
        self._status_label.setText(tr("ui.dialog.watch.status_watching"))
        self._status_label.setStyleSheet("font-weight: bold; color: green;")

        folder_names = ", ".join(f.name for f in folders)
        self._append_log(tr("ui.dialog.watch.started_log", folders=folder_names))

    def _stop_watching_standalone(self) -> None:
        self.watch_service.stop_watching(self._profile_key)
        self._is_watching = False
        self._debounce_spin.setEnabled(True)
        self._dry_run_check.setEnabled(True)
        self._btn_toggle.setText(tr("ui.dialog.watch.start"))
        self._btn_toggle.setIcon(get_icon("media-playback-start"))
        self._status_label.setText(tr("ui.dialog.watch.status_idle"))
        self._status_label.setStyleSheet("font-weight: bold; color: gray;")
        self._append_log(tr("ui.dialog.watch.stopped_log"))

    def _on_file_changed(self, event_type: str, path: str) -> None:
        """Handle detected change in local directory (standalone mode)."""
        self._append_log(tr("ui.dialog.watch.change_detected", type=event_type, path=path))

    def _on_sync_requested(self) -> None:
        """Handle trigger from debounce timer: run synchronization (standalone mode)."""
        if self._worker is not None and self._worker.isRunning():
            self._pending_sync_after_finish = True
            self._append_log(tr("ui.dialog.watch.sync_queued_busy"))
            return

        is_dry = self._dry_run_check.isChecked()
        self._append_log(tr("ui.dialog.watch.sync_starting", mode="(dry-run)" if is_dry else ""))
        self._status_label.setText(tr("ui.dialog.watch.status_syncing"))
        self._status_label.setStyleSheet("font-weight: bold; color: blue;")

        self.watch_service.notify_sync_started(self._profile_key)
        self._worker = SyncWorker(
            profile=self.profile,
            run_service=self.run_service,
            dry_run=is_dry,
            parent=self,
        )
        self._worker.finished_signal.connect(self._on_sync_finished)
        self._worker.error_signal.connect(self._on_sync_error)
        self._worker.start()

    def _on_sync_finished(self, result: RunResult, outcome: AdapterOutcome | None) -> None:
        """Worker completed synchronization (standalone mode)."""
        self.watch_service.notify_sync_finished(self._profile_key)
        self._worker = None
        status = result.status.value if result else "finished"
        self._append_log(
            tr(
                "ui.dialog.watch.sync_finished",
                status=status,
                transferred=result.files_transferred if result else 0,
                deleted=result.files_deleted if result else 0,
            )
        )

        if self._is_watching:
            self._status_label.setText(tr("ui.dialog.watch.status_watching"))
            self._status_label.setStyleSheet("font-weight: bold; color: green;")
        else:
            self._status_label.setText(tr("ui.dialog.watch.status_idle"))
            self._status_label.setStyleSheet("font-weight: bold; color: gray;")

        if self._pending_sync_after_finish and self._is_watching:
            self._pending_sync_after_finish = False
            self._on_sync_requested()

    def _on_sync_error(self, err_msg: str) -> None:
        """Worker encountered an error (standalone mode)."""
        self.watch_service.notify_sync_finished(self._profile_key)
        self._worker = None
        self._append_log(tr("ui.dialog.watch.sync_error", error=err_msg))
        if self._is_watching:
            self._status_label.setText(tr("ui.dialog.watch.status_watching"))
            self._status_label.setStyleSheet("font-weight: bold; color: green;")
        else:
            self._status_label.setText(tr("ui.dialog.watch.status_idle"))
            self._status_label.setStyleSheet("font-weight: bold; color: gray;")

    def closeEvent(self, event: Any) -> None:
        """Cleanup signal connections or standalone resources on close."""
        if self._controller is not None:
            self._disconnect_controller()
            super().closeEvent(event)
            return

        if self._is_watching:
            self._stop_watching_standalone()
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(2000)
        if self._owned_watch_service:
            self.watch_service.stop_all()
        super().closeEvent(event)


AutomationDialog = WatchDialog
