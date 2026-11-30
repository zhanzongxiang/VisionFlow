"""Qt workspace for explicit preview and bounded game-entry execution."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import threading

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPushButton, QSizePolicy, QSplitter, QStyle,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from game_entry import EntryMatcher, EntryRecorder, EntryRunner, load_entry_profile
from image_color_tool import ImageColorCanvas


class EntryBackend:
    def __init__(self, worker, window):
        self.worker = worker
        current = next((
            item for item in worker._enumerate_windows(include_hidden=True)
            if item["hwnd"] == window["hwnd"]
            and item.get("process_name") == window.get("process_name")
            and item.get("title") == window.get("title")
        ), None)
        if current is None:
            raise RuntimeError("所选窗口已关闭或已改变，请刷新后重新预演")
        worker.last_window = current
        worker._resolve_background_input_handle(current)
        worker._resolve_emulator_capture_backend()

    def capture(self):
        self.worker._check_stopped()
        _cv2, frame, origin = self.worker._capture_window()
        self.worker._check_stopped()
        return frame, origin

    def click(self, x, y):
        self.worker._check_stopped()
        self.worker._mouse_action("click", x, y)


class EntryThread(QThread):
    observation = Signal(object)
    notice = Signal(str)
    result = Signal(object)

    def __init__(self, worker_type, profile_path, mode, *, window=None,
                 images=None, output_root=None, expected_fingerprint=None, parent=None):
        super().__init__(parent)
        self.worker_type, self.profile_path, self.mode = worker_type, Path(profile_path), mode
        self.window = dict(window) if window else None
        self.images = Path(images) if images else None
        self.output_root = Path(output_root) if output_root else None
        self.expected_fingerprint = expected_fingerprint
        self.cancel = threading.Event()

    def stop(self):
        self.cancel.set()

    def run(self):
        recorder, runner = None, None
        try:
            profile = load_entry_profile(self.profile_path)
            worker = self.worker_type([], self.profile_path.parent)
            worker.stop_event = self.cancel
            worker.log.connect(self.notice.emit)
            matcher = EntryMatcher(profile, worker)
            worker._check_stopped()
            if self.mode == "execute" and (
                not self.expected_fingerprint or matcher.fingerprint != self.expected_fingerprint
            ):
                raise RuntimeError("配置或模板已改变，请重新进行实时预演")
            if self.mode == "offline":
                paths = sorted(
                    path for path in self.images.iterdir()
                    if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
                )
                if not paths:
                    raise ValueError("所选目录没有图片")
                if len(paths) > 20000:
                    raise ValueError("一次最多检查 20000 张图片，请分批选择目录")
                counts = Counter()
                recorder = EntryRecorder(self.output_root, profile, matcher.fingerprint, self.mode)
                for index, path in enumerate(paths, 1):
                    worker._check_stopped()
                    _cv2, frame = worker._read_color_image(path)
                    observation = matcher.observe(frame)
                    worker._check_stopped()
                    counts[observation.name] += 1
                    # Offline reports store paths and evidence, not duplicate source screenshots.
                    recorder.event("offline", observation, None, {"source_image": str(path)})
                    if not self.cancel.is_set():
                        self.observation.emit({
                            "observation": observation.record(), "frame": frame if index == 1 else None,
                            "event": path.name,
                        })
                message = f"检查 {len(paths)} 张：" + "；".join(f"{key} {value}" for key, value in counts.items())
                recorder.finish("checked", message)
                payload = {"success": True, "message": message, "counts": dict(counts)}
            elif self.mode in {"preview", "execute"}:
                if self.window is None:
                    raise ValueError("请明确选择目标窗口")
                backend = EntryBackend(worker, self.window)
                worker._check_stopped()
                recorder = EntryRecorder(self.output_root, profile, matcher.fingerprint, self.mode)

                def notify(kind, observation, frame, extra):
                    if kind != "action_sent":
                        worker._check_stopped()
                    recorder.event(kind, observation, frame, extra)
                    if not self.cancel.is_set():
                        self.observation.emit({
                            "observation": observation.record(), "frame": frame.copy(), "event": kind,
                        })

                runner = EntryRunner(
                    profile, backend, matcher, check_cancelled=worker._check_stopped,
                    sleep=worker._sleep, notify=notify,
                )
                result = runner.run(execute=self.mode == "execute")
                worker._check_stopped()
                recorder.finish(result.status, result.message)
                payload = {
                    "success": True, "message": result.message,
                    "observation": result.observation.record(), "clicks": result.clicks,
                }
            else:
                raise ValueError("未知运行模式")
            if not self.cancel.is_set():
                self.result.emit({
                    **payload, "fingerprint": matcher.fingerprint,
                    "directory": str(recorder.directory), "mode": self.mode,
                })
        except Exception as exc:
            message = "已停止" if self.cancel.is_set() else str(exc)
            if recorder is not None:
                try:
                    if runner is not None:
                        recorder.event("stopped" if self.cancel.is_set() else "failure",
                                       runner.last_observation, runner.last_frame,
                                       {"message": message, "clicks": runner.clicks})
                    recorder.finish("stopped" if self.cancel.is_set() else "failed", message)
                except OSError as record_error:
                    message += f"；记录写入失败：{record_error}"
            if not self.cancel.is_set():
                self.result.emit({
                    "success": False, "message": message, "mode": self.mode,
                    "directory": str(recorder.directory) if recorder else "",
                })


class GameEntryPage(QWidget):
    def __init__(self, worker_type, settings, can_execute=lambda: True, parent=None):
        super().__init__(parent)
        self.setObjectName("gameEntryPage")
        self.worker_type, self.settings, self.can_execute = worker_type, settings, can_execute
        self.thread = None
        self.profile_path = None
        self.profile = None
        self.preview_fingerprint = None
        self.report_directory = None
        self._build_ui()
        saved = str(settings.value("game_entry/profile", "") or "")
        if saved and Path(saved).is_file():
            try:
                self.load_profile(Path(saved))
            except (ValueError, OSError) as exc:
                self.status_label.setText(f"配置未载入：{exc}")
        self._update_controls()

    @property
    def is_running(self):
        return self.thread is not None

    @property
    def is_executing(self):
        return self.thread is not None and self.thread.mode == "execute"

    def _tool(self, icon, title):
        button = QToolButton()
        button.setIcon(self.style().standardIcon(icon))
        button.setToolTip(title)
        button.setAccessibleName(title)
        button.setFixedSize(32, 30)
        return button

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header_widget = QWidget()
        header_widget.setObjectName("pageHeader")
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(14, 5, 14, 5)
        header.setSpacing(10)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(0)
        title = QLabel("游戏进入")
        title.setObjectName("pageTitle")
        subtitle = QLabel("先离线检查，再实时预演，确认画面后才允许发送一次进入操作")
        subtitle.setObjectName("pageSubtitle")
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header.addLayout(title_column)
        header.addStretch()
        self.open_button = self._tool(QStyle.SP_DialogOpenButton, "载入游戏进入配置")
        self.report_button = self._tool(QStyle.SP_DirOpenIcon, "打开本次记录目录")
        header.addWidget(self.open_button)
        header.addWidget(self.report_button)
        layout.addWidget(header_widget)
        form = QFormLayout()
        form.setContentsMargins(14, 10, 14, 0)
        self.profile_edit = QLineEdit()
        self.profile_edit.setReadOnly(True)
        self.profile_edit.setPlaceholderText("未载入配置")
        form.addRow("配置", self.profile_edit)
        row = QWidget()
        window_layout = QHBoxLayout(row)
        window_layout.setContentsMargins(0, 0, 0, 0)
        self.window_box = QComboBox()
        self.window_box.setMinimumWidth(0)
        self.window_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.window_box.addItem("未选择窗口", None)
        self.refresh_button = self._tool(QStyle.SP_BrowserReload, "刷新窗口列表")
        window_layout.addWidget(self.window_box, 1)
        window_layout.addWidget(self.refresh_button)
        form.addRow("目标窗口", row)
        layout.addLayout(form)
        self.state_label = QLabel("未观察")
        self.state_label.setObjectName("pageSubtitle")
        self.state_label.setContentsMargins(14, 6, 14, 0)
        layout.addWidget(self.state_label)
        splitter = QSplitter(Qt.Vertical)
        self.canvas = ImageColorCanvas()
        self.canvas.set_mode("pan")
        self.canvas.setMinimumSize(280, 160)
        splitter.addWidget(self.canvas)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["画面 / 事件", "识别状态", "目标匹配"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(90)
        splitter.addWidget(self.table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self.status_label = QLabel("就绪")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumHeight(38)
        self.status_label.setMaximumHeight(76)
        self.status_label.setContentsMargins(14, 0, 14, 0)
        layout.addWidget(self.status_label)
        actions = QHBoxLayout()
        actions.setContentsMargins(14, 0, 14, 10)
        self.offline_button = QPushButton("离线检查")
        self.offline_button.setIcon(self.style().standardIcon(QStyle.SP_FileDialogContentsView))
        self.preview_button = QPushButton("实时预演")
        self.preview_button.setIcon(self.style().standardIcon(QStyle.SP_DesktopIcon))
        self.execute_button = QPushButton("进入游戏")
        self.execute_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.stop_button = self._tool(QStyle.SP_MediaStop, "停止游戏进入")
        for button in (self.offline_button, self.preview_button, self.execute_button, self.stop_button):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.open_button.clicked.connect(self._open_profile)
        self.refresh_button.clicked.connect(self.refresh_windows)
        self.window_box.currentIndexChanged.connect(self._invalidate_preview)
        self.offline_button.clicked.connect(self._offline)
        self.preview_button.clicked.connect(lambda: self._start("preview"))
        self.execute_button.clicked.connect(self._execute)
        self.stop_button.clicked.connect(self.stop)
        self.report_button.clicked.connect(self._open_report)

    def load_profile(self, path):
        if self.is_running:
            raise ValueError("请先停止当前检查或执行")
        profile = load_entry_profile(path)
        self.profile_path, self.profile = Path(profile["source"]), profile
        self.profile_edit.setText(f"{profile['name']} · {self.profile_path}")
        self.profile_edit.setToolTip(str(self.profile_path))
        self.settings.setValue("game_entry/profile", str(self.profile_path))
        self.state_label.setText(
            f"{profile['name']} · 基准 {profile['reference_size'][0]}x{profile['reference_size'][1]}"
        )
        self._invalidate_preview()
        self.refresh_windows()

    def _open_profile(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, "载入游戏进入配置", str(self.profile_path or Path.home()), "JSON (*.json)"
        )
        if path:
            try:
                self.load_profile(Path(path))
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "配置未载入", str(exc))

    def refresh_windows(self):
        if self.is_running:
            return
        previous = self.window_box.currentData()
        self.window_box.clear()
        self.window_box.addItem("未选择窗口", None)
        try:
            windows = self.worker_type._enumerate_windows()
            selected = 0
            matching = []
            for window in windows:
                self.window_box.addItem(
                    f"{window.get('title', '')} · {window.get('process_name', '')} · {window['hwnd']}",
                    window,
                )
                index = self.window_box.count() - 1
                if previous and window == previous:
                    selected = index
                if self.profile:
                    criteria = self.profile["window"]
                    if (criteria["title_contains"] or criteria["process_name"]) and self.worker_type._window_matches(
                        window, criteria["title_contains"], criteria["process_name"]
                    ):
                        matching.append(index)
            if not selected and len(matching) == 1:
                selected = matching[0]
            self.window_box.setCurrentIndex(selected)
        except Exception as exc:
            self.status_label.setText(f"刷新窗口失败：{exc}")
        self._update_controls()

    def _invalidate_preview(self, *_args):
        self.preview_fingerprint = None
        self._update_controls()

    def _update_controls(self):
        busy = self.is_running
        configured = self.profile_path is not None
        window = self.window_box.currentData() is not None
        self.open_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)
        self.window_box.setEnabled(not busy)
        self.offline_button.setEnabled(not busy and configured)
        self.preview_button.setEnabled(not busy and configured and window)
        self.execute_button.setEnabled(not busy and window and bool(self.preview_fingerprint))
        self.stop_button.setEnabled(busy)
        self.report_button.setEnabled(self.report_directory is not None)

    def _offline(self):
        directory = QFileDialog.getExistingDirectory(
            self, "选择采集图片目录", str(self.settings.value("game_entry/images", Path.home()) or Path.home())
        )
        if directory:
            self.settings.setValue("game_entry/images", directory)
            self._start("offline", images=Path(directory))

    def _execute(self):
        if not self.preview_fingerprint or self.is_running:
            return
        if not self.can_execute():
            QMessageBox.warning(self, "无法启动", "请先停止其他自动化任务，避免同时向游戏发送输入")
            return
        window = self.window_box.currentData()
        fingerprint = self.preview_fingerprint
        choice = QMessageBox.question(
            self, "确认进入游戏",
            f"目标：{window['title']}\n将最多点击一次已配置的进入按钮。\n遇到未知画面、提示弹窗或超时会停止。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if choice == QMessageBox.Yes and fingerprint == self.preview_fingerprint and self.can_execute():
            self._start("execute", expected_fingerprint=fingerprint)

    def _start(self, mode, *, images=None, expected_fingerprint=None):
        if self.is_running or self.profile_path is None:
            return
        if mode == "execute" and (
            not expected_fingerprint or expected_fingerprint != self.preview_fingerprint
            or not self.can_execute()
        ):
            self.status_label.setText("请先完成实时预演并停止其他自动化任务")
            return
        window = self.window_box.currentData()
        if mode != "offline" and window is None:
            return
        self.preview_fingerprint = None
        self.table.setRowCount(0)
        self.status_label.setText({"offline": "正在离线检查", "preview": "正在只读预演",
                                   "execute": "正在观察游戏画面"}[mode])
        self.thread = EntryThread(
            self.worker_type, self.profile_path, mode, window=window, images=images,
            output_root=self.profile_path.parent / "reports",
            expected_fingerprint=expected_fingerprint, parent=self,
        )
        self.thread.observation.connect(self._observation)
        self.thread.notice.connect(self._notice)
        self.thread.result.connect(self._result)
        self.thread.finished.connect(self._finished)
        self.thread.start()
        self._update_controls()

    def _notice(self, message):
        if self.thread is not None and not self.thread.cancel.is_set():
            self.status_label.setText(message)

    def _observation(self, payload):
        if self.thread is None or self.thread.cancel.is_set():
            return
        observation = payload["observation"]
        self.state_label.setText(observation["name"] + (f" · {observation['reason']}" if observation["reason"] else ""))
        if payload["frame"] is not None:
            self.canvas.set_frame(payload["frame"])
            self.canvas.hit_rect = []
            self.canvas.hit_points = []
            self.canvas.hit_click = tuple(observation["point"]) if observation["point"] else None
            self.canvas.viewport().update()
        if self.table.rowCount() >= 200:
            self.table.removeRow(0)
        row = self.table.rowCount()
        self.table.insertRow(row)
        scores = [
            f"{item['score']:.3f}/{item['pixel']:.3f}"
            for item in observation["evidence"] if item["state"] == observation["state"]
        ]
        event = {
            "observe": "观察", "revalidate": "点击前复核", "before_action": "准备点击",
            "action_sent": "已发送点击", "success": "确认成功",
        }.get(payload["event"], payload["event"])
        for column, value in enumerate((event, observation["name"], " · ".join(scores) or "-")):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            self.table.setItem(row, column, item)
        self.table.scrollToBottom()

    def _result(self, payload):
        if self.thread is None or self.thread.cancel.is_set():
            return
        self.status_label.setText(payload["message"])
        if payload.get("directory"):
            self.report_directory = Path(payload["directory"])
            self.status_label.setToolTip(str(self.report_directory))
        if (
            payload["success"] and payload["mode"] == "preview"
            and payload["observation"]["role"] in {"start", "ready", "loading"}
        ):
            self.preview_fingerprint = payload["fingerprint"]
        self._update_controls()

    def _finished(self):
        if self.thread is not None:
            if self.thread.cancel.is_set():
                self.status_label.setText("已停止")
            self.thread.deleteLater()
            self.thread = None
        self._update_controls()

    def stop(self):
        if self.thread is not None:
            self.thread.stop()
            self.preview_fingerprint = None
            self.status_label.setText("正在安全停止")
            self._update_controls()

    def _open_report(self):
        if self.report_directory is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report_directory)))
