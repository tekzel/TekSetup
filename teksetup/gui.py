"""Native Qt desktop GUI for TekSetup."""

from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
import sys
import threading
import traceback
from typing import Any, Optional

from . import __app_name__, __version__
from .catalog import CATEGORIES, PRESETS, TASK_BY_ID, TASKS, SetupTask, get_preset_tasks
from .qt_compat import QT_BINDING, QThread, Qt, QtCore, QtGui, QtWidgets, Signal
from .runner import CancelledError, CommandRunner, summarize_error
from .system_info import SystemInfo, detect_system
from .tasks.desktop import (
    clear_pending_plasma_theme,
    load_pending_plasma_theme,
    load_theme_catalog,
)
from .updater import REPO_ROOT, UpdateInfo, apply_self_update, check_for_update

# Cross-binding enum helpers (PySide6 & PyQt5)
_ORIENT_H = getattr(Qt, "Orientation", Qt).Horizontal
_ECHO_PASS = getattr(QtWidgets.QLineEdit, "EchoMode", QtWidgets.QLineEdit).Password
_POLICY_EXPANDING = getattr(QtWidgets.QSizePolicy, "Policy", QtWidgets.QSizePolicy).Expanding
_POLICY_FIXED = getattr(QtWidgets.QSizePolicy, "Policy", QtWidgets.QSizePolicy).Fixed
_SCROLL_AS_NEEDED = getattr(Qt, "ScrollBarPolicy", Qt).ScrollBarAsNeeded
_SCROLL_OFF = getattr(Qt, "ScrollBarPolicy", Qt).ScrollBarAlwaysOff
_MSG_YES = getattr(QtWidgets.QMessageBox, "StandardButton", QtWidgets.QMessageBox).Yes
_MSG_NO = getattr(QtWidgets.QMessageBox, "StandardButton", QtWidgets.QMessageBox).No


class SetupWorker(QThread):
    """Runs selected TekSetup tasks sequentially off the UI thread."""

    log_line = Signal(str)
    task_started = Signal(str, int, int)
    task_finished = Signal(str, bool, str)
    all_finished = Signal(int, int, bool)

    def __init__(
        self,
        task_ids: list[str],
        sysinfo: SystemInfo,
        options: dict[str, Any],
        dry_run: bool = False,
        parent: Optional[QtCore.QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.task_ids = list(task_ids)
        self.sysinfo = sysinfo
        self.options = dict(options)
        self.dry_run = dry_run
        self._cancel_event = threading.Event()
        self._runner = CommandRunner(
            log_cb=self.log_line.emit,
            dry_run=dry_run,
            cancel_event=self._cancel_event,
        )

    def cancel(self) -> None:
        self.log_line.emit("\n[Cancelling setup...]")
        self._runner.cancel()

    def run(self) -> None:
        succeeded = 0
        failed = 0
        cancelled = False
        failures: list[tuple[str, str]] = []
        total = len(self.task_ids)

        needs_sudo = any(TASK_BY_ID[tid].needs_sudo for tid in self.task_ids if tid in TASK_BY_ID)
        if needs_sudo and not self.dry_run:
            self._runner.start_sudo_keepalive()

        try:
            mode_tag = " [DRY RUN]" if self.dry_run else ""
            self.log_line.emit(f"=== Starting TekSetup ({total} task(s)){mode_tag} ===")
            self.log_line.emit(f"System: {self.sysinfo.summary_line}\n")

            for idx, tid in enumerate(self.task_ids, start=1):
                if self._cancel_event.is_set():
                    cancelled = True
                    break
                task = TASK_BY_ID[tid]
                self.task_started.emit(tid, idx, total)
                self.log_line.emit(f"--- [{idx}/{total}] {task.name} ---")
                try:
                    task.runner(self._runner, self.sysinfo, self.options)
                    succeeded += 1
                    self.task_finished.emit(tid, True, "Done")
                    self.log_line.emit(f"[OK] {task.name}\n")
                except CancelledError:
                    cancelled = True
                    self.task_finished.emit(tid, False, "Cancelled")
                    self.log_line.emit(f"[CANCELLED] {task.name}\n")
                    break
                except Exception as exc:
                    failed += 1
                    short_reason = summarize_error(exc)
                    failures.append((task.name, short_reason))
                    self.task_finished.emit(tid, False, short_reason)
                    self.log_line.emit(f"[ERROR] {task.name}: {short_reason}")
                    self.log_line.emit(traceback.format_exc().rstrip() + "\n")
        finally:
            self._runner.stop_sudo_keepalive()

        summary = (
            f"=== Finished: {succeeded} succeeded, {failed} failed"
            + (" (cancelled)" if cancelled else "")
            + " ==="
        )
        self.log_line.emit(summary)
        if failures:
            self.log_line.emit("Failed operations:")
            for task_name, reason in failures:
                self.log_line.emit(f"  • {task_name}: {reason}")
        self.all_finished.emit(succeeded, failed, cancelled)


class StatusLoader(QThread):
    """Checks installed status for all tasks without blocking startup."""

    statuses_ready = Signal(dict)

    def __init__(self, sysinfo: SystemInfo, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self.sysinfo = sysinfo

    def run(self) -> None:
        results: dict[str, tuple[bool, str]] = {}
        for task in TASKS:
            if task.check_fn is not None:
                try:
                    results[task.id] = task.check_fn(self.sysinfo)
                except Exception:
                    results[task.id] = (False, "Unknown")
            elif task.kde_only and not self.sysinfo.is_kde:
                results[task.id] = (False, "KDE Plasma 6 only")
        self.statuses_ready.emit(results)


class UpdateChecker(QThread):
    """Checks GitHub in the background for a newer TekSetup version."""

    update_available = Signal(object)

    def run(self) -> None:
        info = check_for_update(timeout=5.0)
        if info is not None:
            self.update_available.emit(info)


class UpdateWorker(QThread):
    """Runs TekSetup self-update off the UI thread."""

    log_line = Signal(str)
    finished_update = Signal(bool, str)

    def run(self) -> None:
        ok, msg = apply_self_update(log_cb=self.log_line.emit)
        self.finished_update.emit(ok, msg)


class TekSetupWindow(QtWidgets.QMainWindow):
    def __init__(
        self,
        sysinfo: SystemInfo,
        skip_update_check: bool = False,
        pending_theme: Optional[dict[str, str]] = None,
    ) -> None:
        super().__init__()
        self.sysinfo = sysinfo
        self.worker: Optional[SetupWorker] = None
        self.status_loader: Optional[StatusLoader] = None
        self.update_checker: Optional[UpdateChecker] = None
        self.update_worker: Optional[UpdateWorker] = None
        self._pending_update: Optional[UpdateInfo] = None
        self._pending_theme: Optional[dict[str, str]] = dict(pending_theme) if pending_theme else None
        self.checkboxes: dict[str, QtWidgets.QCheckBox] = {}
        self.status_labels: dict[str, QtWidgets.QLabel] = {}
        self._last_statuses: dict[str, tuple[bool, str]] = {}
        self._auto_deselect_on_status: bool = True
        self._kde_unavailable_reason: str = ""
        self._kde_x11_unavailable_reason: str = ""
        self.kde_banner: Optional[QtWidgets.QFrame] = None
        self.btn_kde_toggle: Optional[QtWidgets.QPushButton] = None
        self.kde_options_container: Optional[QtWidgets.QWidget] = None
        self.theme_picker_container: Optional[QtWidgets.QWidget] = None
        self.lanpulse_options_container: Optional[QtWidgets.QWidget] = None

        apt_info = self.sysinfo.plasma_apt
        if not self.sysinfo.has_plasma6:
            if apt_info is None or not apt_info.supported:
                self._kde_unavailable_reason = (
                    apt_info.reason
                    if (apt_info is not None and apt_info.reason)
                    else "Native KDE Plasma 6.6+ is not available in this distro's repositories"
                )
        if apt_info is not None and apt_info.supported and not apt_info.has_x11_session:
            self._kde_x11_unavailable_reason = (
                "Plasma X11 session packages are not available in this distro's APT repositories"
            )

        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(1120, 740)
        self.setMinimumSize(880, 580)

        icon_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "assets",
            "teksetup.svg",
        )
        if os.path.isfile(icon_path):
            self.setWindowIcon(QtGui.QIcon(icon_path))

        self._build_ui()
        if self._pending_theme:
            self._prepare_pending_theme_selection(self._pending_theme)
            self._auto_deselect_on_status = False
        else:
            self._apply_preset("auto")
            self._auto_deselect_on_status = True
        self._refresh_statuses()
        if not skip_update_check and not self._pending_theme:
            self._check_for_updates()
        if self._pending_theme:
            QtCore.QTimer.singleShot(400, self._run_pending_theme)

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # --- Header Banner ---
        header_frame = QtWidgets.QFrame()
        header_frame.setObjectName("headerCard")
        header_layout = QtWidgets.QHBoxLayout(header_frame)
        header_layout.setContentsMargins(14, 12, 14, 12)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QtWidgets.QLabel(f"<b>{__app_name__}</b>  <span style='font-size:11pt;opacity:0.7;'>v{__version__}</span>")
        title_lbl.setStyleSheet("font-size: 16pt;")
        sys_lbl = QtWidgets.QLabel(f"Detected: {self.sysinfo.summary_line}")
        sys_lbl.setStyleSheet("opacity: 0.85;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sys_lbl)
        header_layout.addLayout(title_col, 1)

        preset_col = QtWidgets.QHBoxLayout()
        preset_col.setSpacing(8)
        preset_col.addWidget(QtWidgets.QLabel("Preset:"))
        self.preset_combo = QtWidgets.QComboBox()
        self.preset_combo.addItem(
            f"Auto ({PRESETS[self.sysinfo.recommended_preset]['label']})", "auto"
        )
        for pid, pdata in PRESETS.items():
            self.preset_combo.addItem(pdata["label"], pid)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        preset_col.addWidget(self.preset_combo)

        btn_all = QtWidgets.QPushButton("All")
        btn_all.setToolTip("Select all tasks")
        btn_all.clicked.connect(lambda: self._set_all_checked(True))
        btn_none = QtWidgets.QPushButton("None")
        btn_none.setToolTip("Deselect all tasks")
        btn_none.clicked.connect(lambda: self._set_all_checked(False))
        self.btn_refresh = QtWidgets.QPushButton("Refresh Status")
        self.btn_refresh.clicked.connect(self._refresh_statuses)

        self.btn_update = QtWidgets.QPushButton("Update Available")
        self.btn_update.setToolTip("Download the latest TekSetup version and restart")
        self.btn_update.setStyleSheet(
            "QPushButton { font-weight: bold; color: #ffffff; background-color: #2980b9; "
            "border-radius: 4px; padding: 4px 10px; }"
            "QPushButton:hover { background-color: #3498db; }"
        )
        self.btn_update.setVisible(False)
        self.btn_update.clicked.connect(self._prompt_and_update)

        preset_col.addWidget(btn_all)
        preset_col.addWidget(btn_none)
        preset_col.addWidget(self.btn_refresh)
        preset_col.addWidget(self.btn_update)
        header_layout.addLayout(preset_col)

        root.addWidget(header_frame)

        # --- Missing-KDE Contextual Banner (only when Plasma 6 is not detected) ---
        if not self.sysinfo.has_plasma6:
            kde_banner = QtWidgets.QFrame()
            apt_info = self.sysinfo.plasma_apt
            supported = bool(apt_info and apt_info.supported)
            kde_banner.setObjectName("kdeBannerInfo" if supported else "kdeBannerMuted")
            kb_layout = QtWidgets.QHBoxLayout(kde_banner)
            kb_layout.setContentsMargins(12, 8, 12, 8)
            kb_layout.setSpacing(10)

            if supported and apt_info is not None:
                dm_label = apt_info.login_manager_label or "SDDM"
                ver_label = apt_info.major_minor or "6.6+"
                msg_html = (
                    f"<b>KDE Plasma 6 not detected</b> on {self.sysinfo.distro_pretty}. "
                    f"Minimal <b>KDE Plasma {ver_label}</b> ({dm_label}) is available from your "
                    "distro's APT repositories and is pre-selected as an optional install. "
                    "Your current desktop will not be removed."
                )
            else:
                reason = self._kde_unavailable_reason or "requires Plasma 6.6+"
                msg_html = (
                    f"<b>KDE Plasma 6 not detected</b> on {self.sysinfo.distro_pretty}. "
                    f"Native KDE Plasma 6.6+ is not available in this distro's repositories "
                    f"({reason})."
                )

            kb_label = QtWidgets.QLabel(msg_html)
            kb_label.setWordWrap(True)
            if not supported:
                kb_label.setStyleSheet("opacity: 0.8;")
            kb_layout.addWidget(kb_label, 1)

            if supported:
                self.btn_kde_toggle = QtWidgets.QPushButton("Uncheck KDE Install")
                self.btn_kde_toggle.setToolTip("Toggle the optional minimal KDE Plasma 6 installation task")
                self.btn_kde_toggle.clicked.connect(self._toggle_kde_install_checkbox)
                kb_layout.addWidget(self.btn_kde_toggle)

            btn_dismiss_kde = QtWidgets.QPushButton("Dismiss")
            btn_dismiss_kde.clicked.connect(lambda: kde_banner.setVisible(False))
            kb_layout.addWidget(btn_dismiss_kde)

            self.kde_banner = kde_banner
            root.addWidget(kde_banner)

        # --- Main Splitter ---
        splitter = QtWidgets.QSplitter(_ORIENT_H)
        splitter.setChildrenCollapsible(False)

        # Left side: Scrollable task checklist + customization options
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(_SCROLL_OFF)
        scroll.setVerticalScrollBarPolicy(_SCROLL_AS_NEEDED)

        left_container = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left_container)
        left_layout.setContentsMargins(4, 4, 8, 8)
        left_layout.setSpacing(12)

        for cat in CATEGORIES:
            cat_tasks = [t for t in TASKS if t.category == cat]
            if not cat_tasks:
                continue
            group = QtWidgets.QGroupBox(cat)
            group.setStyleSheet("QGroupBox { font-weight: bold; }")
            g_layout = QtWidgets.QVBoxLayout(group)
            g_layout.setContentsMargins(10, 12, 10, 10)
            g_layout.setSpacing(8)

            for task in cat_tasks:
                g_layout.addWidget(self._create_task_row(task))
            left_layout.addWidget(group)

        # Customization Options Group
        opt_group = QtWidgets.QGroupBox("Options & Customization")
        opt_group.setStyleSheet("QGroupBox { font-weight: bold; }")
        opt_layout = QtWidgets.QVBoxLayout(opt_group)
        opt_layout.setContentsMargins(10, 12, 10, 10)
        opt_layout.setSpacing(8)

        self.opt_fastfetch_bashrc = QtWidgets.QCheckBox(
            "Display fastfetch automatically when opening an interactive terminal"
        )
        self.opt_fastfetch_bashrc.setChecked(True)
        opt_layout.addWidget(self.opt_fastfetch_bashrc)

        self.opt_plasmadesign_git = QtWidgets.QCheckBox(
            "Install PlasmaDesign from git clone (~/Projects/PlasmaDesign) instead of .deb release"
        )
        self.opt_plasmadesign_git.setChecked(False)
        opt_layout.addWidget(self.opt_plasmadesign_git)

        self.opt_auto_drivers = QtWidgets.QCheckBox(
            "Auto-install recommended proprietary drivers (when Hardware Drivers Check is checked)"
        )
        self.opt_auto_drivers.setChecked(False)
        opt_layout.addWidget(self.opt_auto_drivers)

        # Dotfiles repo/folder
        dot_row = QtWidgets.QHBoxLayout()
        dot_row.addWidget(QtWidgets.QLabel("Dotfiles URL / Folder:"))
        self.opt_dotfiles = QtWidgets.QLineEdit()
        self.opt_dotfiles.setPlaceholderText("Optional: https://github.com/you/dotfiles.git or local path")
        btn_browse_dot = QtWidgets.QPushButton("Folder…")
        btn_browse_dot.clicked.connect(self._browse_dotfiles_dir)
        dot_row.addWidget(self.opt_dotfiles, 1)
        dot_row.addWidget(btn_browse_dot)
        opt_layout.addLayout(dot_row)

        left_layout.addWidget(opt_group)
        left_layout.addStretch(1)
        scroll.setWidget(left_container)
        splitter.addWidget(scroll)

        # Right side: Live Progress & Log Console
        right_panel = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right_panel)
        right_layout.setContentsMargins(6, 4, 4, 4)
        right_layout.setSpacing(8)

        log_header = QtWidgets.QHBoxLayout()
        log_title = QtWidgets.QLabel("<b>Live Output Log</b>")
        self.current_task_lbl = QtWidgets.QLabel("Ready")
        self.current_task_lbl.setStyleSheet("opacity: 0.75;")
        btn_copy_log = QtWidgets.QPushButton("Copy")
        btn_copy_log.clicked.connect(self._copy_log)
        btn_clear_log = QtWidgets.QPushButton("Clear")
        btn_clear_log.clicked.connect(self._clear_log)
        log_header.addWidget(log_title)
        log_header.addWidget(self.current_task_lbl, 1)
        log_header.addWidget(btn_copy_log)
        log_header.addWidget(btn_clear_log)
        right_layout.addLayout(log_header)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setTextVisible(False)
        right_layout.addWidget(self.progress_bar)

        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        mono = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
        mono.setPointSize(9)
        self.log_view.setFont(mono)
        self.log_view.setPlaceholderText(
            "Select tasks on the left and click 'Run Setup' (or enable Dry Run to preview commands)."
        )
        right_layout.addWidget(self.log_view, 1)

        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 58)
        splitter.setStretchFactor(1, 42)
        root.addWidget(splitter, 1)

        # --- Bottom Action Bar ---
        bottom = QtWidgets.QHBoxLayout()
        bottom.setSpacing(10)

        self.chk_dry_run = QtWidgets.QCheckBox("Dry Run (preview commands without changing the system)")
        self.chk_dry_run.stateChanged.connect(self._update_run_button_label)
        bottom.addWidget(self.chk_dry_run)
        bottom.addStretch(1)

        self.btn_cancel = QtWidgets.QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._on_cancel)
        bottom.addWidget(self.btn_cancel)

        self.btn_run = QtWidgets.QPushButton("Run Selected Setup")
        self.btn_run.setMinimumHeight(36)
        self.btn_run.setMinimumWidth(190)
        self.btn_run.setStyleSheet(
            "QPushButton { font-weight: bold; padding: 6px 16px; }"
        )
        self.btn_run.clicked.connect(self._on_run)
        bottom.addWidget(self.btn_run)

        root.addLayout(bottom)

        # Subtle styling that plays nicely with both dark and light system palettes
        self.setStyleSheet(
            """
            #headerCard {
                border: 1px solid palette(mid);
                border-radius: 8px;
                background-color: palette(alternate-base);
            }
            #kdeBannerInfo {
                border: 1px solid #3498db;
                border-radius: 8px;
                background-color: palette(alternate-base);
            }
            #kdeBannerMuted {
                border: 1px solid palette(mid);
                border-radius: 8px;
                background-color: palette(alternate-base);
            }
            """
        )

    def _create_task_row(self, task: SetupTask) -> QtWidgets.QWidget:
        row = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(row)
        v.setContentsMargins(2, 2, 2, 2)
        v.setSpacing(2)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)

        cb = QtWidgets.QCheckBox(task.name)
        cb.setStyleSheet("font-weight: 600;")
        cb.stateChanged.connect(self._update_run_button_label)
        self.checkboxes[task.id] = cb
        top.addWidget(cb)

        if task.badge:
            badge_lbl = QtWidgets.QLabel(task.badge)
            badge_lbl.setStyleSheet(
                "font-size: 8.5pt; padding: 1px 6px; border-radius: 4px; "
                "border: 1px solid palette(mid); opacity: 0.85;"
            )
            badge_lbl.setSizePolicy(_POLICY_FIXED, _POLICY_FIXED)
            top.addWidget(badge_lbl)

        top.addStretch(1)

        status_lbl = QtWidgets.QLabel("Checking…" if task.check_fn else "")
        status_lbl.setStyleSheet("font-size: 8.5pt; opacity: 0.7;")
        self.status_labels[task.id] = status_lbl
        top.addWidget(status_lbl)

        desc = QtWidgets.QLabel(task.description)
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 9pt; opacity: 0.78; margin-left: 24px;")

        v.addLayout(top)
        v.addWidget(desc)
        if task.id == "install_kde_plasma":
            v.addWidget(self._create_kde_install_options())
            if self._kde_unavailable_reason:
                cb.setChecked(False)
                cb.setEnabled(False)
                cb.setToolTip(self._kde_unavailable_reason)
        elif task.id == "apply_plasma_theme":
            v.addWidget(self._create_plasma_theme_picker())
        elif task.id == "install_lanpulse":
            v.addWidget(self._create_lanpulse_options())
        return row

    def _create_kde_install_options(self) -> QtWidgets.QWidget:
        """Create the inline KDE Login Manager dropdown and X11 session checkbox."""
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(24, 4, 0, 2)
        layout.setSpacing(6)

        kde_dm_row = QtWidgets.QHBoxLayout()
        kde_dm_row.addWidget(QtWidgets.QLabel("Login Manager:"))
        self.opt_kde_dm = QtWidgets.QComboBox()
        apt_info = self.sysinfo.plasma_apt
        auto_dm_label = (
            f"Auto ({apt_info.login_manager_label})"
            if (apt_info is not None and apt_info.login_manager_label)
            else "Auto (Plasma Login Manager if available, else SDDM)"
        )
        has_plasmalogin = bool(apt_info is not None and apt_info.plasmalogin_pkg)
        has_sddm = True if apt_info is None else bool(apt_info.has_sddm)

        dm_entries = [
            (auto_dm_label, "auto", True),
            (
                "Plasma Login Manager"
                if has_plasmalogin
                else "Plasma Login Manager (not in this distro's APT repos)",
                "plasmalogin",
                has_plasmalogin,
            ),
            (
                "SDDM" if has_sddm else "SDDM (not in this distro's APT repos)",
                "sddm",
                has_sddm,
            ),
            ("Keep existing display manager", "keep", True),
        ]
        dm_model = self.opt_kde_dm.model()
        for label, value, enabled in dm_entries:
            idx = self.opt_kde_dm.count()
            self.opt_kde_dm.addItem(label, value)
            if not enabled and hasattr(dm_model, "item"):
                item = dm_model.item(idx)
                if item is not None:
                    item.setEnabled(False)
        kde_dm_row.addWidget(self.opt_kde_dm, 1)
        self.opt_kde_dm.currentIndexChanged.connect(self._sync_kde_install_options)
        layout.addLayout(kde_dm_row)

        self.opt_kde_x11 = QtWidgets.QCheckBox(
            "Include Plasma X11 session if available (Plasma 6.6–6.7; skipped on 6.8+)"
        )
        if self._kde_x11_unavailable_reason:
            self.opt_kde_x11.setChecked(False)
            self.opt_kde_x11.setEnabled(False)
            self.opt_kde_x11.setToolTip(self._kde_x11_unavailable_reason)
        else:
            self.opt_kde_x11.setChecked(True)
        layout.addWidget(self.opt_kde_x11)

        self.opt_sddm_hidpi = QtWidgets.QCheckBox(
            "Configure SDDM login screen for 2× HiDPI scaling (/etc/sddm.conf.d/hidpi.conf)"
        )
        self.opt_sddm_hidpi.setChecked(True)
        self.opt_sddm_hidpi.setToolTip(
            "Writes /etc/sddm.conf.d/hidpi.conf so the SDDM login screen scales at 2× before initial login"
        )
        layout.addWidget(self.opt_sddm_hidpi)

        if self._kde_unavailable_reason:
            self.opt_kde_dm.setEnabled(False)
            self.opt_kde_dm.setToolTip(self._kde_unavailable_reason)
            self.opt_kde_x11.setEnabled(False)
            self.opt_kde_x11.setToolTip(self._kde_unavailable_reason)
            self.opt_sddm_hidpi.setEnabled(False)
            self.opt_sddm_hidpi.setToolTip(self._kde_unavailable_reason)

        self.kde_options_container = container
        return container

    def _create_plasma_theme_picker(self) -> QtWidgets.QWidget:
        """Create the Plasma 6 theme dropdown and conditional custom archive picker."""
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(24, 4, 0, 2)
        layout.setSpacing(6)

        theme_pick_row = QtWidgets.QHBoxLayout()
        theme_pick_row.addWidget(QtWidgets.QLabel("Theme:"))
        self.opt_theme_combo = QtWidgets.QComboBox()
        for theme in load_theme_catalog():
            self.opt_theme_combo.addItem(theme["name"], theme["id"])
        self.opt_theme_combo.addItem("Custom .tar.gz file…", "custom")
        self.opt_theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        theme_pick_row.addWidget(self.opt_theme_combo, 1)
        layout.addLayout(theme_pick_row)

        self.custom_theme_widget = QtWidgets.QWidget()
        theme_row = QtWidgets.QHBoxLayout(self.custom_theme_widget)
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.addWidget(QtWidgets.QLabel("Custom Theme (.tar.gz):"))
        self.opt_theme_archive = QtWidgets.QLineEdit()
        self.opt_theme_archive.setPlaceholderText("Select a PlasmaDesign portable theme archive")
        btn_browse_theme = QtWidgets.QPushButton("Browse…")
        btn_browse_theme.clicked.connect(self._browse_theme_archive)
        theme_row.addWidget(self.opt_theme_archive, 1)
        theme_row.addWidget(btn_browse_theme)
        self.custom_theme_widget.setVisible(self.opt_theme_combo.currentData() == "custom")
        layout.addWidget(self.custom_theme_widget)

        self.theme_picker_container = container
        return container

    def _create_lanpulse_options(self) -> QtWidgets.QWidget:
        """Create inline LanPulse Client options (pairing password, autostart, WoL)."""
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(24, 4, 0, 2)
        layout.setSpacing(6)

        pw_row = QtWidgets.QHBoxLayout()
        pw_row.addWidget(QtWidgets.QLabel("Pairing Password:"))
        self.opt_lanpulse_password = QtWidgets.QLineEdit()
        self.opt_lanpulse_password.setEchoMode(_ECHO_PASS)
        self.opt_lanpulse_password.setPlaceholderText("Optional: shared LanPulse pairing password")
        pw_row.addWidget(self.opt_lanpulse_password, 1)
        layout.addLayout(pw_row)

        flags_row = QtWidgets.QHBoxLayout()
        self.opt_lanpulse_autostart = QtWidgets.QCheckBox("Autostart on login")
        self.opt_lanpulse_autostart.setChecked(True)
        self.opt_lanpulse_wol = QtWidgets.QCheckBox("Enable Wake-on-LAN")
        self.opt_lanpulse_wol.setChecked(True)
        flags_row.addWidget(self.opt_lanpulse_autostart)
        flags_row.addWidget(self.opt_lanpulse_wol)
        flags_row.addStretch(1)
        layout.addLayout(flags_row)

        note = QtWidgets.QLabel("Enforces client mode + SSH & RDP detection and enablement.")
        note.setWordWrap(True)
        note.setStyleSheet("font-size: 8.5pt; opacity: 0.72;")
        layout.addWidget(note)

        self.lanpulse_options_container = container
        return container

    # --- UI Interactions ---

    def _on_preset_changed(self) -> None:
        preset_id = self.preset_combo.currentData()
        if preset_id:
            self._apply_preset(preset_id)

    def _is_task_unavailable(self, tid: str) -> bool:
        return tid == "install_kde_plasma" and bool(self._kde_unavailable_reason)

    def _is_konsole_covered_by_kde(self) -> bool:
        kde_cb = self.checkboxes.get("install_kde_plasma")
        return bool(kde_cb is not None and kde_cb.isChecked())

    def _sync_konsole_with_kde(self) -> None:
        konsole_cb = self.checkboxes.get("install_konsole")
        if konsole_cb is None:
            return
        running = self.worker is not None or self.update_worker is not None
        if self._is_konsole_covered_by_kde():
            konsole_cb.blockSignals(True)
            konsole_cb.setChecked(False)
            konsole_cb.blockSignals(False)
            konsole_cb.setEnabled(False)
            konsole_cb.setToolTip("Included automatically with Minimal KDE Plasma 6")
        else:
            konsole_cb.setEnabled(not running)
            konsole_cb.setToolTip("")

    def _toggle_kde_install_checkbox(self) -> None:
        cb = self.checkboxes.get("install_kde_plasma")
        if cb is not None and cb.isEnabled():
            cb.setChecked(not cb.isChecked())

    def _sync_kde_banner_toggle(self) -> None:
        if self.btn_kde_toggle is None:
            return
        cb = self.checkboxes.get("install_kde_plasma")
        if cb is None:
            return
        self.btn_kde_toggle.setText(
            "Uncheck KDE Install" if cb.isChecked() else "Select KDE Install"
        )
        self.btn_kde_toggle.setEnabled(cb.isEnabled() and self.worker is None)

    def _apply_preset(self, preset_id: str) -> None:
        selected = set(get_preset_tasks(preset_id, self.sysinfo))
        for tid, cb in self.checkboxes.items():
            already_done = self._last_statuses.get(tid, (False, ""))[0]
            unavailable = self._is_task_unavailable(tid)
            cb.blockSignals(True)
            cb.setChecked(tid in selected and not already_done and not unavailable)
            cb.blockSignals(False)
        self._update_run_button_label()

    def _set_all_checked(self, checked: bool) -> None:
        for tid, cb in self.checkboxes.items():
            cb.blockSignals(True)
            cb.setChecked(checked and not self._is_task_unavailable(tid))
            cb.blockSignals(False)
        self._update_run_button_label()

    def _selected_task_ids(self) -> list[str]:
        return [t.id for t in TASKS if self.checkboxes[t.id].isChecked()]

    def _sync_kde_install_options(self) -> None:
        if not hasattr(self, "opt_kde_dm") or not hasattr(self, "opt_kde_x11"):
            return
        kde_cb = self.checkboxes.get("install_kde_plasma")
        running = self.worker is not None or self.update_worker is not None
        kde_checked = bool(kde_cb is not None and kde_cb.isChecked())
        dm_enabled = kde_checked and not running and not bool(self._kde_unavailable_reason)
        self.opt_kde_dm.setEnabled(dm_enabled)
        self.opt_kde_x11.setEnabled(dm_enabled and not bool(self._kde_x11_unavailable_reason))
        if hasattr(self, "opt_sddm_hidpi"):
            selected_dm = self.opt_kde_dm.currentData() or "auto"
            apt_info = self.sysinfo.plasma_apt
            uses_sddm = (selected_dm == "sddm") or (
                selected_dm == "auto"
                and (apt_info is None or (not apt_info.plasmalogin_pkg and apt_info.has_sddm))
            )
            self.opt_sddm_hidpi.setEnabled(dm_enabled and uses_sddm)

    def _sync_plasma_theme_picker(self) -> None:
        if self.theme_picker_container is None:
            return
        theme_cb = self.checkboxes.get("apply_plasma_theme")
        running = self.worker is not None or self.update_worker is not None
        enabled = bool(theme_cb is not None and theme_cb.isChecked()) and not running
        self.theme_picker_container.setEnabled(enabled)

    def _sync_lanpulse_options(self) -> None:
        if self.lanpulse_options_container is None:
            return
        lp_cb = self.checkboxes.get("install_lanpulse")
        running = self.worker is not None or self.update_worker is not None
        enabled = bool(lp_cb is not None and lp_cb.isChecked()) and not running
        self.lanpulse_options_container.setEnabled(enabled)

    def _update_run_button_label(self) -> None:
        self._sync_konsole_with_kde()
        self._sync_kde_install_options()
        self._sync_plasma_theme_picker()
        self._sync_lanpulse_options()
        count = len(self._selected_task_ids())
        prefix = "Preview" if self.chk_dry_run.isChecked() else "Run"
        self.btn_run.setText(f"{prefix} Selected ({count})")
        self.btn_run.setEnabled(count > 0 and self.worker is None)
        self._sync_kde_banner_toggle()

    def _on_theme_combo_changed(self) -> None:
        is_custom = self.opt_theme_combo.currentData() == "custom"
        self.custom_theme_widget.setVisible(is_custom)

    def _browse_theme_archive(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select PlasmaDesign Theme Archive",
            os.path.expanduser("~"),
            "Theme Archives (*.tar.gz *.tgz *.tar);;All Files (*)",
        )
        if path:
            self.opt_theme_archive.setText(path)
            custom_idx = self.opt_theme_combo.findData("custom")
            if custom_idx >= 0:
                self.opt_theme_combo.setCurrentIndex(custom_idx)
            if "apply_plasma_theme" in self.checkboxes:
                self.checkboxes["apply_plasma_theme"].setChecked(True)

    def _browse_dotfiles_dir(self) -> None:
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Select Local Dotfiles Folder", os.path.expanduser("~")
        )
        if path:
            self.opt_dotfiles.setText(path)
            if "apply_dotfiles" in self.checkboxes:
                self.checkboxes["apply_dotfiles"].setChecked(True)

    def _copy_log(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self.log_view.toPlainText())

    def _clear_log(self) -> None:
        self.log_view.clear()
        if self.worker is None and self.update_worker is None:
            self.progress_bar.setValue(0)
            self.progress_bar.setTextVisible(False)

    # --- Version Check & Self-Update ---

    def _check_for_updates(self) -> None:
        if self.update_checker is not None and self.update_checker.isRunning():
            return
        self.update_checker = UpdateChecker(self)
        self.update_checker.update_available.connect(self._on_update_available)
        self.update_checker.start()

    def _on_update_available(self, info: UpdateInfo) -> None:
        self._pending_update = info
        self.btn_update.setText(f"Update to v{info.latest}")
        self.btn_update.setVisible(True)
        if self.worker is None and self.update_worker is None:
            self._prompt_and_update()

    def _prompt_and_update(self) -> None:
        if self._pending_update is None:
            return
        if (self.worker is not None and self.worker.isRunning()) or (
            self.update_worker is not None and self.update_worker.isRunning()
        ):
            return

        info = self._pending_update
        reply = QtWidgets.QMessageBox.question(
            self,
            "Update Available",
            f"TekSetup v{info.latest} is available (you are running v{info.current}).\n\n"
            "Would you like to update now and restart TekSetup?",
            _MSG_YES | _MSG_NO,
            _MSG_YES,
        )
        if reply != _MSG_YES:
            return

        self._set_controls_running(True)
        self.btn_cancel.setEnabled(False)
        self.btn_update.setEnabled(False)
        self.current_task_lbl.setText(f"Updating to v{info.latest}…")
        self._append_log(f"=== Updating TekSetup (v{info.current} -> v{info.latest}) ===")

        self.update_worker = UpdateWorker(self)
        self.update_worker.log_line.connect(self._append_log)
        self.update_worker.finished_update.connect(self._on_update_finished)
        self.update_worker.start()

    def _on_update_finished(self, ok: bool, msg: str) -> None:
        self.update_worker = None
        if ok:
            self._append_log(f"[OK] {msg}")
            self._append_log("Restarting TekSetup...")
            subprocess.Popen(
                [sys.executable, os.path.join(REPO_ROOT, "main.py"), *sys.argv[1:]],
                cwd=REPO_ROOT,
            )
            QtWidgets.QApplication.quit()
            return

        self._set_controls_running(False)
        self.btn_update.setEnabled(True)
        self.current_task_lbl.setText("Update failed")
        self._append_log(f"[ERROR] Update failed: {msg}\n")
        QtWidgets.QMessageBox.warning(self, "Update Failed", msg)

    # --- Status Refresh ---

    def _refresh_statuses(self) -> None:
        if self.status_loader is not None and self.status_loader.isRunning():
            return
        self.btn_refresh.setEnabled(False)
        self.status_loader = StatusLoader(self.sysinfo, self)
        self.status_loader.statuses_ready.connect(self._on_statuses_ready)
        self.status_loader.start()

    def _on_statuses_ready(self, results: dict[str, tuple[bool, str]]) -> None:
        self.btn_refresh.setEnabled(True)
        self._last_statuses = dict(results)
        for tid, (ok, text) in results.items():
            lbl = self.status_labels.get(tid)
            if lbl:
                lbl.setText(text)
                if ok:
                    lbl.setStyleSheet("font-size: 8.5pt; color: #2ecc71; font-weight: 600;")
                elif tid == "remove_firefox" and "Installed" in text:
                    lbl.setStyleSheet("font-size: 8.5pt; color: #f39c12; font-weight: 600;")
                else:
                    lbl.setStyleSheet("font-size: 8.5pt; opacity: 0.65;")
            if tid == "install_kde_plasma" and not ok and (
                text.startswith("Unavailable") or text.startswith("Unsupported")
            ):
                self._kde_unavailable_reason = text
                cb = self.checkboxes.get(tid)
                if cb is not None:
                    cb.blockSignals(True)
                    cb.setChecked(False)
                    cb.setEnabled(False)
                    cb.setToolTip(text)
                    cb.blockSignals(False)
                self.opt_kde_dm.setEnabled(False)
                self.opt_kde_dm.setToolTip(text)
                self.opt_kde_x11.setEnabled(False)
                self.opt_kde_x11.setToolTip(text)
                if hasattr(self, "opt_sddm_hidpi"):
                    self.opt_sddm_hidpi.setEnabled(False)
                    self.opt_sddm_hidpi.setToolTip(text)
            if ok and self._auto_deselect_on_status:
                cb = self.checkboxes.get(tid)
                if cb and cb.isChecked():
                    cb.blockSignals(True)
                    cb.setChecked(False)
                    cb.blockSignals(False)
        self._auto_deselect_on_status = False
        self._update_run_button_label()

    # --- Execution ---

    def _collect_options(self) -> dict[str, Any]:
        return {
            "fastfetch_on_terminal": self.opt_fastfetch_bashrc.isChecked(),
            "plasmadesign_git_dev": self.opt_plasmadesign_git.isChecked(),
            "auto_install_drivers": self.opt_auto_drivers.isChecked(),
            "kde_display_manager": self.opt_kde_dm.currentData() or "auto",
            "kde_include_x11": self.opt_kde_x11.isChecked(),
            "kde_sddm_hidpi": self.opt_sddm_hidpi.isChecked(),
            "selected_theme_id": self.opt_theme_combo.currentData() or "",
            "theme_archive_path": self.opt_theme_archive.text().strip(),
            "dotfiles_source": self.opt_dotfiles.text().strip(),
            "lanpulse_password": self.opt_lanpulse_password.text(),
            "lanpulse_autostart": self.opt_lanpulse_autostart.isChecked(),
            "lanpulse_enable_wol": self.opt_lanpulse_wol.isChecked(),
        }

    def _ensure_sudo_auth(self) -> bool:
        if CommandRunner.has_cached_sudo():
            return True

        for attempt in range(3):
            prompt = (
                "Enter your sudo password to run administrative setup tasks:"
                if attempt == 0
                else "Incorrect password. Please try again:"
            )
            password, ok = QtWidgets.QInputDialog.getText(
                self, "Administrator Authentication", prompt, _ECHO_PASS
            )
            if not ok:
                return False
            if CommandRunner.validate_sudo_password(password):
                return True

        QtWidgets.QMessageBox.warning(
            self,
            "Authentication Failed",
            "Could not authenticate with sudo after 3 attempts.",
        )
        return False

    def _set_controls_running(self, running: bool) -> None:
        self.btn_run.setEnabled(not running and len(self._selected_task_ids()) > 0)
        self.btn_cancel.setEnabled(running)
        self.preset_combo.setEnabled(not running)
        self.chk_dry_run.setEnabled(not running)
        self.btn_refresh.setEnabled(not running)
        for tid, cb in self.checkboxes.items():
            disabled = self._is_task_unavailable(tid) or (
                tid == "install_konsole" and self._is_konsole_covered_by_kde()
            )
            cb.setEnabled(not running and not disabled)
        self._sync_kde_install_options()
        self._sync_plasma_theme_picker()
        self._sync_lanpulse_options()
        self._sync_kde_banner_toggle()

    def _prepare_pending_theme_selection(self, pending: dict[str, str]) -> None:
        """Select only apply_plasma_theme and pre-fill the staged theme in the picker."""
        for tid, cb in self.checkboxes.items():
            cb.blockSignals(True)
            cb.setChecked(tid == "apply_plasma_theme")
            cb.blockSignals(False)

        theme_id = pending.get("theme_id", "")
        archive_path = pending.get("archive_path", "")
        idx = self.opt_theme_combo.findData(theme_id) if theme_id and theme_id != "custom" else -1
        if idx >= 0:
            self.opt_theme_combo.setCurrentIndex(idx)
        elif archive_path:
            custom_idx = self.opt_theme_combo.findData("custom")
            if custom_idx >= 0:
                self.opt_theme_combo.setCurrentIndex(custom_idx)
            self.opt_theme_archive.setText(archive_path)

        self._update_run_button_label()

    def _run_pending_theme(self) -> None:
        """Prompt and apply a KDE Plasma 6 theme staged before rebooting into Plasma."""
        pending = self._pending_theme
        self._pending_theme = None
        if not pending:
            return

        theme_name = pending.get("theme_name") or pending.get("theme_id") or "selected theme"
        reply = QtWidgets.QMessageBox.question(
            self,
            "Finish Applying KDE Plasma 6 Theme",
            f"TekSetup staged the '{theme_name}' theme before you rebooted into KDE Plasma.\n\n"
            f"Apply '{theme_name}' now?\n"
            "(Your password may be requested to also theme SDDM / Plasma Login Manager.)",
            _MSG_YES | _MSG_NO,
            _MSG_YES,
        )
        if reply != _MSG_YES:
            clear_pending_plasma_theme()
            self._append_log(
                f"Dismissed staged theme '{theme_name}' and cleared one-shot autostart entry."
            )
            self._refresh_statuses()
            return

        # Authenticate sudo if possible so login screen theming (SDDM/PlasmaLogin) succeeds cleanly
        self._ensure_sudo_auth()

        opts = self._collect_options()
        opts["wait_for_plasmashell"] = True
        if pending.get("archive_path") and os.path.isfile(pending["archive_path"]):
            opts["selected_theme_id"] = "custom"
            opts["theme_archive_path"] = pending["archive_path"]

        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setTextVisible(True)
        self.current_task_lbl.setText(f"Applying {theme_name}…")
        self._set_controls_running(True)

        self.worker = SetupWorker(
            task_ids=["apply_plasma_theme"],
            sysinfo=self.sysinfo,
            options=opts,
            dry_run=False,
            parent=self,
        )
        self.worker.log_line.connect(self._append_log)
        self.worker.task_started.connect(self._on_task_started)
        self.worker.task_finished.connect(self._on_task_finished)
        self.worker.all_finished.connect(self._on_all_finished)
        self.worker.start()

    def _on_run(self) -> None:
        task_ids = self._selected_task_ids()
        if not task_ids:
            return

        dry_run = self.chk_dry_run.isChecked()
        needs_sudo = any(TASK_BY_ID[tid].needs_sudo for tid in task_ids)

        if needs_sudo and not dry_run:
            if not self._ensure_sudo_auth():
                return

        self.progress_bar.setRange(0, len(task_ids))
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setTextVisible(True)
        self.current_task_lbl.setText("Starting…")
        self._set_controls_running(True)

        self.worker = SetupWorker(
            task_ids=task_ids,
            sysinfo=self.sysinfo,
            options=self._collect_options(),
            dry_run=dry_run,
            parent=self,
        )
        self.worker.log_line.connect(self._append_log)
        self.worker.task_started.connect(self._on_task_started)
        self.worker.task_finished.connect(self._on_task_finished)
        self.worker.all_finished.connect(self._on_all_finished)
        self.worker.start()

    def _on_cancel(self) -> None:
        if self.worker is not None:
            self.btn_cancel.setEnabled(False)
            self.worker.cancel()

    def _append_log(self, line: str) -> None:
        self.log_view.appendPlainText(line)
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_task_started(self, tid: str, idx: int, total: int) -> None:
        task = TASK_BY_ID[tid]
        self.current_task_lbl.setText(f"[{idx}/{total}] {task.name}…")
        lbl = self.status_labels.get(tid)
        if lbl:
            lbl.setText("Running…")
            lbl.setToolTip("")
            lbl.setStyleSheet("font-size: 8.5pt; color: #3498db; font-weight: 600;")

    def _on_task_finished(self, tid: str, success: bool, msg: str) -> None:
        self.progress_bar.setValue(self.progress_bar.value() + 1)
        lbl = self.status_labels.get(tid)
        if lbl:
            if success:
                lbl.setText("Done")
                lbl.setToolTip("")
                lbl.setStyleSheet("font-size: 8.5pt; color: #2ecc71; font-weight: 600;")
            else:
                lbl.setText("Failed")
                lbl.setToolTip(msg)
                lbl.setStyleSheet("font-size: 8.5pt; color: #e74c3c; font-weight: 600;")

    def _on_all_finished(self, succeeded: int, failed: int, cancelled: bool) -> None:
        self.worker = None
        self._set_controls_running(False)
        self._update_run_button_label()
        if cancelled:
            self.current_task_lbl.setText("Cancelled")
        elif failed > 0:
            self.current_task_lbl.setText(f"Finished with {failed} error(s)")
        else:
            self.current_task_lbl.setText(f"Completed ({succeeded} task(s))")
        self._auto_deselect_on_status = True
        self._refresh_statuses()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self.worker is not None and self.worker.isRunning():
            reply = QtWidgets.QMessageBox.question(
                self,
                "Setup in Progress",
                "Tasks are currently running. Cancel and close TekSetup?",
                _MSG_YES | _MSG_NO,
                _MSG_NO,
            )
            if reply != _MSG_YES:
                event.ignore()
                return
            self.worker.cancel()
            self.worker.wait(3000)
        if self.status_loader is not None and self.status_loader.isRunning():
            self.status_loader.wait(3000)
        if self.update_checker is not None and self.update_checker.isRunning():
            self.update_checker.wait(3000)
        if self.update_worker is not None and self.update_worker.isRunning():
            self.update_worker.wait(5000)
        event.accept()


def _ensure_wayland_desktop_icon() -> None:
    """Register TekSetup's SVG/PNG icon and .desktop entry so Wayland taskbars display it."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src_svg = os.path.join(repo_root, "assets", "teksetup.svg")
    if not os.path.isfile(src_svg):
        return

    app_id = "org.tekzel.teksetup"
    data_dir = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    icon_svg_dir = os.path.join(data_dir, "icons", "hicolor", "scalable", "apps")
    icon_png_dir = os.path.join(data_dir, "icons", "hicolor", "128x128", "apps")
    apps_dir = os.path.join(data_dir, "applications")
    dst_svg = os.path.join(icon_svg_dir, f"{app_id}.svg")
    dst_png = os.path.join(icon_png_dir, f"{app_id}.png")
    dst_desktop = os.path.join(apps_dir, f"{app_id}.desktop")

    needs_refresh = False
    try:
        os.makedirs(icon_svg_dir, exist_ok=True)
        os.makedirs(icon_png_dir, exist_ok=True)
        os.makedirs(apps_dir, exist_ok=True)

        if not os.path.isfile(dst_svg) or not filecmp.cmp(src_svg, dst_svg, shallow=False):
            shutil.copy2(src_svg, dst_svg)
            ic = QtGui.QIcon(src_svg)
            if not ic.isNull():
                ic.pixmap(128, 128).save(dst_png)
            needs_refresh = True

        desktop_body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=TekSetup\n"
            "GenericName=Linux Post-Install Assistant\n"
            "Comment=Automated setup assistant for KDE Neon and Linux Mint\n"
            f'Exec=python3 "{os.path.join(repo_root, "main.py")}"\n'
            f"Path={repo_root}\n"
            f"Icon={app_id}\n"
            "Terminal=false\n"
            "Categories=System;Settings;Qt;\n"
            "StartupNotify=true\n"
            f"StartupWMClass={app_id}\n"
        )
        existing = ""
        if os.path.isfile(dst_desktop):
            with open(dst_desktop, "r", encoding="utf-8", errors="replace") as fh:
                existing = fh.read()
        if existing != desktop_body:
            with open(dst_desktop, "w", encoding="utf-8") as fh:
                fh.write(desktop_body)
            os.chmod(dst_desktop, 0o644)
            needs_refresh = True

        if needs_refresh:
            cache_file = os.path.join(
                os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                "icon-cache.kcache",
            )
            if os.path.isfile(cache_file):
                try:
                    os.remove(cache_file)
                except OSError:
                    pass
            for cmd in (
                ["update-desktop-database", apps_dir],
                ["gtk-update-icon-cache", "-f", "-t", os.path.join(data_dir, "icons", "hicolor")],
                ["kbuildsycoca6", "--noincremental"],
            ):
                if shutil.which(cmd[0]):
                    subprocess.run(
                        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5
                    )
    except Exception:
        pass


def launch_gui(skip_update_check: bool = False, apply_pending_theme: bool = False) -> int:
    pending_theme: Optional[dict[str, str]] = None
    if apply_pending_theme:
        pending_theme = load_pending_plasma_theme()
        if pending_theme is None:
            clear_pending_plasma_theme()
            return 0

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setApplicationName(__app_name__)
    app.setApplicationVersion(__version__)
    if hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName("org.tekzel.teksetup")

    _ensure_wayland_desktop_icon()
    icon_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "assets",
        "teksetup.svg",
    )
    if os.path.isfile(icon_path):
        app.setWindowIcon(QtGui.QIcon(icon_path))

    sysinfo = detect_system()
    win = TekSetupWindow(
        sysinfo,
        skip_update_check=skip_update_check or apply_pending_theme,
        pending_theme=pending_theme,
    )
    win.show()
    return app.exec() if hasattr(app, "exec") else app.exec_()
