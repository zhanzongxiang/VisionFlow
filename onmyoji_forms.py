# SPDX-License-Identifier: GPL-3.0-only
"""Scrollable native Qt editors for the original nested OAS task schemas."""

from __future__ import annotations

import copy
import json

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLabel,
    QLineEdit, QPlainTextEdit, QScrollArea, QSpinBox, QStyle,
    QTabWidget, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from onmyoji_help import choice_label, field_help, field_label, NODE_HELP
from onmyoji_schema import catalog, label, merge_config, task_rows, TASK_NAMES


def _compact_help(text, limit=42):
    text = " ".join(str(text).split())
    if not text:
        return ""
    for marker in ("。", "！", "？", ".", "!", "?"):
        position = text.find(marker)
        if 0 < position < limit:
            return text[:position + 1]
    return text[:limit].rstrip() + ("…" if len(text) > limit else "")


class HelpLabel(QLabel):
    """A one-line help hint that can expand without changing its full text."""

    def __init__(self, text, parent=None, *, compact=False):
        super().__init__(text, parent)
        self._full_text = text
        self._compact = compact
        self._compact_text = _compact_help(text)
        self._toggle = None
        self.setObjectName("oasFieldHelp")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(text)
        if compact:
            self.setCursor(Qt.PointingHandCursor)
            self._toggle = QToolButton(self)
            self._toggle.setObjectName("oasHelpToggle")
            self._toggle.setCheckable(True)
            self._toggle.setIcon(
                self.style().standardIcon(QStyle.SP_MessageBoxInformation))
            self._toggle.setIconSize(QSize(13, 13))
            self._toggle.setFixedSize(18, 18)
            self._toggle.setToolTip("展开或收起详细说明")
            self._toggle.setAccessibleName("展开或收起详细说明")
            self._toggle.clicked.connect(self.toggle_expanded)
            self.setContentsMargins(0, 0, 22, 0)
        self.updateGeometry()

    @property
    def full_text(self):
        return self._full_text

    def is_expanded(self):
        return not self._compact

    def toggle_expanded(self):
        if self._toggle is None:
            return
        self._compact = not self._compact
        self._toggle.setChecked(not self._compact)
        self.updateGeometry()
        self.update()

    def mousePressEvent(self, event):
        if self._toggle is not None and event.button() == Qt.LeftButton:
            self.toggle_expanded()
            event.accept()
            return
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._toggle is not None:
            self._toggle.move(max(0, self.width() - 20), max(0, (self.height() - 18) // 2))

    def heightForWidth(self, width):
        text = self._compact_text if self._compact else self._full_text
        available = max(1, width - self.contentsMargins().left() - self.contentsMargins().right())
        flags = int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop)
        height = self.fontMetrics().boundingRect(0, 0, available, 10000, flags, text).height()
        return max(18, height + 2)

    def sizeHint(self):
        width = max(120, self.fontMetrics().horizontalAdvance(self._compact_text) + 24)
        return QSize(width, self.heightForWidth(width))

    def paintEvent(self, event):
        if not self._compact or self._toggle is None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(QPen(self.palette().color(self.foregroundRole())))
        rect = self.contentsRect().adjusted(0, 0, -20, 0)
        text = self.fontMetrics().elidedText(
            self._compact_text, Qt.ElideRight, max(1, rect.width()))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)


def help_label(text, parent=None, *, compact=True):
    return HelpLabel(text, parent, compact=compact)


def field_with_help(widget, text):
    container = QWidget()
    container.setMinimumWidth(0)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(3)
    layout.addWidget(widget)
    note = help_label(text, compact=True)
    layout.addWidget(note)
    widget.setToolTip(text)
    widget.setAccessibleDescription(text)
    return container, note


class CollapsibleSection(QWidget):
    toggled = Signal(bool)

    def __init__(self, title, parent=None, *, expanded=False):
        super().__init__(parent)
        self.setObjectName("oasCollapsibleSection")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(0)
        self.button = QToolButton()
        self.button.setObjectName("oasSectionToggle")
        self.button.setText(title)
        self.button.setCheckable(True)
        self.button.setChecked(expanded)
        self.button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.button.toggled.connect(self._set_expanded)
        layout.addWidget(self.button)
        self.body = QWidget()
        self.body.setObjectName("oasSectionBody")
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(10, 4, 10, 6)
        self.form.setHorizontalSpacing(20)
        self.form.setVerticalSpacing(8)
        self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        layout.addWidget(self.body)
        self._set_expanded(expanded)

    def set_expanded(self, expanded):
        self.button.setChecked(expanded)

    def _set_expanded(self, expanded):
        self.button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.body.setVisible(expanded)
        self.toggled.emit(expanded)


class SchemaEditor(QWidget):
    changed = Signal()

    def __init__(self, schema, values, parent=None, *, context=""):
        super().__init__(parent)
        self.schema = schema
        self.context = context
        self.fields = []
        self.help_labels = {}
        self.sections = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("oasFormScroll")
        self.scroll.viewport().setObjectName("oasFormViewport")
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(100)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("oasFormBody")
        self.form = QFormLayout(body)
        self.form.setContentsMargins(16, 6, 16, 16)
        self.form.setHorizontalSpacing(20)
        self.form.setVerticalSpacing(10)
        self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.scroll.setWidget(body)
        layout.addWidget(self.scroll)
        self._build(schema, values, (), self.form)

    def resolved(self, node):
        if "$ref" in node:
            return {**self.schema["$defs"][node["$ref"].split("/")[-1]],
                    **{key: value for key, value in node.items() if key != "$ref"}}
        return node

    def _build(self, node, values, path, form):
        node = self.resolved(node)
        properties = node.get("properties", {})
        ordered = sorted(properties, key=lambda name: name == "scheduler")
        for index, key in enumerate(ordered):
            definition = properties[key]
            definition = self.resolved(definition)
            current = values.get(key, definition.get("default")) if isinstance(values, dict) else None
            field_path = (*path, key)
            kind = definition.get("type")
            if kind == "object" and "properties" in definition:
                expanded = self._section_expanded(field_path, index)
                # Build the controls while visible so hidden sections still retain
                # stable child geometry for accessibility and layout inspection.
                section = CollapsibleSection(field_label(key), expanded=True)
                self.sections.append(section)
                form.addRow(section)
                self._build(definition, current or {}, field_path, section.form)
                section.set_expanded(expanded)
                continue
            text = field_label(key)
            if "enum" in definition:
                widget = QComboBox()
                widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                widget.setMinimumContentsLength(8)
                for value in definition["enum"]:
                    widget.addItem(choice_label(key, value), value)
                widget.setCurrentIndex(max(0, widget.findData(current)))
                widget.currentIndexChanged.connect(self.changed)
            elif kind == "boolean":
                widget = QCheckBox()
                widget.setChecked(bool(current))
                widget.toggled.connect(self.changed)
            elif kind == "integer":
                widget = QSpinBox()
                widget.setRange(int(definition.get("minimum", -2147483647)),
                                int(definition.get("maximum", 2147483647)))
                widget.setValue(int(current or 0))
                widget.valueChanged.connect(self.changed)
            elif kind == "number":
                widget = QDoubleSpinBox()
                widget.setDecimals(3)
                widget.setRange(float(definition.get("minimum", -1e9)),
                                float(definition.get("maximum", 1e9)))
                widget.setValue(float(current or 0))
                widget.valueChanged.connect(self.changed)
            elif kind == "array" or "anyOf" in definition or isinstance(current, (dict, list)):
                widget = QPlainTextEdit()
                widget.setPlainText(json.dumps(current, ensure_ascii=False, indent=2))
                widget.setMinimumHeight(80)
                widget.setMaximumHeight(160)
                widget.textChanged.connect(self.changed)
            else:
                widget = QLineEdit("" if current is None else str(current))
                if "password" in key or "token" in key:
                    widget.setEchoMode(QLineEdit.Password)
                widget.textChanged.connect(self.changed)
            widget.setMinimumWidth(0)
            widget.setObjectName("oas_" + ".".join(field_path))
            widget.setAccessibleName(text)
            description = field_help(field_path, definition, context=self.context)
            container, note = field_with_help(widget, description)
            note.setProperty("fieldPath", ".".join(field_path))
            self.help_labels[field_path] = note
            caption = QLabel(text)
            caption.setWordWrap(True)
            caption.setMinimumWidth(128)
            caption.setMaximumWidth(170)
            caption.setBuddy(widget)
            form.addRow(caption, container)
            self.fields.append((field_path, widget))

    def _section_expanded(self, path, index):
        key = path[-1]
        if len(path) > 1:
            return True
        if key in {
                "scheduler", "device", "desktop", "error", "optimization",
                "anti_ban", "debug_config", "notify_config", "team_flow",
                "emergency", "costume_config",
        }:
            return False
        return index < 2

    def value(self):
        result = {}
        for path, widget in self.fields:
            if isinstance(widget, QComboBox):
                value = widget.currentData()
            elif isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                value = widget.value()
            elif isinstance(widget, QPlainTextEdit):
                try:
                    value = json.loads(widget.toPlainText())
                except ValueError as exc:
                    raise ValueError(f"{'.'.join(path)} 的 JSON 无效") from exc
            else:
                value = widget.text()
            target = result
            for key in path[:-1]:
                target = target.setdefault(key, {})
            target[path[-1]] = value
        return result


class FullTaskEditor(QWidget):
    changed = Signal()

    def __init__(self, task, options, parent=None):
        super().__init__(parent)
        self.task = task
        self.related = copy.deepcopy(options.get("task_configs", {}))
        self.editors = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.setMinimumHeight(120)
        row = task_rows()[task]
        editor = SchemaEditor(row["schema"], merge_config(row["defaults"], options.get("config", {})),
                              context=task)
        self.editors["config"] = editor
        self.tabs.addTab(editor, "任务参数")
        for name in ("global_game", "restart", "script"):
            shared = catalog()["shared"][name]
            editor = SchemaEditor(shared["schema"],
                                  merge_config(shared["defaults"], options.get("shared", {}).get(name, {})),
                                  context=name)
            self.editors[name] = editor
            self.tabs.addTab(editor, {
                "global_game": "全局设置",
                "restart": "登录重启",
                "script": "运行设置",
            }[name])
        related_page = QWidget()
        related_page.setObjectName("oasRelatedPage")
        related_layout = QVBoxLayout(related_page)
        related_layout.setContentsMargins(12, 12, 12, 0)
        related_layout.setSpacing(10)
        self.related_box = QComboBox()
        for name in task_rows():
            if name != task:
                self.related_box.addItem(TASK_NAMES.get(name, name), name)
        related_layout.addWidget(self.related_box)
        related_layout.addWidget(help_label(NODE_HELP["related"], compact=True))
        self.related_container = QVBoxLayout()
        related_layout.addLayout(self.related_container)
        self.related_editor = None
        self.related_task = None
        self.related_box.currentIndexChanged.connect(self._related_changed)
        self._related_changed()
        self.tabs.addTab(related_page, "关联任务")
        for editor in self.editors.values():
            editor.changed.connect(self.changed)
        layout.addWidget(self.tabs)
        self.follow = QCheckBox("执行任务触发的关联流程")
        self.follow.setChecked(options.get("follow_task_calls", True))
        self.follow.toggled.connect(self.changed)
        follow_container, _ = field_with_help(self.follow, NODE_HELP["follow"])
        follow_container.layout().setContentsMargins(12, 3, 12, 8)
        layout.addWidget(follow_container)

    def _related_changed(self, *_):
        if self.related_editor is not None:
            try:
                self.related[self.related_task] = self.related_editor.value()
            except ValueError:
                self.related_box.blockSignals(True)
                self.related_box.setCurrentIndex(self.related_box.findData(self.related_task))
                self.related_box.blockSignals(False)
                return
            self.related_container.removeWidget(self.related_editor)
            self.related_editor.deleteLater()
        self.related_task = self.related_box.currentData()
        row = task_rows()[self.related_task]
        self.related_editor = SchemaEditor(
            row["schema"], merge_config(row["defaults"], self.related.get(self.related_task, {})),
            context=self.related_task)
        self.related_editor.changed.connect(self.changed)
        self.related_container.addWidget(self.related_editor)
        self.changed.emit()

    def value(self):
        if self.related_editor is not None:
            self.related[self.related_task] = self.related_editor.value()
        return {"config": self.editors["config"].value(),
                "follow_task_calls": self.follow.isChecked(),
                "shared": {name: editor.value() for name, editor in self.editors.items()
                           if name != "config"},
                "task_configs": copy.deepcopy(self.related)}
