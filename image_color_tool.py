"""Read-only image/color workbench with explicit flow-step export."""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QColorDialog, QComboBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QGraphicsScene, QGraphicsView,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStyle, QTabBar, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from visual_rules import (
    MAX_COLOR_POINTS, SCALE_MODES, ResolutionMapping, frame_region, resize_image,
    validate_color_points, validate_region, validate_resolution,
)


def frame_image(frame) -> QImage:
    rgb = np.ascontiguousarray(frame[:, :, ::-1])
    return QImage(
        rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888
    ).copy()


def write_png(path: Path, frame) -> None:
    success, encoded = cv2.imencode(".png", frame)
    if not success:
        raise OSError("PNG 编码失败")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded.tobytes())


class ResolutionEditor(QWidget):
    changed = Signal()
    use_frame_requested = Signal()

    def __init__(self, parent=None, *, allow_frame=False):
        super().__init__(parent)
        self._updating = False
        self._reference_set = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.mode_box = QComboBox()
        for mode, label in SCALE_MODES:
            self.mode_box.addItem(label, mode)
        self.mode_box.setToolTip("原始像素不缩放；等比居中按比例保留居中留边；拉伸适配分别缩放横纵坐标")
        layout.addWidget(self.mode_box)
        row = QHBoxLayout()
        self.width_spin, self.height_spin = QSpinBox(), QSpinBox()
        for name, spin, value in (
            ("宽", self.width_spin, 1920), ("高", self.height_spin, 1080),
        ):
            spin.setRange(1, 100000)
            spin.setValue(value)
            spin.setMinimumWidth(0)
            row.addWidget(QLabel(name))
            row.addWidget(spin, 1)
        self.use_frame_button = QToolButton()
        self.use_frame_button.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton))
        self.use_frame_button.setToolTip("使用当前截图尺寸作为基准")
        self.use_frame_button.setAccessibleName("使用当前截图尺寸作为基准")
        self.use_frame_button.setFixedSize(28, 28)
        self.use_frame_button.setVisible(allow_frame)
        row.addWidget(self.use_frame_button)
        layout.addLayout(row)
        self.mode_box.currentIndexChanged.connect(self._changed)
        self.width_spin.valueChanged.connect(self._changed)
        self.height_spin.valueChanged.connect(self._changed)
        self.use_frame_button.clicked.connect(self.use_frame_requested)
        self._enable_size()

    def _enable_size(self):
        adapted = self.mode_box.currentData() != "none"
        self.width_spin.setEnabled(adapted)
        self.height_spin.setEnabled(adapted)

    def _changed(self, *_args):
        self._enable_size()
        if not self._updating:
            if self.mode_box.currentData() != "none":
                self._reference_set = True
            self.changed.emit()

    def value(self) -> dict:
        size = [self.width_spin.value(), self.height_spin.value()] if self._reference_set else []
        size, mode = validate_resolution(size, self.mode_box.currentData())
        return {"reference_size": size, "scale_mode": mode}

    def set_config(self, reference_size=None, scale_mode="none"):
        size, mode = validate_resolution(reference_size, scale_mode)
        self._updating = True
        try:
            self._reference_set = bool(size)
            width, height = size or [1920, 1080]
            self.width_spin.setValue(width)
            self.height_spin.setValue(height)
            self.mode_box.setCurrentIndex(self.mode_box.findData(mode))
            self._enable_size()
        finally:
            self._updating = False

    def set_reference(self, width, height):
        self.set_config([width, height], self.mode_box.currentData())
        self.changed.emit()


class ColorPointEditor(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points: list[dict] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["偏移 X", "偏移 Y", "颜色"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setFixedHeight(140)
        self.table.verticalHeader().setDefaultSectionSize(30)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        self.add_button, self.remove_button = QToolButton(), QToolButton()
        self.add_button.setIcon(self.style().standardIcon(QStyle.SP_FileDialogNewFolder))
        self.add_button.setToolTip("新增颜色点")
        self.remove_button.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        self.remove_button.setToolTip("删除选中颜色点")
        actions.addWidget(self.add_button)
        actions.addWidget(self.remove_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.add_button.clicked.connect(self._add)
        self.remove_button.clicked.connect(self._remove)
        self.table.cellDoubleClicked.connect(self._color)

    def set_points(self, points: list[dict]) -> None:
        self.points = [{"dx": item["dx"], "dy": item["dy"], "rgb": list(item["rgb"])} for item in points]
        self._refresh()

    def _refresh(self) -> None:
        self.table.setRowCount(len(self.points))
        for row, point in enumerate(self.points):
            for column, field in enumerate(("dx", "dy")):
                spin = QSpinBox()
                spin.setRange(-100000, 100000)
                spin.setValue(point[field])
                spin.setEnabled(row > 0)
                spin.valueChanged.connect(
                    lambda value, index=row, name=field: self._coordinate(index, name, value)
                )
                self.table.setCellWidget(row, column, spin)
            r, g, b = point["rgb"]
            item = QTableWidgetItem(f"#{r:02X}{g:02X}{b:02X}")
            item.setBackground(QColor(r, g, b))
            item.setForeground(QColor("#000000" if r + g + b > 380 else "#ffffff"))
            self.table.setItem(row, 2, item)
        self.add_button.setEnabled(len(self.points) < MAX_COLOR_POINTS)
        self.remove_button.setEnabled(bool(self.points))

    def _coordinate(self, row: int, field: str, value: int) -> None:
        self.points[row][field] = value
        self.changed.emit()

    def _color(self, row: int, column: int) -> None:
        if column == 2 and 0 <= row < len(self.points):
            color = QColorDialog.getColor(QColor(*self.points[row]["rgb"]), self, "颜色")
            if color.isValid():
                self.points[row]["rgb"] = [color.red(), color.green(), color.blue()]
                self._refresh()
                self.changed.emit()

    def _add(self) -> None:
        used = {(point["dx"], point["dy"]) for point in self.points}
        dx = 0
        while (dx, 0) in used:
            dx += 1
        self.points.append({"dx": dx, "dy": 0, "rgb": [255, 255, 255]})
        self._refresh()
        self.changed.emit()

    def _remove(self) -> None:
        row = self.table.currentRow()
        if not 0 <= row < len(self.points):
            return
        self.points.pop(row)
        if self.points:
            dx, dy = self.points[0]["dx"], self.points[0]["dy"]
            for point in self.points:
                point["dx"] -= dx
                point["dy"] -= dy
        self._refresh()
        self.changed.emit()


class ImageColorCanvas(QGraphicsView):
    sampled = Signal(object)
    hovered = Signal(object)
    rectangle_selected = Signal(str, object)
    zoom_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("imageColorCanvas")
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#10151b"))
        self.setMouseTracking(True)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.frame = None
        self.mode = "pick"
        self.region: list[int] = []
        self.crop: list[int] = []
        self.samples: list[dict] = []
        self.selected_sample = -1
        self.hit_rect: list[int] = []
        self.hit_points: list[tuple[int, int]] = []
        self.hit_click: tuple[int, int] | None = None
        self._start: tuple[int, int] | None = None
        self._end: tuple[int, int] | None = None
        self._fit = True
        self.set_mode("pick")

    def set_frame(self, frame) -> None:
        self.frame = frame.copy()
        self.scene().clear()
        self.scene().addPixmap(QPixmap.fromImage(frame_image(frame)))
        height, width = frame.shape[:2]
        self.setSceneRect(0, 0, width, height)
        self._start = self._end = None
        self.fit_image()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._start = self._end = None
        self.setDragMode(QGraphicsView.ScrollHandDrag if mode == "pan" else QGraphicsView.NoDrag)
        self.setCursor(Qt.OpenHandCursor if mode == "pan" else Qt.CrossCursor)
        self.viewport().update()

    def image_point(self, position, *, clamp: bool = False) -> tuple[int, int] | None:
        if self.frame is None:
            return None
        point = self.mapToScene(position.toPoint() if hasattr(position, "toPoint") else position)
        height, width = self.frame.shape[:2]
        x, y = math.floor(point.x()), math.floor(point.y())
        if clamp:
            return max(0, min(width - 1, x)), max(0, min(height - 1, y))
        return (x, y) if 0 <= x < width and 0 <= y < height else None

    def fit_image(self) -> None:
        self._fit = True
        if self.frame is not None and self.viewport().width() > 1:
            self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
            self.zoom_changed.emit(round(self.transform().m11() * 100))

    def set_zoom(self, percent: int) -> None:
        self._fit = False
        self.resetTransform()
        self.scale(percent / 100, percent / 100)
        self.zoom_changed.emit(percent)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fit:
            self.fit_image()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            percent = max(5, min(1600, round(
                self.transform().m11() * 100 * (1.25 if event.angleDelta().y() > 0 else 0.8)
            )))
            self.set_zoom(percent)
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:
        point = self.image_point(event.position())
        if event.button() == Qt.LeftButton and point is not None and self.mode != "pan":
            if self.mode == "pick":
                x, y = point
                rgb = [int(channel) for channel in self.frame[y, x, ::-1]]
                self.sampled.emit({"x": x, "y": y, "rgb": rgb})
            else:
                self._start = self._end = point
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        point = self.image_point(event.position(), clamp=self._start is not None)
        if point is not None:
            x, y = point
            self.hovered.emit({"x": x, "y": y, "rgb": [
                int(channel) for channel in self.frame[y, x, ::-1]
            ]})
            if self._start is not None:
                self._end = point
                self.viewport().update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._start is not None:
            end = self.image_point(event.position(), clamp=True) or self._end
            if end is not None:
                left, top = min(self._start[0], end[0]), min(self._start[1], end[1])
                width, height = abs(end[0] - self._start[0]) + 1, abs(end[1] - self._start[1]) + 1
                if width >= 2 and height >= 2:
                    self.rectangle_selected.emit(self.mode, [left, top, width, height])
            self._start = self._end = None
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def drawForeground(self, painter, rect) -> None:
        super().drawForeground(painter, rect)
        if self.frame is None:
            return
        painter.setBrush(Qt.NoBrush)
        painter.setRenderHint(QPainter.Antialiasing)
        for region, color in (
            (self.region, "#38bdf8"), (self.crop, "#f59e0b"), (self.hit_rect, "#34d399"),
        ):
            if region:
                pen = QPen(QColor(color), 2)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawRect(QRectF(*region))
        if self._start is not None and self._end is not None:
            pen = QPen(QColor("#facc15"), 1, Qt.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawRect(QRectF(
                QPointF(*self._start), QPointF(self._end[0] + 1, self._end[1] + 1)
            ).normalized())
        scale = max(0.05, self.transform().m11())
        markers = [
            (point["x"], point["y"], str(index + 1),
             "#facc15" if index == self.selected_sample else "#f472b6")
            for index, point in enumerate(self.samples)
        ]
        markers += [(x, y, "", "#34d399") for x, y in self.hit_points]
        if self.hit_click is not None:
            markers.append((*self.hit_click, "点击", "#ffffff"))
        for x, y, label, color in markers:
            painter.save()
            painter.translate(x + 0.5, y + 0.5)
            painter.scale(1 / scale, 1 / scale)
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(-6, 0, 6, 0)
            painter.drawLine(0, -6, 0, 6)
            painter.drawText(8, -5, label)
            painter.restore()


class VisualToolThread(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, worker_type, base_dir, operation, frame=None, window=None,
                 step=None, parent=None):
        super().__init__(parent)
        self.worker_type = worker_type
        self.base_dir = Path(base_dir)
        self.operation = operation
        self.frame = frame.copy() if frame is not None else None
        self.window = dict(window) if window is not None else None
        self.step = dict(step or {})
        self.cancel = threading.Event()

    def stop(self) -> None:
        self.cancel.set()

    def run(self) -> None:
        try:
            worker = self.worker_type([], self.base_dir)
            worker.stop_event = self.cancel
            origin, source = (0, 0), "当前图像"
            frame = self.frame
            if self.window is not None:
                current = next((
                    item for item in worker._enumerate_windows(include_hidden=True)
                    if item["hwnd"] == self.window["hwnd"]
                    and item.get("process_name") == self.window.get("process_name")
                ), None)
                if current is None:
                    raise ValueError("所选窗口已关闭，请刷新列表")
                worker.last_window = current
                worker._resolve_background_input_handle(current)
                worker._resolve_emulator_capture_backend()
                _cv2, frame, origin = worker._capture_window()
                source = worker._last_capture_backend
            if self.cancel.is_set():
                return
            if frame is None:
                raise ValueError("没有可识别的图像")
            result = {"frame": frame, "origin": origin, "source": source}
            if self.operation == "test":
                if self.step["type"] in {"window_wait_color", "window_click_color"}:
                    match, points, mapping = worker._test_color_rule(frame, self.step)
                    result.update({
                        "location": match.location, "count": match.count, "score": match.score,
                        "size": None,
                        "hit_points": [
                            (match.location[0] + item["dx"], match.location[1] + item["dy"])
                            for item in points
                        ] if match.location is not None else [],
                        "matched": match.location is not None and (
                            not self.step.get("require_unique", True) or match.count == 1
                        ),
                    })
                else:
                    _cv2, template = worker._read_color_image(Path(self.step["image"]))
                    match, pixel = worker._test_template_rule(frame, template, self.step)
                    result.update({
                        "location": match.location, "count": 1 if match.score >= 0 else 0,
                        "score": match.score, "pixel": pixel, "size": match.size,
                        "matched": match.score >= self.step["confidence"]
                        and pixel >= self.step["pixel_similarity"],
                    })
                mapping = worker._visual_mapping
                location = result["location"]
                if location is not None and result["count"]:
                    if result["size"]:
                        location = (
                            location[0] + result["size"][0] // 2,
                            location[1] + result["size"][1] // 2,
                        )
                    dx, dy = mapping.offset(
                        self.step.get("offset_x", 0), self.step.get("offset_y", 0)
                    )
                    result["click_point"] = (location[0] + dx, location[1] + dy)
                    if mapping.mode != "none":
                        mapping.inverse_point(*result["click_point"])
                result["mapping"] = mapping.summary()
            if not self.cancel.is_set():
                self.ready.emit(result)
        except Exception as exc:
            if not self.cancel.is_set():
                self.failed.emit(str(exc))


class ImageColorPage(QWidget):
    step_requested = Signal(object)

    def __init__(self, worker_type, settings, asset_dir, base_dir, parent=None):
        super().__init__(parent)
        self.setObjectName("imageColorPage")
        self.setStyleSheet("""
            QWidget#imageColorSidebar, QWidget#imageColorFooter { background: #151b20; }
            QToolButton {
                color: #d8e2e8; background: #1c262d; border: 1px solid #35424c;
                border-radius: 4px; padding: 3px 7px; min-height: 22px;
            }
            QToolButton:hover { background: #28363e; }
            QToolButton:checked { background: #244337; border-color: #4bad8e; color: #effff7; }
            QToolButton:disabled { background: #151b20; border-color: #29343e; color: #677581; }
            QTabBar::tab { padding: 7px 10px; }
            QSpinBox, QDoubleSpinBox { min-height: 22px; padding: 3px 5px; }
            QTableWidget::item { padding: 1px 3px; }
        """)
        self.worker_type, self.settings = worker_type, settings
        self.asset_dir, self.base_dir = asset_dir, base_dir
        self.thread: VisualToolThread | None = None
        self.frame = None
        self.template = None
        self.template_path: Path | None = None
        self.samples: list[dict] = []
        self.test_passed = False
        self._updating = False
        self._region_initialized = False
        self._build_ui()
        self._update_controls()

    @property
    def is_running(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def _tool(self, icon, title: str) -> QToolButton:
        button = QToolButton()
        button.setIcon(self.style().standardIcon(icon))
        button.setToolTip(title)
        button.setAccessibleName(title)
        button.setFixedSize(32, 30)
        return button

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QWidget()
        header.setObjectName("pageHeader")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(14, 5, 14, 5)
        bar.setSpacing(10)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(0)
        title = QLabel("图色工具")
        title.setObjectName("pageTitle")
        subtitle = QLabel("制作模板找图和多点找色规则，并在加入流程前先验证识别结果")
        subtitle.setObjectName("pageSubtitle")
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        bar.addLayout(title_column)
        bar.addStretch()
        self.open_image_button = self._tool(QStyle.SP_DirOpenIcon, "打开图像")
        self.save_image_button = self._tool(QStyle.SP_DialogSaveButton, "保存原始截图")
        self.load_rule_button = self._tool(QStyle.SP_DialogOpenButton, "载入图色规则")
        self.save_rule_button = self._tool(QStyle.SP_FileIcon, "导出图色规则")
        for button in (self.open_image_button, self.save_image_button,
                       self.load_rule_button, self.save_rule_button):
            bar.addWidget(button)
        layout.addWidget(header)

        capture_bar = QHBoxLayout()
        capture_bar.setContentsMargins(12, 8, 12, 8)
        capture_bar.addWidget(QLabel("目标窗口"))
        self.window_box = QComboBox()
        self.window_box.setMinimumWidth(0)
        self.window_box.addItem("未选择窗口", None)
        capture_bar.addWidget(self.window_box, 1)
        self.refresh_button = self._tool(QStyle.SP_BrowserReload, "刷新窗口列表")
        self.capture_button = QPushButton("窗口截图")
        self.capture_button.setIcon(self.style().standardIcon(QStyle.SP_DesktopIcon))
        capture_bar.addWidget(self.refresh_button)
        capture_bar.addWidget(self.capture_button)
        capture_bar.addWidget(QLabel("测试源"))
        self.test_source_box = QComboBox()
        self.test_source_box.addItem("当前图像", "image")
        self.test_source_box.addItem("窗口实时截图", "window")
        capture_bar.addWidget(self.test_source_box)
        layout.addLayout(capture_bar)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        preview = QWidget()
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(12, 0, 6, 10)
        tools = QHBoxLayout()
        self.mode_group = QButtonGroup(self)
        self.mode_buttons = {}
        for mode, name in (("pick", "取色"), ("crop", "裁模板"), ("region", "框范围"), ("pan", "平移")):
            button = QToolButton()
            button.setText(name)
            button.setCheckable(True)
            button.setToolTip({"pick": "添加原始像素颜色点", "crop": "框选模板",
                               "region": "框选搜索范围", "pan": "平移图像"}[mode])
            self.mode_group.addButton(button)
            self.mode_buttons[mode] = button
            tools.addWidget(button)
        self.mode_buttons["pick"].setChecked(True)
        tools.addStretch()
        self.fit_button = self._tool(QStyle.SP_TitleBarMaxButton, "适应画布")
        tools.addWidget(self.fit_button)
        self.zoom_spin = QSpinBox()
        self.zoom_spin.setRange(5, 1600)
        self.zoom_spin.setSuffix("%")
        self.zoom_spin.setValue(100)
        self.zoom_spin.setFixedWidth(86)
        self.zoom_spin.setToolTip("图像缩放；Ctrl + 滚轮")
        tools.addWidget(self.zoom_spin)
        preview_layout.addLayout(tools)
        self.canvas = ImageColorCanvas()
        self.canvas.setMinimumSize(280, 260)
        preview_layout.addWidget(self.canvas, 1)
        self.source_label = QLabel("未加载图像")
        self.source_label.setObjectName("pageSubtitle")
        self.source_label.setWordWrap(True)
        preview_layout.addWidget(self.source_label)
        splitter.addWidget(preview)

        sidebar = QWidget()
        sidebar.setObjectName("imageColorSidebar")
        sidebar.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        panel = QVBoxLayout(sidebar)
        panel.setContentsMargins(10, 4, 12, 10)
        panel.setSpacing(9)
        panel.addWidget(QLabel("分辨率适配"))
        self.resolution_editor = ResolutionEditor(allow_frame=True)
        self.resolution_editor.use_frame_button.setEnabled(False)
        panel.addWidget(self.resolution_editor)
        self.mapping_label = QLabel("原始像素")
        self.mapping_label.setWordWrap(True)
        self.mapping_label.setObjectName("pageSubtitle")
        panel.addWidget(self.mapping_label)
        panel.addWidget(QLabel("像素"))
        pixel_row = QHBoxLayout()
        self.swatch = QLabel()
        self.swatch.setFixedSize(28, 28)
        pixel_row.addWidget(self.swatch)
        self.pixel_label = QLabel("X: -  Y: -\nRGB: -  HEX: -")
        self.pixel_label.setWordWrap(True)
        pixel_row.addWidget(self.pixel_label, 1)
        self.copy_pixel_button = self._tool(QStyle.SP_FileDialogContentsView, "复制像素坐标和颜色")
        self.copy_pixel_button.setEnabled(False)
        pixel_row.addWidget(self.copy_pixel_button)
        panel.addLayout(pixel_row)
        self.magnifier = QLabel()
        self.magnifier.setFixedSize(96, 96)
        self.magnifier.setAlignment(Qt.AlignCenter)
        panel.addWidget(self.magnifier, 0, Qt.AlignHCenter)
        self.rule_tabs = QTabBar()
        self.rule_tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.rule_tabs.addTab("模板找图")
        self.rule_tabs.addTab("多点找色")
        panel.addWidget(self.rule_tabs)

        self.template_panel = QWidget()
        template_layout = QVBoxLayout(self.template_panel)
        template_layout.setContentsMargins(0, 0, 0, 0)
        self.template_preview = QLabel("未选择模板")
        self.template_preview.setAlignment(Qt.AlignCenter)
        self.template_preview.setFixedHeight(82)
        template_layout.addWidget(self.template_preview)
        self.template_info = QLabel()
        self.template_info.setWordWrap(True)
        self.template_info.setObjectName("pageSubtitle")
        template_layout.addWidget(self.template_info)
        template_actions = QHBoxLayout()
        self.open_template_button = self._tool(QStyle.SP_DirOpenIcon, "打开已有模板")
        self.save_template_button = self._tool(QStyle.SP_DialogSaveButton, "保存模板图片")
        template_actions.addWidget(self.open_template_button)
        template_actions.addWidget(self.save_template_button)
        template_actions.addStretch()
        template_layout.addLayout(template_actions)
        template_form = QFormLayout()
        self.confidence_spin = QDoubleSpinBox()
        self.confidence_spin.setRange(0.1, 0.99)
        self.confidence_spin.setDecimals(2)
        self.confidence_spin.setSingleStep(0.01)
        self.confidence_spin.setValue(0.85)
        self.pixel_spin = QDoubleSpinBox()
        self.pixel_spin.setRange(0.0, 1.0)
        self.pixel_spin.setDecimals(2)
        self.pixel_spin.setSingleStep(0.01)
        self.pixel_spin.setSpecialValueText("关闭")
        template_form.addRow("匹配阈值", self.confidence_spin)
        template_form.addRow("颜色相似度", self.pixel_spin)
        template_layout.addLayout(template_form)
        panel.addWidget(self.template_panel)

        self.color_panel = QWidget()
        color_layout = QVBoxLayout(self.color_panel)
        color_layout.setContentsMargins(0, 0, 0, 0)
        self.point_table = QTableWidget(0, 3)
        self.point_table.setHorizontalHeaderLabels(["X", "Y", "颜色"])
        self.point_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.point_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.point_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.point_table.setMinimumHeight(118)
        self.point_table.setMaximumHeight(190)
        self.point_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.point_table.verticalHeader().setDefaultSectionSize(30)
        color_layout.addWidget(self.point_table)
        point_actions = QHBoxLayout()
        self.remove_point_button = self._tool(QStyle.SP_TrashIcon, "删除选中颜色点")
        self.clear_points_button = self._tool(QStyle.SP_DialogResetButton, "清空颜色点")
        self.point_count_label = QLabel("0 个点")
        point_actions.addWidget(self.remove_point_button)
        point_actions.addWidget(self.clear_points_button)
        point_actions.addWidget(self.point_count_label)
        point_actions.addStretch()
        color_layout.addLayout(point_actions)
        tolerance_form = QFormLayout()
        self.tolerance_spin = QSpinBox()
        self.tolerance_spin.setRange(0, 255)
        self.tolerance_spin.setValue(10)
        self.tolerance_spin.setToolTip("每个 RGB 通道允许的最大偏差")
        tolerance_form.addRow("颜色容差", self.tolerance_spin)
        color_layout.addLayout(tolerance_form)
        self.unique_check = QCheckBox("要求唯一命中")
        self.unique_check.setChecked(True)
        color_layout.addWidget(self.unique_check)
        self.color_panel.hide()
        panel.addWidget(self.color_panel)

        region_row = QHBoxLayout()
        self.region_check = QCheckBox("限制搜索范围")
        self.clear_region_button = self._tool(QStyle.SP_DialogResetButton, "恢复全图搜索")
        region_row.addWidget(self.region_check)
        region_row.addStretch()
        region_row.addWidget(self.clear_region_button)
        panel.addLayout(region_row)
        region_grid = QGridLayout()
        self.region_spins = []
        for index, label in enumerate(("X", "Y", "宽", "高")):
            spin = QSpinBox()
            spin.setRange(0 if index < 2 else 1, 100000)
            spin.setMinimumWidth(0)
            spin.setEnabled(False)
            self.region_spins.append(spin)
            region_grid.addWidget(QLabel(label), index // 2, (index % 2) * 2)
            region_grid.addWidget(spin, index // 2, (index % 2) * 2 + 1)
        panel.addLayout(region_grid)
        offsets = QFormLayout()
        self.timeout_spin = QDoubleSpinBox()
        self.timeout_spin.setRange(0.1, 86400)
        self.timeout_spin.setValue(10)
        offsets.addRow("等待超时 / 秒", self.timeout_spin)
        offset_row = QHBoxLayout()
        self.offset_x_spin, self.offset_y_spin = QSpinBox(), QSpinBox()
        for name, spin in (("X", self.offset_x_spin), ("Y", self.offset_y_spin)):
            spin.setRange(-100000, 100000)
            offset_row.addWidget(QLabel(name))
            offset_row.addWidget(spin)
        offsets.addRow("点击偏移", offset_row)
        panel.addLayout(offsets)
        footer = QWidget()
        footer.setObjectName("imageColorFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(10, 8, 12, 10)
        footer_layout.setSpacing(6)
        self.test_button = QPushButton("测试识别")
        self.test_button.setIcon(self.style().standardIcon(QStyle.SP_FileDialogDetailedView))
        self.test_button.setToolTip("只识别，不发送点击或按键")
        self.cancel_button = self._tool(QStyle.SP_MediaStop, "停止截图或识别测试")
        test_row = QHBoxLayout()
        test_row.addWidget(self.test_button, 1)
        test_row.addWidget(self.cancel_button)
        footer_layout.addLayout(test_row)
        self.result_label = QLabel("未测试")
        self.result_label.setWordWrap(True)
        self.result_label.setObjectName("pageSubtitle")
        footer_layout.addWidget(self.result_label)
        self.action_box = QComboBox()
        self.action_box.addItem("等待目标", "wait")
        self.action_box.addItem("找到并点击", "click")
        footer_layout.addWidget(self.action_box)
        self.insert_button = QPushButton("加入当前任务")
        self.insert_button.setIcon(self.style().standardIcon(QStyle.SP_ArrowRight))
        self.task_label = QLabel("未选择任务")
        self.task_label.setObjectName("pageSubtitle")
        self.task_label.setWordWrap(True)
        footer_layout.addWidget(self.task_label)
        footer_layout.addWidget(self.insert_button)
        panel.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(sidebar)
        self.options_scroll = scroll
        sidebar_shell = QWidget()
        sidebar_shell.setMinimumWidth(296)
        sidebar_shell.setMaximumWidth(330)
        sidebar_layout = QVBoxLayout(sidebar_shell)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)
        sidebar_layout.addWidget(scroll, 1)
        sidebar_layout.addWidget(footer)
        splitter.addWidget(sidebar_shell)
        splitter.setSizes([700, 306])
        splitter.setStretchFactor(0, 1)
        layout.addWidget(splitter, 1)

        self.open_image_button.clicked.connect(self._open_image)
        self.save_image_button.clicked.connect(self._save_image)
        self.load_rule_button.clicked.connect(self._load_rule)
        self.save_rule_button.clicked.connect(self._save_rule)
        self.refresh_button.clicked.connect(self.refresh_windows)
        self.capture_button.clicked.connect(self._capture)
        self.window_box.currentIndexChanged.connect(self._invalidate)
        self.test_source_box.currentIndexChanged.connect(self._invalidate)
        self.mode_group.buttonClicked.connect(
            lambda button: self.canvas.set_mode(next(
                mode for mode, candidate in self.mode_buttons.items() if candidate is button
            ))
        )
        self.fit_button.clicked.connect(self.canvas.fit_image)
        self.zoom_spin.valueChanged.connect(self.canvas.set_zoom)
        self.canvas.zoom_changed.connect(self._zoom_changed)
        self.canvas.sampled.connect(self._add_sample)
        self.canvas.hovered.connect(self._show_pixel)
        self.canvas.rectangle_selected.connect(self._rectangle_selected)
        self.copy_pixel_button.clicked.connect(self._copy_pixel)
        self.rule_tabs.currentChanged.connect(self._rule_kind_changed)
        self.open_template_button.clicked.connect(self._open_template)
        self.save_template_button.clicked.connect(self._save_template)
        self.remove_point_button.clicked.connect(self._remove_sample)
        self.clear_points_button.clicked.connect(self._clear_samples)
        self.point_table.itemSelectionChanged.connect(self._point_selected)
        self.point_table.cellDoubleClicked.connect(self._edit_color)
        self.region_check.toggled.connect(self._region_changed)
        self.clear_region_button.clicked.connect(lambda: self.region_check.setChecked(False))
        for control in (*self.region_spins, self.confidence_spin, self.pixel_spin,
                        self.tolerance_spin, self.timeout_spin, self.offset_x_spin, self.offset_y_spin):
            control.valueChanged.connect(self._rule_changed)
        self.unique_check.toggled.connect(self._invalidate)
        self.resolution_editor.changed.connect(self._rule_changed)
        self.resolution_editor.use_frame_requested.connect(self._use_frame_resolution)
        self.test_button.clicked.connect(self._test)
        self.cancel_button.clicked.connect(self.stop)
        self.insert_button.clicked.connect(self._insert)
        self._pixel_text = ""

    def refresh_windows(self) -> None:
        if self.thread is not None:
            return
        selected = self.window_box.currentData() or {}
        self.window_box.blockSignals(True)
        self.window_box.clear()
        self.window_box.addItem("未选择窗口", None)
        try:
            for window in self.worker_type._enumerate_windows():
                self.window_box.addItem(
                    f"{window['title']} [{window.get('process_name', '')}]", window
                )
                if window["hwnd"] == selected.get("hwnd"):
                    self.window_box.setCurrentIndex(self.window_box.count() - 1)
        except Exception as exc:
            self.result_label.setText(f"窗口列表读取失败: {exc}")
        self.window_box.blockSignals(False)
        self._invalidate()

    def set_frame(self, frame, name: str = "图像") -> None:
        if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
            raise ValueError("图像必须是非空 BGR 数据")
        self.frame = frame.copy()
        self.canvas.set_frame(self.frame)
        self.canvas.crop = []
        self.pixel_label.setText("X: -  Y: -\nRGB: -  HEX: -")
        self.swatch.setStyleSheet("")
        self.magnifier.clear()
        self._pixel_text = ""
        self.copy_pixel_button.setEnabled(False)
        self.source_label.setText(f"{name} · {frame.shape[1]} x {frame.shape[0]}")
        self.source_label.setToolTip(name)
        if not self.resolution_editor.value()["reference_size"]:
            self.resolution_editor.set_reference(frame.shape[1], frame.shape[0])
        self._refresh_overlays()
        self._invalidate()

    def _use_frame_resolution(self) -> None:
        if self.frame is not None:
            self.resolution_editor.set_reference(self.frame.shape[1], self.frame.shape[0])

    def _mapping(self):
        if self.frame is None:
            raise ValueError("未加载图像")
        return ResolutionMapping.for_frame(self.frame, self.resolution_editor.value())

    def _refresh_overlays(self) -> None:
        if self.frame is None:
            return
        try:
            mapping = self._mapping()
            self.mapping_label.setText(mapping.summary())
            self.point_table.setHorizontalHeaderLabels(
                ["X", "Y", "颜色"] if mapping.mode == "none" else ["基准 X", "基准 Y", "颜色"]
            )
            self.canvas.region = mapping.region(self.search_region()) if self.region_check.isChecked() else []
            self.canvas.samples = [
                {**point, "x": mapping.point(point["x"], point["y"])[0],
                 "y": mapping.point(point["x"], point["y"])[1]}
                for point in self.samples
            ]
            if hasattr(self, "_reference_crop") and self._reference_crop:
                self.canvas.crop = mapping.region(self._reference_crop)
            else:
                self.canvas.crop = []
        except ValueError as exc:
            self.mapping_label.setText(str(exc))
            self.canvas.region = []
            self.canvas.samples = []
            self.canvas.crop = []
        self.canvas.viewport().update()

    def _open_image(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "打开图像", str(self.base_dir()), "图像 (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if filename:
            try:
                _cv2, frame = self.worker_type._read_color_image(Path(filename))
                self.set_frame(frame, Path(filename).name)
                if self.settings is not None:
                    self.settings.setValue("ui/image_color_last_image", filename)
            except Exception as exc:
                self.result_label.setText(f"打开失败: {exc}")

    def _save_image(self) -> None:
        if self.frame is None:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "保存原始截图", str(self.asset_dir() / "capture.png"), "PNG 图像 (*.png)"
        )
        if filename:
            try:
                write_png(Path(filename), self.frame)
                self.result_label.setText(f"截图已保存: {Path(filename).name}")
            except OSError as exc:
                QMessageBox.critical(self, "保存失败", str(exc))

    def _capture(self) -> None:
        window = self.window_box.currentData()
        if not isinstance(window, dict):
            self.result_label.setText("未选择目标窗口")
            return
        self.test_source_box.setCurrentIndex(1)
        self._start_thread("capture", window=window)

    def _start_thread(self, operation: str, window=None, step=None) -> None:
        if self.thread is not None:
            return
        self._invalidate()
        thread = VisualToolThread(
            self.worker_type, self.base_dir(), operation, self.frame, window, step, self
        )
        self.thread = thread
        thread.ready.connect(self._operation_ready)
        thread.failed.connect(lambda message: self.result_label.setText(f"失败: {message}"))
        thread.finished.connect(self._operation_finished)
        self.result_label.setText("正在截图..." if operation == "capture" else "正在识别...")
        self._update_controls()
        thread.start()

    def stop(self) -> None:
        if self.thread is not None:
            self.thread.stop()
            self.test_passed = False
            self.result_label.setText("正在停止...")
            self.cancel_button.setEnabled(False)

    @Slot(object)
    def _operation_ready(self, result: dict) -> None:
        if self.thread is None or self.thread.cancel.is_set():
            return
        self.set_frame(result["frame"], result["source"])
        if self.thread.operation == "capture":
            self.result_label.setText("截图完成")
            return
        self.test_passed = result["matched"]
        point = result["location"]
        self.canvas.hit_rect = []
        self.canvas.hit_points = []
        if point is not None and result["count"]:
            if result["size"]:
                self.canvas.hit_rect = [*point, *result["size"]]
            else:
                self.canvas.hit_points = result.get("hit_points", [])
            self.canvas.hit_click = result.get("click_point")
        location = f"({point[0]}, {point[1]})" if point is not None else "-"
        if result["size"] and point is not None:
            location = f"({point[0] + result['size'][0] // 2}, {point[1] + result['size'][1] // 2})"
        detail = (
            f"颜色 {result['pixel']:.3f}" if "pixel" in result
            else f"候选 {result['count']} 个"
        )
        self.result_label.setText(
            f"{'命中' if self.test_passed else '未通过'} · {location}\n"
            f"匹配 {max(0, result['score']):.3f} · {detail}"
        )
        self.mapping_label.setText(result["mapping"])
        if result.get("click_point") is not None:
            self.result_label.setToolTip(
                f"识别坐标 {location} | 点击坐标 {result['click_point']}\n{result['mapping']}"
            )
        self.canvas.viewport().update()
        self._update_controls()

    @Slot()
    def _operation_finished(self) -> None:
        thread, self.thread = self.thread, None
        if thread is not None:
            if thread.cancel.is_set():
                self.result_label.setText("已停止")
            thread.deleteLater()
        if hasattr(self, "_test_directory"):
            self._test_directory.cleanup()
            del self._test_directory
        self._update_controls()

    def _zoom_changed(self, value: int) -> None:
        self.zoom_spin.blockSignals(True)
        self.zoom_spin.setValue(max(5, value))
        self.zoom_spin.blockSignals(False)

    def _show_pixel(self, point: dict) -> None:
        r, g, b = point["rgb"]
        color = f"#{r:02X}{g:02X}{b:02X}"
        self.pixel_label.setText(
            f"X: {point['x']}  Y: {point['y']}\nRGB: {r}, {g}, {b}\nHEX: {color}"
        )
        if self.resolution_editor.value()["scale_mode"] != "none":
            try:
                x, y = self._mapping().inverse_point(point["x"], point["y"])
                self.pixel_label.setText(self.pixel_label.text() + f"\n基准 X: {x}  Y: {y}")
            except ValueError:
                self.pixel_label.setText(self.pixel_label.text() + "\n留边区域")
        self.swatch.setStyleSheet(f"background: {color}; border: 1px solid #77818d;")
        self._pixel_text = json.dumps(point, ensure_ascii=False)
        self.copy_pixel_button.setEnabled(True)
        if self.frame is not None:
            x, y = point["x"], point["y"]
            height, width = self.frame.shape[:2]
            left, top = max(0, x - 5), max(0, y - 5)
            patch = self.frame[top:min(height, y + 6), left:min(width, x + 6)]
            pixmap = QPixmap.fromImage(frame_image(patch)).scaled(
                96, 96, Qt.IgnoreAspectRatio, Qt.FastTransformation
            )
            painter = QPainter(pixmap)
            painter.setPen(QPen(QColor("#ffffff"), 1))
            painter.drawRect(QRectF(
                (x - left) * 96 / patch.shape[1], (y - top) * 96 / patch.shape[0],
                96 / patch.shape[1], 96 / patch.shape[0],
            ))
            painter.end()
            self.magnifier.setPixmap(pixmap)

    def _copy_pixel(self) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(self._pixel_text)

    def _add_sample(self, point: dict) -> None:
        actual = point
        try:
            if self.frame is None and self.resolution_editor.value()["scale_mode"] == "none":
                x, y = point["x"], point["y"]
            else:
                x, y = self._mapping().inverse_point(point["x"], point["y"])
        except ValueError as exc:
            self.result_label.setText(str(exc))
            return
        point = {**point, "x": x, "y": y}
        for index, sample in enumerate(self.samples):
            if sample["x"] == point["x"] and sample["y"] == point["y"]:
                self.samples[index] = point
                self._refresh_points(index)
                self._show_pixel(actual)
                return
        if len(self.samples) >= MAX_COLOR_POINTS:
            self.result_label.setText(f"最多 {MAX_COLOR_POINTS} 个颜色点")
            return
        self.samples.append(point)
        self.rule_tabs.setCurrentIndex(1)
        self._refresh_points(len(self.samples) - 1)
        self._show_pixel(actual)

    def _refresh_points(self, selected: int = -1) -> None:
        self._updating = True
        self.point_table.setRowCount(len(self.samples))
        for row, point in enumerate(self.samples):
            self.point_table.setVerticalHeaderItem(row, QTableWidgetItem(str(row + 1)))
            for column, name in enumerate(("x", "y")):
                spin = QSpinBox()
                spin.setRange(0, 100000)
                spin.setValue(point[name])
                spin.valueChanged.connect(
                    lambda value, index=row, field=name: self._sample_coordinate(index, field, value)
                )
                self.point_table.setCellWidget(row, column, spin)
            r, g, b = point["rgb"]
            item = QTableWidgetItem(f"#{r:02X}{g:02X}{b:02X}")
            item.setBackground(QColor(r, g, b))
            item.setForeground(QColor("#000000" if r + g + b > 380 else "#ffffff"))
            item.setToolTip(f"RGB: {r}, {g}, {b}")
            self.point_table.setItem(row, 2, item)
        self.point_count_label.setText(f"{len(self.samples)} 个点")
        if 0 <= selected < len(self.samples):
            self.point_table.selectRow(selected)
        self._updating = False
        self._refresh_overlays()
        self._invalidate()
        self.canvas.viewport().update()

    def _sample_coordinate(self, index: int, field: str, value: int) -> None:
        if not self._updating and 0 <= index < len(self.samples):
            self.samples[index][field] = value
            self._refresh_overlays()
            self._invalidate()
            self.canvas.viewport().update()

    def _point_selected(self) -> None:
        self.canvas.selected_sample = self.point_table.currentRow()
        self.canvas.viewport().update()
        self._update_controls()

    def _edit_color(self, row: int, column: int) -> None:
        if column != 2 or not 0 <= row < len(self.samples):
            return
        color = QColorDialog.getColor(QColor(*self.samples[row]["rgb"]), self, "颜色")
        if color.isValid():
            self.samples[row]["rgb"] = [color.red(), color.green(), color.blue()]
            self._refresh_points(row)

    def _remove_sample(self) -> None:
        row = self.point_table.currentRow()
        if 0 <= row < len(self.samples):
            self.samples.pop(row)
            self._refresh_points(min(row, len(self.samples) - 1))

    def _clear_samples(self) -> None:
        self.samples.clear()
        self._refresh_points()

    def color_points(self) -> list[dict]:
        if not self.samples:
            return []
        anchor = self.samples[0]
        return [
            {"dx": point["x"] - anchor["x"], "dy": point["y"] - anchor["y"], "rgb": list(point["rgb"])}
            for point in self.samples
        ]

    def _rectangle_selected(self, mode: str, region: list[int]) -> None:
        if self.frame is None:
            return
        try:
            mapping = self._mapping()
            reference_region = mapping.inverse_region(region)
            x, y, width, height = frame_region(self.frame, region)
            if mode == "crop":
                crop = self.frame[y:y + height, x:x + width].copy()
                template = resize_image(cv2, crop, tuple(reference_region[2:])).copy()
        except ValueError as exc:
            self.result_label.setText(str(exc))
            return
        if mode == "crop":
            self.template = template
            self.template_path = None
            self._reference_crop = reference_region
            self._refresh_overlays()
            self.rule_tabs.setCurrentIndex(0)
            self._refresh_template()
        elif mode == "region":
            self._region_initialized = True
            self._updating = True
            for spin, value in zip(self.region_spins, reference_region):
                spin.setValue(value)
            self.region_check.setChecked(True)
            self._updating = False
            self._region_changed(True)
        self._invalidate()

    def _region_changed(self, checked: bool) -> None:
        for spin in self.region_spins:
            spin.setEnabled(checked)
        if checked and self.frame is not None and not self._updating:
            if not self._region_initialized:
                self._updating = True
                self.region_spins[0].setValue(0)
                self.region_spins[1].setValue(0)
                width, height = self._mapping().reference_size
                self.region_spins[2].setValue(width)
                self.region_spins[3].setValue(height)
                self._updating = False
                self._region_initialized = True
        self._rule_changed()

    def search_region(self) -> list[int]:
        return [spin.value() for spin in self.region_spins] if self.region_check.isChecked() else []

    def _rule_changed(self, *_args) -> None:
        if not self._updating:
            self._refresh_overlays()
            self._invalidate()
            self.canvas.viewport().update()

    def _rule_kind_changed(self, index: int) -> None:
        self.template_panel.setVisible(index == 0)
        self.color_panel.setVisible(index == 1)
        self._invalidate()

    def _invalidate(self, *_args) -> None:
        if self._updating:
            return
        self.test_passed = False
        self.canvas.hit_rect = []
        self.canvas.hit_points = []
        self.canvas.hit_click = None
        self.result_label.setText("未测试")
        self.result_label.setToolTip("")
        self.canvas.viewport().update()
        self._update_controls()

    def _refresh_template(self) -> None:
        if self.template is not None:
            self.template_preview.setPixmap(QPixmap.fromImage(frame_image(self.template)).scaled(
                230, 82, Qt.KeepAspectRatio, Qt.SmoothTransformation
            ))
            path = self.template_path.name if self.template_path else "尚未保存"
            self.template_info.setText(
                f"{self.template.shape[1]} x {self.template.shape[0]} · {path}"
            )
        self._invalidate()

    def _open_template(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "打开模板", str(self.base_dir()), "图像 (*.png *.jpg *.jpeg *.bmp)"
        )
        if filename:
            try:
                _cv2, template = self.worker_type._read_color_image(Path(filename))
                self.template, self.template_path = template, Path(filename).resolve()
                self.canvas.crop = []
                self._reference_crop = []
                self.rule_tabs.setCurrentIndex(0)
                self._refresh_template()
            except Exception as exc:
                self.result_label.setText(f"模板读取失败: {exc}")

    def _save_template(self) -> bool:
        if self.template is None:
            return False
        filename, _ = QFileDialog.getSaveFileName(
            self, "保存模板", str(self.asset_dir() / "template.png"), "PNG 图像 (*.png)"
        )
        if not filename:
            return False
        try:
            write_png(Path(filename), self.template)
            self.template_path = Path(filename).resolve()
            # Saving an unchanged crop does not invalidate its recognition result.
            self.template_info.setText(
                f"{self.template.shape[1]} x {self.template.shape[0]} · {self.template_path.name}"
            )
            return True
        except OSError as exc:
            QMessageBox.critical(self, "保存模板失败", str(exc))
            return False

    def build_step(self, action: str = "wait", *, image_path: str | None = None) -> dict:
        if action not in {"wait", "click"}:
            raise ValueError("图色动作无效")
        step = {
            "enabled": True, "label": "",
            "timeout": self.timeout_spin.value(), "search_region": validate_region(self.search_region()),
            "offset_x": self.offset_x_spin.value(), "offset_y": self.offset_y_spin.value(),
            **self.resolution_editor.value(),
        }
        if self.rule_tabs.currentIndex() == 0:
            path = image_path or (str(self.template_path) if self.template_path else "")
            if not path:
                raise ValueError("模板尚未保存")
            step.update({
                "type": f"window_{action}_image", "image": path,
                "confidence": self.confidence_spin.value(), "pixel_similarity": self.pixel_spin.value(),
            })
        else:
            if step["scale_mode"] != "none" and any(
                not 0 <= point[field] < step["reference_size"][index]
                for point in self.samples for index, field in enumerate(("x", "y"))
            ):
                raise ValueError("颜色点坐标超出基准分辨率")
            step.update({
                "type": f"window_{action}_color",
                "color_points": validate_color_points(self.color_points()),
                "color_tolerance": self.tolerance_spin.value(),
                "require_unique": self.unique_check.isChecked(),
            })
        return step

    def _test(self) -> None:
        if self.thread is not None:
            return
        try:
            window = self.window_box.currentData() if self.test_source_box.currentData() == "window" else None
            if self.test_source_box.currentData() == "window" and not isinstance(window, dict):
                raise ValueError("未选择目标窗口")
            if window is None and self.frame is None:
                raise ValueError("未加载图像")
            # Use a temporary template for unsaved crops without prompting during a read-only test.
            if self.rule_tabs.currentIndex() == 0 and self.template is not None:
                import tempfile

                if hasattr(self, "_test_directory"):
                    self._test_directory.cleanup()
                self._test_directory = tempfile.TemporaryDirectory(prefix="visionflow-test-")
                path = Path(self._test_directory.name) / "template.png"
                write_png(path, self.template)
                step = self.build_step(image_path=str(path))
            else:
                step = self.build_step()
            self._start_thread("test", window=window, step=step)
        except (OSError, ValueError) as exc:
            if self.thread is None and hasattr(self, "_test_directory"):
                self._test_directory.cleanup()
                del self._test_directory
            self.result_label.setText(str(exc))

    def _insert(self) -> None:
        if not self.test_passed or self.thread is not None:
            return
        if self.rule_tabs.currentIndex() == 0 and (
            self.template_path is None and not self._save_template()
        ):
            return
        try:
            if self.rule_tabs.currentIndex() == 0:
                _cv2, actual = self.worker_type._read_color_image(self.template_path)
                if not np.array_equal(actual, self.template):
                    raise ValueError("模板文件已变化，请重新载入并测试")
            self.step_requested.emit(self.build_step(self.action_box.currentData()))
        except Exception as exc:
            self._invalidate()
            self.result_label.setText(str(exc))

    def _save_rule(self) -> None:
        if self.rule_tabs.currentIndex() == 0 and self.template_path is None and not self._save_template():
            return
        try:
            step = self.build_step(self.action_box.currentData())
            filename, _ = QFileDialog.getSaveFileName(
                self, "导出图色规则", str(self.asset_dir() / "visual-rule.json"), "JSON (*.json)"
            )
            if not filename:
                return
            destination = Path(filename).resolve()
            if "image" in step:
                try:
                    step["image"] = str(Path(step["image"]).relative_to(destination.parent))
                except ValueError:
                    pass
            anchor = [self.samples[0]["x"], self.samples[0]["y"]] if self.samples else [0, 0]
            destination.write_text(
                json.dumps({
                    "version": 2 if step["scale_mode"] != "none" else 1,
                    "step": step, "anchor": anchor,
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self.result_label.setText(f"规则已导出: {destination.name}")
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def load_rule(self, path: Path) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") not in (1, 2) or not isinstance(data.get("step"), dict):
            raise ValueError("图色规则格式无效")
        step = data["step"]
        kind = step.get("type")
        if not isinstance(kind, str) or kind not in {
            "window_wait_image", "window_click_image", "window_wait_color", "window_click_color",
        }:
            raise ValueError("不支持的图色规则")
        region = validate_region(step.get("search_region"))
        reference, scale_mode = validate_resolution(
            step.get("reference_size"), step.get("scale_mode", "none")
        )
        if scale_mode != "none" and region and (
            region[0] + region[2] > reference[0] or region[1] + region[3] > reference[1]
        ):
            raise ValueError("搜索范围超出基准分辨率")
        if any(value > control.maximum() for control, value in zip(self.region_spins, region)):
            raise ValueError("搜索范围超出工具允许的坐标范围")
        points = validate_color_points(step.get("color_points", []), allow_empty="image" in kind)
        template, template_path = None, None
        if "image" in kind:
            template_path = Path(str(step.get("image", ""))).expanduser()
            if not template_path.is_absolute():
                template_path = Path(path).resolve().parent / template_path
            _cv2, template = self.worker_type._read_color_image(template_path)
        anchor = data.get("anchor", [0, 0])
        if not isinstance(anchor, list) or len(anchor) != 2:
            raise ValueError("基准点格式无效")
        anchor_x, anchor_y = validate_region([*anchor, 1, 1])[:2]
        samples = [
            {"x": anchor_x + point["dx"], "y": anchor_y + point["dy"], "rgb": point["rgb"]}
            for point in points
        ]
        if any(not 0 <= point[field] <= 100000 for point in samples for field in ("x", "y")):
            raise ValueError("颜色点坐标必须在 0 到 100000 之间")
        if scale_mode != "none" and any(
            not 0 <= point[field] < reference[index]
            for point in samples for index, field in enumerate(("x", "y"))
        ):
            raise ValueError("颜色点坐标超出基准分辨率")
        raw_values = {
            self.confidence_spin: step.get("confidence", 0.85),
            self.pixel_spin: step.get("pixel_similarity", 0.0),
            self.tolerance_spin: step.get("color_tolerance", 10),
            self.timeout_spin: step.get("timeout", 10),
            self.offset_x_spin: step.get("offset_x", 0),
            self.offset_y_spin: step.get("offset_y", 0),
        }
        values = {}
        for control, raw in raw_values.items():
            try:
                value = float(raw)
                if isinstance(raw, bool) or not math.isfinite(value):
                    raise ValueError
                if isinstance(control, QSpinBox):
                    if value != int(value):
                        raise ValueError
                    value = int(value)
                if not control.minimum() <= value <= control.maximum():
                    raise ValueError
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("图色规则数值无效或超出允许范围") from exc
            values[control] = value
        unique = step.get("require_unique", True)
        if not isinstance(unique, bool):
            raise ValueError("唯一命中必须是布尔值")
        self._updating = True
        try:
            self.template, self.template_path, self.samples = template, template_path, samples
            self.resolution_editor.set_config(reference, scale_mode)
            self._reference_crop = []
            for control, value in values.items():
                control.setValue(value)
            self.unique_check.setChecked(unique)
            for control, value in zip(self.region_spins, region or [0, 0, 1, 1]):
                control.setValue(value)
            self._region_initialized = bool(region)
            self.region_check.setChecked(bool(region))
            self.rule_tabs.setCurrentIndex(0 if "image" in kind else 1)
            self.action_box.setCurrentIndex(1 if "click" in kind else 0)
        finally:
            self._updating = False
        self.canvas.crop = []
        self.canvas.region = region
        self._refresh_points()
        self._refresh_template()
        self._rule_kind_changed(self.rule_tabs.currentIndex())

    def _load_rule(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "载入图色规则", str(self.base_dir()), "JSON (*.json)"
        )
        if filename:
            try:
                self.load_rule(Path(filename))
            except Exception as exc:
                QMessageBox.critical(self, "载入失败", str(exc))

    def _update_controls(self) -> None:
        if not hasattr(self, "insert_button"):
            return
        busy = self.thread is not None
        for control in (
            self.open_image_button, self.save_image_button, self.save_rule_button, self.load_rule_button,
            self.refresh_button, self.capture_button, self.window_box, self.test_source_box,
            self.rule_tabs, self.template_panel, self.color_panel, self.region_check,
            self.clear_region_button, self.timeout_spin, self.offset_x_spin, self.offset_y_spin,
            self.canvas, self.resolution_editor,
        ):
            control.setEnabled(not busy)
        for spin in self.region_spins:
            spin.setEnabled(not busy and self.region_check.isChecked())
        self.save_image_button.setEnabled(not busy and self.frame is not None)
        self.resolution_editor.use_frame_button.setEnabled(not busy and self.frame is not None)
        self.save_template_button.setEnabled(not busy and self.template is not None)
        self.remove_point_button.setEnabled(not busy and bool(self.point_table.selectedItems()))
        self.clear_points_button.setEnabled(not busy and bool(self.samples))
        has_rule = self.template is not None if self.rule_tabs.currentIndex() == 0 else bool(self.samples)
        self.test_button.setEnabled(not busy and has_rule)
        self.save_rule_button.setEnabled(not busy and has_rule)
        self.insert_button.setEnabled(not busy and self.test_passed)
        self.cancel_button.setEnabled(busy)
