# SPDX-License-Identifier: GPL-3.0-only
"""Native Qt workspace for the pinned OAS task runtime."""

from __future__ import annotations

import json
from pathlib import Path
import time

from PySide6.QtCore import QSize, QStandardPaths, Qt, QUrl, QTimer, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox, QSplitter,
    QStackedWidget, QStyle, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from image_color_tool import ImageColorCanvas
from onmyoji_bridge import OnmyojiThread
from onmyoji_catalog import LEVELS, RESULT_NAMES, TASKS, validate_options
from onmyoji_environment import resource_root
from onmyoji_forms import FullTaskEditor, field_with_help, help_label
from onmyoji_help import field_help, NODE_HELP
from onmyoji_schema import CATEGORY_NAMES
from onmyoji_runtime import RuleBook, Snapshot, normalize_frame, read_image


PAGE_STYLESHEET = """
QWidget#onmyojiPage {
    background: #0d1216;
}
#onmyojiPage QWidget {
    letter-spacing: 0;
}
#onmyojiPage QLabel {
    color: #a4b3bc;
}
#onmyojiPage QLabel#pageTitle {
    color: #edf4f7;
    font-size: 20px;
    font-weight: 700;
}
#onmyojiPage QLabel#oasCoverage {
    color: #81949f;
    padding-left: 6px;
}
#onmyojiPage QLabel#oasFieldHelp {
    color: #93a7b2;
    font-size: 11px;
}
#onmyojiPage QLabel#oasValidation {
    color: #d6bd85;
    font-size: 11px;
    padding-right: 8px;
}
#onmyojiPage QLabel#oasNodeSummary {
    color: #e0f5fa;
    background: #19272e;
    padding: 7px 9px;
    border-left: 3px solid #55c9e9;
    font-weight: 600;
}
#onmyojiPage QLineEdit,
#onmyojiPage QComboBox,
#onmyojiPage QSpinBox,
#onmyojiPage QDoubleSpinBox {
    min-height: 22px;
    padding: 4px 8px;
    border: 1px solid #34424b;
    border-radius: 4px;
    color: #dfebef;
    background: #10171c;
}
#onmyojiPage QLineEdit:focus,
#onmyojiPage QComboBox:focus,
#onmyojiPage QSpinBox:focus,
#onmyojiPage QDoubleSpinBox:focus {
    border-color: #55c9e9;
    background: #152127;
}
#onmyojiPage QComboBox QAbstractItemView {
    color: #dce7ed;
    background: #182229;
    selection-background-color: #26434e;
    border: 1px solid #3b4c56;
    outline: none;
}
#onmyojiPage QComboBox::down-arrow {
    image: url("@icons@/arrow-down.png");
    width: 12px;
    height: 12px;
}
#onmyojiPage QSpinBox::up-arrow,
#onmyojiPage QDoubleSpinBox::up-arrow {
    image: url("@icons@/arrow-up.png");
    width: 10px;
    height: 10px;
}
#onmyojiPage QSpinBox::down-arrow,
#onmyojiPage QDoubleSpinBox::down-arrow {
    image: url("@icons@/arrow-down.png");
    width: 10px;
    height: 10px;
}
#onmyojiPage QSpinBox::up-button,
#onmyojiPage QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 19px;
    border-left: 1px solid #2d3d46;
    border-bottom: 1px solid #2d3d46;
    background: #1c2a32;
}
#onmyojiPage QSpinBox::down-button,
#onmyojiPage QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 19px;
    border-left: 1px solid #2d3d46;
    background: #1c2a32;
}
#onmyojiPage QCheckBox {
    min-height: 28px;
    spacing: 7px;
    color: #bfccd3;
}
#onmyojiPage QCheckBox:disabled {
    color: #748690;
}
#onmyojiPage QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #526874;
    border-radius: 3px;
    background: #10171c;
}
#onmyojiPage QCheckBox::indicator:hover {
    border-color: #70cde5;
}
#onmyojiPage QCheckBox::indicator:checked {
    background: #254d5c;
    border-color: #55c9e9;
    image: url("@icons@/check.png");
}
#onmyojiPage QCheckBox::indicator:disabled {
    border-color: #3b535f;
}
#onmyojiPage QToolButton {
    background: #19232a;
    color: #c7d6dd;
    border: 1px solid #34454e;
    border-radius: 4px;
    padding: 0;
}
#onmyojiPage QToolButton:hover,
#onmyojiPage QToolButton:checked {
    background: #233841;
    border-color: #558293;
}
#onmyojiPage QToolButton:disabled {
    background: #131b20;
    border-color: #26333b;
}
#onmyojiPage QToolButton#oasHelpToggle {
    background: transparent;
    border: none;
    color: #728994;
}
#onmyojiPage QToolButton#oasHelpToggle:hover,
#onmyojiPage QToolButton#oasHelpToggle:checked {
    color: #55c9e9;
    background: transparent;
}
#onmyojiPage QToolButton#oasSectionToggle {
    min-height: 28px;
    padding: 4px 8px;
    text-align: left;
    background: #19272e;
    border: none;
    border-bottom: 1px solid #2d3a43;
    color: #dce9ef;
    font-weight: 600;
}
#onmyojiPage QToolButton#oasSectionToggle:hover,
#onmyojiPage QToolButton#oasSectionToggle:checked {
    background: #1d333c;
    color: #e0f5fa;
}
#onmyojiPage QWidget#oasSectionBody {
    background: #151d22;
}
#onmyojiPage QWidget#oasParameters,
#onmyojiPage QWidget#oasFormBody,
#onmyojiPage QWidget#oasRelatedPage {
    background: #151d22;
}
#onmyojiPage QScrollArea#oasFormScroll {
    background: #151d22;
    border: none;
}
#onmyojiPage QWidget#oasFormViewport {
    background: #151d22;
}
#onmyojiPage QLabel#oasSectionHeading {
    color: #dce9ef;
    font-weight: 600;
    padding: 9px 0 8px;
    border-bottom: 1px solid #2d3a43;
}
#onmyojiPage QTabWidget::pane {
    background: #151d22;
    border: none;
    border-top: 1px solid #2c3b43;
}
#onmyojiPage QTabBar {
    background: transparent;
}
#onmyojiPage QTabBar::tab {
    min-height: 20px;
    padding: 8px 12px;
    color: #91a4ae;
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    font-size: 12px;
}
#onmyojiPage QTabBar::tab:selected {
    color: #e0f5fa;
    background: #19272e;
    border-top: none;
    border-bottom-color: #55c9e9;
    font-weight: 600;
}
#onmyojiPage QTabBar::tab:hover {
    color: #dceaf0;
    background: #1c2a32;
}
#onmyojiPage QPlainTextEdit {
    color: #c6d5dd;
    background: #10171c;
    border: 1px solid #34424b;
    border-radius: 4px;
    padding: 8px;
    selection-background-color: #2a6578;
}
#onmyojiPage QWidget#oasMonitor {
    background: #10171c;
}
#onmyojiPage QPlainTextEdit#oasLog,
#onmyojiPage QGraphicsView#imageColorCanvas {
    border: none;
    border-radius: 0;
    background: #10171c;
}
#onmyojiPage QLabel#oasEmptyTitle {
    color: #81949f;
    font-size: 13px;
}
#onmyojiPage QWidget#oasRunLimits,
#onmyojiPage QWidget#oasActions {
    border-top: 1px solid #2b3740;
}
#onmyojiPage QLabel#oasStatus {
    color: #95adb9;
}
#onmyojiPage QPushButton {
    min-height: 24px;
    padding: 5px 14px;
    border-radius: 4px;
}
#onmyojiPage QPushButton#oasExecute {
    color: #08191e;
    background: #55c9e9;
    border: 1px solid #71daf4;
    font-weight: 600;
}
#onmyojiPage QPushButton#oasExecute:hover {
    background: #7adcf3;
}
#onmyojiPage QPushButton#oasExecute:disabled {
    color: #667d88;
    background: #1b2c34;
    border-color: #2d424c;
}
#onmyojiPage QPushButton#oasDetailsButton {
    color: #d9edf2;
    background: #244854;
    border: 1px solid #55a2b8;
    font-weight: 600;
}
#onmyojiPage QPushButton#oasDetailsButton:hover {
    background: #2d5c6a;
    border-color: #70d6ee;
}
#onmyojiPage QToolButton#oasStop:enabled {
    background: #38232a;
    border-color: #8e525f;
}
#onmyojiPage QSplitter::handle {
    background: #0d1216;
}
#onmyojiPage QSplitter::handle:hover {
    background: #3c5b68;
}
"""


class OnmyojiPage(QWidget):
    step_requested = Signal(object)

    def __init__(self, worker_type, settings, can_execute=lambda: True, parent=None, *, root=None):
        super().__init__(parent)
        self.setObjectName("onmyojiPage")
        self.setStyleSheet(PAGE_STYLESHEET.replace(
            "@icons@", (resource_root() / "assets" / "icons").as_posix()))
        palette = self.palette()
        for role, color in (
            (QPalette.Window, "#151d22"), (QPalette.Base, "#10171c"),
            (QPalette.Button, "#26353e"), (QPalette.Text, "#dfebef"),
            (QPalette.WindowText, "#bfccd3"), (QPalette.ButtonText, "#dfebef"),
            (QPalette.Highlight, "#55c9e9"), (QPalette.HighlightedText, "#08191e"),
            (QPalette.PlaceholderText, "#6d838f"),
        ):
            palette.setColor(role, QColor(color))
        self.setPalette(palette)
        self.worker_type, self.settings, self.can_execute = worker_type, settings, can_execute
        self.root = Path(root or (
            Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "onmyoji"
        ))
        self.thread = None
        self.preview = None
        self.preview_time = 0
        self.report_directory = None
        self.automatic_preview = False
        self.automatic_execute = False
        self.scheduler_binding = None
        self.scheduler_serial = None
        self._build()
        self._load_options()
        self.scheduler_timer = QTimer(self)
        self.scheduler_timer.setInterval(5000)
        self.scheduler_timer.timeout.connect(self._schedule_tick)
        self._update()

    @property
    def is_running(self):
        return self.thread is not None

    @property
    def is_executing(self):
        return self.thread is not None and self.thread.mode == "execute"

    def _tool(self, icon, name):
        button = QToolButton()
        button.setIcon(self.style().standardIcon(icon))
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.setFixedSize(32, 32)
        button.setIconSize(QSize(16, 16))
        return button

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 10, 18, 8)
        layout.setSpacing(8)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(0)
        title = QLabel("阴阳师")
        title.setObjectName("pageTitle")
        subtitle = QLabel("选择日常任务，先检查运行条件，再执行或加入流程")
        subtitle.setObjectName("pageSubtitle")
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        title_row.addLayout(title_column)
        self.coverage_label = QLabel("52 个任务")
        self.coverage_label.setObjectName("oasCoverage")
        title_row.addWidget(self.coverage_label)
        title_row.addStretch()
        self.add_step_button = QPushButton("加入流程")
        self.add_step_button.setIcon(self.style().standardIcon(QStyle.SP_FileDialogNewFolder))
        self.add_step_button.clicked.connect(self._add_to_flow)
        title_row.addWidget(self.add_step_button)
        validation = QLabel("待实机验证")
        validation.setObjectName("oasValidation")
        title_row.addWidget(validation)
        self.monitor_button = self._tool(QStyle.SP_FileDialogDetailedView, "显示或收起运行监视")
        self.monitor_button.setCheckable(True)
        self.monitor_button.setChecked(True)
        title_row.addWidget(self.monitor_button)
        self.report_button = self._tool(QStyle.SP_DirOpenIcon, "打开本次任务记录")
        title_row.addWidget(self.report_button)
        layout.addLayout(title_row)
        target_row = QHBoxLayout()
        target_row.setSpacing(10)
        target_caption = QLabel("目标窗口")
        target_row.addWidget(target_caption)
        self.window_box = QComboBox()
        self.window_box.addItem("未选择 MuMu 窗口", None)
        self.window_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.window_box.setMinimumWidth(0)
        self.window_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.window_box.setMinimumContentsLength(14)
        self.refresh_button = self._tool(QStyle.SP_BrowserReload, "刷新目标窗口")
        target_row.addWidget(self.window_box, 1)
        target_row.addWidget(self.refresh_button)
        target_row.addSpacing(8)
        target_row.addWidget(QLabel("账号"))
        self.account_edit = QLineEdit(str(self.settings.value("onmyoji/account", "默认")))
        self.account_edit.setMaxLength(80)
        self.account_edit.setFixedWidth(144)
        self.account_edit.setToolTip("用于分别保存不同游戏账号的运行记录；切换账号时同时更改此名称")
        target_row.addWidget(self.account_edit)
        layout.addLayout(target_row)
        layout.addWidget(help_label("目标窗口：选择要操作的 MuMu 实例。账号：" + NODE_HELP["account"]))
        task_row = QHBoxLayout()
        task_row.setSpacing(10)
        task_caption = QLabel("执行任务")
        task_caption.setMinimumWidth(target_caption.sizeHint().width())
        task_row.addWidget(task_caption)
        self.task_box = QComboBox()
        self.task_box.setMinimumWidth(0)
        self.task_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.task_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.task_box.setMinimumContentsLength(14)
        for key, task in TASKS.items():
            category = CATEGORY_NAMES.get(task.get("category"), "")
            self.task_box.addItem(f"{category} · {task['name']}", key)
        task_row.addWidget(self.task_box, 1)
        task_row.addSpacing(8)
        self.full_check = QCheckBox("高级配置")
        self.full_check.setChecked(False)
        self.schedule_check = QCheckBox("按计划自动运行")
        task_row.addWidget(self.full_check)
        task_row.addWidget(self.schedule_check)
        layout.addLayout(task_row)
        layout.addWidget(help_label(
            "高级配置：显示战斗、邀请与调度等设置。按计划自动运行：执行已保存、已启用且到期的任务。"))

        self.workspace_splitter = QSplitter(Qt.Horizontal)
        self.workspace_splitter.setHandleWidth(8)
        self.workspace_splitter.setChildrenCollapsible(False)
        parameters = QWidget()
        parameters.setObjectName("oasParameters")
        parameters.setMinimumWidth(480)
        parameter_layout = QVBoxLayout(parameters)
        parameter_layout.setContentsMargins(0, 0, 0, 0)
        parameter_layout.setSpacing(0)
        self.options_area = QWidget()
        self.options_layout = QVBoxLayout(self.options_area)
        self.options_layout.setContentsMargins(0, 0, 0, 0)
        parameter_layout.addWidget(self.options_area, 1)
        self.pending_label = QLabel()
        self.pending_label.setWordWrap(True)
        self.pending_label.setContentsMargins(12, 4, 12, 8)
        parameter_layout.addWidget(self.pending_label)
        self.workspace_splitter.addWidget(parameters)

        self.monitor_tabs = QTabWidget()
        self.monitor_tabs.setObjectName("oasMonitor")
        self.monitor_tabs.tabBar().setDrawBase(False)
        self.monitor_tabs.setMinimumWidth(240)
        self.log_edit = QPlainTextEdit()
        self.log_edit.setObjectName("oasLog")
        self.log_edit.setReadOnly(True)
        self.log_edit.setPlaceholderText("暂无运行记录")
        self.log_edit.setMaximumBlockCount(300)
        self.log_edit.setMinimumWidth(0)
        self.monitor_tabs.addTab(self.log_edit, "运行日志")
        self.preview_stack = QStackedWidget()
        self.canvas = ImageColorCanvas()
        self.canvas.set_mode("pan")
        self.canvas.setMinimumSize(160, 100)
        self.canvas.setBackgroundBrush(QColor("#10171c"))
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        empty_icon = QLabel()
        empty_icon.setPixmap(self.style().standardIcon(QStyle.SP_ComputerIcon).pixmap(32, 32))
        empty_icon.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(empty_icon)
        empty_title = QLabel("暂无游戏画面")
        empty_title.setObjectName("oasEmptyTitle")
        empty_title.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(empty_title)
        empty_layout.addStretch()
        self.preview_stack.addWidget(empty)
        self.preview_stack.addWidget(self.canvas)
        self.monitor_tabs.addTab(self.preview_stack, "游戏画面")
        self.workspace_splitter.addWidget(self.monitor_tabs)
        self.workspace_splitter.setStretchFactor(0, 3)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.setSizes([660, 280])
        self.monitor_button.toggled.connect(self.monitor_tabs.setVisible)
        layout.addWidget(self.workspace_splitter, 1)

        limits = QWidget()
        limits.setObjectName("oasRunLimits")
        limits_row = QHBoxLayout(limits)
        limits_row.setContentsMargins(0, 8, 0, 0)
        limits_row.setSpacing(10)
        self.seconds_spin = QSpinBox()
        self.seconds_spin.setRange(5, 86400)
        self.seconds_spin.setValue(180)
        self.seconds_spin.setSuffix(" 秒")
        self.seconds_spin.setFixedWidth(112)
        limits_row.addWidget(QLabel("总时限"))
        limits_row.addWidget(self.seconds_spin)
        limits_row.addSpacing(10)
        self.clicks_spin = QSpinBox()
        self.clicks_spin.setRange(1, 100000)
        self.clicks_spin.setValue(80)
        self.clicks_spin.setFixedWidth(100)
        limits_row.addWidget(QLabel("输入上限"))
        limits_row.addWidget(self.clicks_spin)
        limits_row.addSpacing(10)
        self.force_check = QCheckBox("立即重试")
        self.force_check.setToolTip("忽略已保存的下次运行时间；会再次执行所选流程")
        limits_row.addWidget(self.force_check)
        limits_row.addStretch()
        layout.addWidget(limits)
        layout.addWidget(help_label(
            "总时限：本次任务及关联流程的秒数上限。输入上限：点击、滑动等操作次数。立即重试：忽略下次运行时间。"))
        self.status_label = QLabel("未检查")
        self.status_label.setObjectName("oasStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        action_bar = QWidget()
        action_bar.setObjectName("oasActions")
        actions = QHBoxLayout(action_bar)
        actions.setContentsMargins(0, 8, 0, 0)
        actions.setSpacing(8)
        actions.addWidget(self.status_label, 1)
        self.image_button = self._tool(QStyle.SP_FileDialogContentsView, "检查采集图片")
        self.preview_button = QPushButton("只读检查")
        self.preview_button.setIcon(self.style().standardIcon(QStyle.SP_ComputerIcon))
        self.execute_button = QPushButton("执行任务")
        self.execute_button.setObjectName("oasExecute")
        self.execute_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.stop_button = self._tool(QStyle.SP_MediaStop, "停止阴阳师任务")
        self.stop_button.setObjectName("oasStop")
        for button in (self.image_button, self.preview_button, self.execute_button, self.stop_button):
            actions.addWidget(button)
        layout.addWidget(action_bar)
        self.task_box.currentIndexChanged.connect(self._load_options)
        self.full_check.toggled.connect(self._load_options)
        self.schedule_check.toggled.connect(self._schedule_changed)
        self.window_box.currentIndexChanged.connect(self._invalidate)
        self.account_edit.textChanged.connect(self._invalidate)
        self.seconds_spin.valueChanged.connect(self._invalidate)
        self.clicks_spin.valueChanged.connect(self._invalidate)
        self.refresh_button.clicked.connect(self.refresh_windows)
        self.preview_button.clicked.connect(lambda: self._start("preview"))
        self.execute_button.clicked.connect(lambda: self._start("execute"))
        self.stop_button.clicked.connect(self.stop)
        self.image_button.clicked.connect(self._image)
        self.report_button.clicked.connect(self._open_report)

    def _load_options(self, *_):
        self.preview = None
        while self.options_layout.count():
            item = self.options_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        key = self.task_box.currentData()
        task = TASKS[key]
        self.full_editor = None
        self.full_check.setEnabled(not task.get("runtime", False))
        if task.get("runtime", False):
            self.full_check.blockSignals(True)
            self.full_check.setChecked(True)
            self.full_check.blockSignals(False)
        full = self.full_check.isChecked() or task.get("runtime", False)
        settings_key = f"onmyoji/{'full_options' if full else 'options'}/{key}"
        saved = self.settings.value(settings_key, "")
        self.option_widgets = {}
        if full:
            try:
                values = json.loads(saved) if saved else {"config": {}}
                shared = self.settings.value("onmyoji/shared_options", "")
                if shared:
                    values["shared"] = json.loads(shared)
            except (ValueError, TypeError):
                values = {"config": {}}
            self.full_editor = FullTaskEditor(key, values)
            self.full_editor.changed.connect(self._options_changed)
            self.options_layout.addWidget(self.full_editor, 1)
            if self.seconds_spin.value() == 180 and self.clicks_spin.value() == 80:
                self.seconds_spin.setValue(3600)
                self.clicks_spin.setValue(5000)
            self.pending_label.setText("待实机验证")
            self.pending_label.setVisible(False)
            self._update()
            return
        try:
            values = validate_options(key, json.loads(saved) if saved else {})
        except (ValueError, TypeError):
            values = task["defaults"]
        simple_options = QWidget()
        form = QFormLayout(simple_options)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)
        for name, text in task["options"].items():
            box = QCheckBox(text)
            box.setChecked(values[name])
            box.toggled.connect(self._options_changed)
            self.option_widgets[name] = box
            container, _ = field_with_help(box, field_help((name,), {"type": "boolean"}, context=key))
            form.addRow("", container)
        if key == "TalismanPass":
            levels = QComboBox()
            for name, text in LEVELS.items():
                levels.addItem(text, name)
            levels.setCurrentIndex(levels.findData(values["level_reward"]))
            levels.currentIndexChanged.connect(self._options_changed)
            self.option_widgets["level_reward"] = levels
            container, _ = field_with_help(
                levels, field_help(("level_reward",), {"type": "string"}, context=key))
            form.addRow("等级奖励", container)
        self.options_layout.addWidget(simple_options)
        self.options_layout.addStretch()
        self.pending_label.setText(task["pending"])
        self.pending_label.setVisible(bool(task["pending"]))
        self._update()

    def options(self):
        if self.full_editor is not None:
            return self.full_editor.value()
        return {
            name: widget.isChecked() if isinstance(widget, QCheckBox) else widget.currentData()
            for name, widget in self.option_widgets.items()
        }

    def _add_to_flow(self):
        from onmyoji_nodes import normalize_task_node, task_node
        try:
            step = task_node(
                self.task_box.currentData(), self.options(),
                account=self.account_edit.text(), max_seconds=self.seconds_spin.value(),
                max_clicks=self.clicks_spin.value(), force=self.force_check.isChecked())
            self.step_requested.emit(normalize_task_node(step))
        except ValueError as exc:
            self.status_label.setText(str(exc))

    def _options_changed(self, *_):
        try:
            values = self.options()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            self._invalidate()
            return
        namespace = "full_options" if self.full_editor is not None else "options"
        self.settings.setValue(f"onmyoji/{namespace}/{self.task_box.currentData()}",
                               json.dumps(values, ensure_ascii=False))
        if self.full_editor is not None:
            self.settings.setValue("onmyoji/shared_options",
                                   json.dumps(values["shared"], ensure_ascii=False))
        self._invalidate()

    def _invalidate(self, *_):
        self.preview = None
        self._update()

    def _schedule_changed(self, enabled):
        self.automatic_preview = False
        self.automatic_execute = False
        if enabled:
            if self.window_box.currentData() is None:
                self.schedule_check.setChecked(False)
                self.status_label.setText("请先选择 MuMu 窗口")
                return
            self.scheduler_binding = (self.window_box.currentData(), self.account_edit.text().strip())
            self.scheduler_serial = self.preview.get("serial") if self.preview else None
            self.scheduler_timer.start()
            self._schedule_tick()
        else:
            self.scheduler_timer.stop()
            self.scheduler_binding = None
            self.scheduler_serial = None

    def _schedule_tick(self):
        if self.is_running or not self.schedule_check.isChecked() or not self.can_execute():
            return
        if self.scheduler_binding != (self.window_box.currentData(), self.account_edit.text().strip()):
            self.schedule_check.setChecked(False)
            self.status_label.setText("目标或账号已变化，调度已停止")
            return
        from onmyoji_schema import task_rows
        from onmyoji_catalog import RunLedger
        from onmyoji_schedule import due_tasks
        from onmyoji_worker import read_json
        if self.scheduler_serial is None:
            self._start("preview")
            return
        stored_options = {}
        for name, row in task_rows().items():
            saved = self.settings.value(f"onmyoji/full_options/{name}", "")
            if not saved:
                continue
            try:
                options = validate_options(name, json.loads(saved))
                stored_options[name] = options
            except (ValueError, KeyError, TypeError):
                continue
        ledger = RunLedger(self.root)
        account = self.account_edit.text().strip()
        profile_path = self.root / "profiles" / (
            ledger.key(self.scheduler_serial, account, "shared") + ".json")
        try:
            profile = read_json(profile_path) if profile_path.is_file() else {}
            shared = json.loads(self.settings.value("onmyoji/shared_options", "{}"))
            rule = shared.get("script", {}).get("optimization", {}).get("schedule_rule")
            candidates = due_tasks(stored_options, ledger.load(), profile,
                                   self.scheduler_serial, account, rule=rule)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.schedule_check.setChecked(False)
            self.status_label.setText(f"调度记录读取失败：{exc}")
            return
        if not candidates:
            return
        _, _, name = candidates[0]
        self.task_box.setCurrentIndex(self.task_box.findData(name))
        if not self.full_check.isChecked() and not TASKS[name].get("runtime"):
            self.full_check.setChecked(True)
        self.automatic_preview = True
        self._start("preview")

    def _update(self):
        busy = self.is_running
        for control in (self.window_box, self.task_box, self.account_edit, self.options_area,
                        self.seconds_spin, self.clicks_spin, self.force_check, self.refresh_button,
                        self.image_button):
            control.setEnabled(not busy)
        self.add_step_button.setEnabled(not busy)
        self.preview_button.setEnabled(not busy and self.window_box.currentData() is not None)
        self.full_check.setEnabled(not busy and not TASKS[self.task_box.currentData()].get("runtime", False))
        self.execute_button.setEnabled(not busy and self.preview is not None)
        self.stop_button.setEnabled(busy)
        self.report_button.setEnabled(self.report_directory is not None)

    def refresh_windows(self):
        if self.is_running:
            return
        previous = self.window_box.currentData()
        self.window_box.clear()
        self.window_box.addItem("未选择 MuMu 窗口", None)
        try:
            for window in self.worker_type._enumerate_windows():
                hint = " ".join(str(window.get(key, "")) for key in ("title", "process_name")).casefold()
                if not any(token in hint for token in ("mumu", "nemu")):
                    continue
                self.window_box.addItem(
                    f"{window['title']} · {window.get('process_name', '')} · {window['hwnd']}", window
                )
                if previous and window["hwnd"] == previous["hwnd"]:
                    self.window_box.setCurrentIndex(self.window_box.count() - 1)
        except Exception as exc:
            self.status_label.setText(f"刷新失败：{exc}")
        self._update()

    def _start(self, mode):
        if self.is_running or self.window_box.currentData() is None:
            return
        if not self.can_execute():
            self.status_label.setText("请先停止正在控制窗口的其他任务")
            return
        account = self.account_edit.text().strip()
        if not account:
            self.status_label.setText("账号记录名不能为空")
            return
        try:
            options = validate_options(self.task_box.currentData(), self.options())
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return
        if mode == "execute":
            if self.preview is None or time.monotonic() - self.preview_time > 60:
                self._invalidate()
                self.status_label.setText("只读检查已过期，请重新检查")
                return
            if self.task_box.currentData() == "DailyTrifles" and not any(options.values()):
                self.status_label.setText("请至少选择一项每日琐事")
                return
        expected = self.preview
        self.preview = None
        self.settings.setValue("onmyoji/account", account)
        self.thread = OnmyojiThread(
            self.worker_type, self.window_box.currentData(), self.task_box.currentData(),
            options, mode, self.root, account=account, force=self.force_check.isChecked(),
            max_seconds=self.seconds_spin.value(), max_clicks=self.clicks_spin.value(),
            expected=expected, parent=self,
        )
        self.log_edit.clear()
        self.status_label.setText("正在只读检查" if mode == "preview" else "正在执行")
        self.thread.notice.connect(self.log_edit.appendPlainText)
        self.thread.observation.connect(self._observation)
        self.thread.result.connect(self._result)
        self.thread.finished.connect(self._finished)
        self.thread.start()
        self._update()

    def _observation(self, payload):
        if self.thread is not None and not self.thread.cancel.is_set():
            self.canvas.set_frame(payload["frame"])
            self.preview_stack.setCurrentWidget(self.canvas)

    def _result(self, result):
        status = result["status"]
        if self.thread is not None and self.thread.cancel.is_set() and status != "cancelled":
            return
        self.status_label.setText(f"{RESULT_NAMES.get(status, status)} · {result['message']}")
        if result.get("directory"):
            self.report_directory = Path(result["directory"])
        if result.get("next_run"):
            self.log_edit.appendPlainText("下次运行：" + result["next_run"])
        if status == "preview":
            self.log_edit.appendPlainText(json.dumps(result["pages"], ensure_ascii=False))
            if result.get("can_execute", set(result["pages"]) == {"庭院"}):
                self.preview = result["token"]
                self.preview_time = time.monotonic()
                if self.schedule_check.isChecked():
                    self.scheduler_serial = result["token"]["serial"]
                self.automatic_execute = self.automatic_preview and self.schedule_check.isChecked()
            else:
                self.status_label.setText("只读检查完成 · 当前画面未确认是单一庭院")
        if self.schedule_check.isChecked() and status not in {
                "preview", "completed", "success", "no_reward"}:
            self.schedule_check.setChecked(False)
        if status == "preview" and self.schedule_check.isChecked() and self.preview is None:
            self.schedule_check.setChecked(False)
        self.automatic_preview = False
        self._update()

    def _finished(self):
        if self.thread is not None:
            self.thread.deleteLater()
            self.thread = None
        self.force_check.setChecked(False)
        self._update()
        if self.automatic_execute:
            self.automatic_execute = False
            QTimer.singleShot(0, lambda: self._start("execute"))

    def stop(self):
        self.schedule_check.setChecked(False)
        if self.thread is not None:
            self.thread.stop()
            self.preview = None
            self.status_label.setText("正在停止工作进程")
            self._update()

    def _image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择采集图片", str(self.settings.value("onmyoji/images", Path.home())),
            "图片 (*.png *.jpg *.jpeg *.bmp)",
        )
        if not path:
            return
        self._invalidate()
        try:
            frame, mapping = normalize_frame(read_image(path))
            rules = RuleBook()
            pages = rules.observe(Snapshot(frame, 1, mapping.frame_size, time.monotonic()))
            self.canvas.set_frame(frame)
            self.preview_stack.setCurrentWidget(self.canvas)
            self.monitor_button.setChecked(True)
            self.monitor_tabs.setCurrentWidget(self.preview_stack)
            self.status_label.setText("图片检查 · " + ("、".join(pages) or "未知画面"))
            self.log_edit.setPlainText(json.dumps(pages, ensure_ascii=False, indent=2))
            self.settings.setValue("onmyoji/images", str(Path(path).parent))
        except Exception as exc:
            self.status_label.setText(f"检查失败：{exc}")

    def _open_report(self):
        if self.report_directory is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report_directory)))
