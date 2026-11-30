# SPDX-License-Identifier: GPL-3.0-only
"""Compact flow inspector and modal editor for all OAS task properties."""

from __future__ import annotations

import copy

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy, QSpinBox, QStyle,
    QVBoxLayout, QWidget,
)

from onmyoji_catalog import TASKS
from onmyoji_environment import resource_root
from onmyoji_forms import FullTaskEditor, field_with_help
from onmyoji_help import NODE_HELP
from onmyoji_nodes import task_node
from onmyoji_schema import CATEGORY_NAMES, validate_full_options


class TaskOptionsDialog(QDialog):
    def __init__(self, task, options, parent=None):
        super().__init__(parent)
        from onmyoji_ui import PAGE_STYLESHEET
        self.setObjectName("onmyojiPage")
        self.setStyleSheet(PAGE_STYLESHEET.replace(
            "@icons@", (resource_root() / "assets" / "icons").as_posix()))
        self.setWindowTitle(f"{TASKS[task]['name']} · 详细属性")
        self.resize(900, 650)
        self.setMinimumSize(620, 440)
        self.task = task
        self.options = copy.deepcopy(options)
        layout = QVBoxLayout(self)
        self.editor = FullTaskEditor(task, copy.deepcopy(options))
        layout.addWidget(self.editor, 1)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #ed929a")
        layout.addWidget(self.error_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("保存")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def accept(self):
        try:
            self.options = validate_full_options(self.task, self.editor.value())
        except ValueError as exc:
            self.error_label.setText(str(exc))
            return
        super().accept()


class OnmyojiNodeEditor(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._options = {}
        self._task = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.summary_label = QLabel()
        self.summary_label.setObjectName("oasNodeSummary")
        self.summary_label.setWordWrap(True)
        self.summary_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.summary_label.setMaximumHeight(40)
        layout.addWidget(self.summary_label)
        form_host = QWidget()
        form = QFormLayout(form_host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(6)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.help_labels = {}
        layout.addWidget(form_host)

        def add_field(caption, widget, key):
            container, note = field_with_help(widget, NODE_HELP[key])
            self.help_labels[key] = note
            if caption:
                form.addRow(caption, container)
            else:
                form.addRow(container)

        self.task_box = QComboBox()
        self.task_box.setMinimumWidth(0)
        self.task_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.task_box.setMinimumContentsLength(10)
        for key, task in TASKS.items():
            self.task_box.addItem(f"{CATEGORY_NAMES.get(task['category'], '')} · {task['name']}", key)
        add_field("内置任务", self.task_box, "task")
        self.mode_box = QComboBox()
        self.mode_box.addItem("执行任务", "execute")
        self.mode_box.addItem("只读检查", "preview")
        add_field("运行模式", self.mode_box, "mode")
        self.account_edit = QLineEdit()
        self.account_edit.setMaxLength(80)
        add_field("账号记录名", self.account_edit, "account")
        self.seconds_spin = QSpinBox()
        self.seconds_spin.setRange(5, 86400)
        self.seconds_spin.setSuffix(" 秒")
        add_field("执行时限", self.seconds_spin, "max_seconds")
        self.clicks_spin = QSpinBox()
        self.clicks_spin.setRange(1, 100000)
        add_field("输入次数上限", self.clicks_spin, "max_clicks")
        self.force_check = QCheckBox("忽略计划时间")
        add_field("", self.force_check, "force")
        self.details_button = QPushButton("详细属性")
        self.details_button.setObjectName("oasDetailsButton")
        self.details_button.setToolTip("编辑战斗、邀请、调度和运行设置")
        self.details_button.setIcon(self.style().standardIcon(QStyle.SP_FileDialogDetailedView))
        self.details_button.clicked.connect(self._edit_details)
        form.addRow(self.details_button)
        self.task_box.currentIndexChanged.connect(self._task_changed)
        for signal in (self.mode_box.currentIndexChanged, self.account_edit.textChanged,
                       self.seconds_spin.valueChanged, self.clicks_spin.valueChanged,
                       self.force_check.toggled):
            signal.connect(self._changed)
        self.set_value(task_node())

    def _changed(self, *_):
        if not self._loading:
            self._update_summary()
            self.changed.emit()

    def _task_changed(self, *_):
        if self._loading:
            return
        self._task = self.task_box.currentData()
        self._options.setdefault(self._task, task_node(self._task)["options"])
        self._update_summary()
        self.changed.emit()

    def set_value(self, step):
        self._loading = True
        try:
            self._task = step["task"]
            self._options = {self._task: copy.deepcopy(step["options"])}
            self.task_box.setCurrentIndex(self.task_box.findData(self._task))
            self.mode_box.setCurrentIndex(self.mode_box.findData(step.get("mode", "execute")))
            self.account_edit.setText(step.get("account", "默认"))
            self.seconds_spin.setValue(int(step.get("max_seconds", 3600)))
            self.clicks_spin.setValue(step.get("max_clicks", 5000))
            self.force_check.setChecked(step.get("force", False))
            self._update_summary()
        finally:
            self._loading = False

    def _update_summary(self):
        task = TASKS.get(self._task, {})
        name = task.get("name", self._task or "未选择任务")
        mode = self.mode_box.currentText() or "执行任务"
        account = self.account_edit.text().strip() or "默认账号"
        self.summary_label.setText(f"{name} · {mode} · {account}")

    def value(self):
        return {
            "task": self._task, "options": copy.deepcopy(self._options[self._task]),
            "mode": self.mode_box.currentData(), "account": self.account_edit.text(),
            "max_seconds": self.seconds_spin.value(), "max_clicks": self.clicks_spin.value(),
            "force": self.force_check.isChecked(),
        }

    def _edit_details(self):
        dialog = TaskOptionsDialog(self._task, self._options[self._task], self)
        if dialog.exec() == QDialog.Accepted:
            self._options[self._task] = copy.deepcopy(dialog.options)
            self.changed.emit()
        dialog.deleteLater()
