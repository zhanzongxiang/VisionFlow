from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

import app


def window_info(hwnd: int, pid: int, title: str = "MuMu") -> dict:
    return {
        "hwnd": hwnd, "process_id": pid, "title": title,
        "process_name": "MuMuNxDevice.exe", "process_path": r"C:\MuMu\MuMuNxDevice.exe",
        "x": 0, "y": 0, "width": 1280, "height": 760,
        "client_width": 1280, "client_height": 720,
    }


class TargetOwnershipTests(unittest.TestCase):
    def make_worker(self, window: dict, name: str, serial: str = ""):
        worker = app.ScriptWorker(
            [], Path.cwd(), task_name=name,
            initial_step={
                "type": "find_window", "title_contains": window["title"],
                "process_name": window["process_name"], "window_timeout": 0.2,
            },
        )
        worker._enumerate_windows = Mock(side_effect=lambda **_: [dict(window)])
        worker._resolve_background_input_handle = Mock()
        worker._background_input_hwnd = Mock(return_value=window["hwnd"])
        backend = {"serial": serial} if serial else None

        def resolve():
            worker._emulator_capture_backend = backend
            return backend

        worker._resolve_emulator_capture_backend = Mock(side_effect=resolve)
        worker.results = []
        worker.completed.connect(lambda *result: worker.results.append(result), Qt.DirectConnection)
        self.addCleanup(worker._release_window_targets)
        return worker

    def run_pair(self, first, second) -> None:
        entered, released = threading.Event(), threading.Event()

        def hold():
            entered.set()
            if not released.wait(5):
                raise RuntimeError("Test task was not released")
            first._check_stopped()

        first._run_linear_steps = hold
        thread = threading.Thread(target=first.run)
        thread.start()
        try:
            self.assertTrue(entered.wait(2), first.results)
            second.run()
        finally:
            released.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_same_window_is_rejected_before_second_task_executes(self) -> None:
        target = window_info(101, 1001)
        first = self.make_worker(target, "first")
        second = self.make_worker(target, "second")
        second._run_linear_steps = Mock()
        self.run_pair(first, second)
        self.assertTrue(first.results[-1][0])
        self.assertFalse(second.results[-1][0])
        self.assertIn("first", second.results[-1][1])
        self.assertIn("\u5360\u7528", second.results[-1][1])
        second._resolve_background_input_handle.assert_not_called()
        second._run_linear_steps.assert_not_called()

    def test_mumu_main_and_renderer_in_same_process_cannot_run_together(self) -> None:
        first = self.make_worker(window_info(101, 1001, "MuMu main"), "first")
        second = self.make_worker(window_info(102, 1001, "MuMu renderer"), "second")
        self.run_pair(first, second)
        self.assertFalse(second.results[-1][0])

    def test_same_adb_device_is_rejected_even_with_different_windows(self) -> None:
        first = self.make_worker(window_info(101, 1001), "first", "127.0.0.1:16384")
        second = self.make_worker(window_info(202, 2002), "second", "127.0.0.1:16384")
        second._run_linear_steps = Mock()
        self.run_pair(first, second)
        self.assertFalse(second.results[-1][0])
        second._run_linear_steps.assert_not_called()
        third = self.make_worker(window_info(202, 2002), "third", "127.0.0.1:16416")
        third.run()
        self.assertTrue(third.results[-1][0])

    def test_different_devices_really_enter_their_flows_concurrently(self) -> None:
        first = self.make_worker(window_info(101, 1001), "first", "127.0.0.1:16384")
        second = self.make_worker(window_info(202, 2002), "second", "127.0.0.1:16416")
        second._run_linear_steps = Mock()
        self.run_pair(first, second)
        self.assertTrue(first.results[-1][0])
        self.assertTrue(second.results[-1][0])
        second._run_linear_steps.assert_called_once()

    def test_regular_windows_in_one_process_can_run_concurrently(self) -> None:
        target = window_info(101, 1001)
        target["process_name"] = "editor.exe"
        target["process_path"] = r"C:\Tools\editor.exe"
        first = self.make_worker(target, "first")
        second = self.make_worker({**target, "hwnd": 202}, "second")
        self.run_pair(first, second)
        self.assertTrue(second.results[-1][0])

    def test_claim_is_released_before_completion_after_success_error_and_stop(self) -> None:
        target = window_info(101, 1001)
        for outcome in ("success", "error", "stop", "binding_error"):
            with self.subTest(outcome=outcome):
                first = self.make_worker(target, "first")
                second = self.make_worker(target, "second")
                if outcome == "error":
                    first._run_linear_steps = Mock(side_effect=app.AutomationError("test failure"))
                elif outcome == "stop":
                    def cancel():
                        first.stop()
                        first._check_stopped()
                    first._run_linear_steps = cancel
                elif outcome == "binding_error":
                    first._resolve_background_input_handle.side_effect = app.AutomationError("binding failed")
                first.completed.connect(lambda *_: second.run(), Qt.DirectConnection)
                first.run()
                self.assertEqual(first.results[-1][0], outcome == "success")
                self.assertTrue(second.results[-1][0], second.results)

    def test_readonly_window_lookup_does_not_reserve_a_target(self) -> None:
        target = window_info(101, 1001)
        running = self.make_worker(target, "running")
        readonly = self.make_worker(target, "readonly")
        readonly._run_linear_steps = lambda: self.fail("Read-only probe ran the flow")
        running._run_linear_steps = lambda: readonly._find_window(readonly.initial_step)
        running.run()
        self.assertTrue(running.results[-1][0])

    def test_parallel_image_clicks_keep_frames_origins_and_adb_serials_separate(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            barrier = threading.Barrier(2)
            workers = []
            for index in range(2):
                template = np.random.default_rng(index).integers(0, 256, (12, 14, 3), dtype=np.uint8)
                frame = np.zeros((60, 80, 3), dtype=np.uint8)
                x, y = 10 + index * 30, 15 + index * 10
                frame[y:y + 12, x:x + 14] = template
                path = root / f"template-{index}.png"
                path.write_bytes(cv2.imencode(".png", template)[1].tobytes())
                payload = cv2.imencode(".png", frame)[1].tobytes()
                origin = (100 + index * 500, 200 + index * 100)
                worker = app.ScriptWorker(
                    [{"type": "window_click_image", "image": str(path),
                      "confidence": 0.95, "timeout": 3}], root,
                )
                worker.last_window = {}
                worker._emulator_capture_backend = {
                    "adb": Path("test-adb.exe"), "serial": f"127.0.0.1:{16384 + index * 32}",
                    "adb_ready": True,
                }
                def command_result(command, *, timeout, data=payload):
                    return subprocess.CompletedProcess(
                        command, 0, data if "screencap" in command else b"", b"",
                    )

                worker._run_cancellable_command = Mock(side_effect=command_result)

                def capture(current=worker, offset=origin):
                    barrier.wait(timeout=3)
                    image = current._capture_emulator_frame(80, 60)
                    current._last_capture_backend = "ADB"
                    current.last_window["adb_capture_origin"] = offset
                    return cv2, image, offset

                worker._capture_window = Mock(side_effect=capture)
                worker._capture = Mock(side_effect=AssertionError("Used the desktop"))
                worker.results = []
                worker.completed.connect(lambda *result, current=worker: current.results.append(result), Qt.DirectConnection)
                workers.append(worker)
            threads = [threading.Thread(target=worker.run) for worker in workers]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            for index, worker in enumerate(workers):
                self.assertTrue(worker.results[-1][0], worker.results)
                commands = [call.args[0] for call in worker._run_cancellable_command.call_args_list]
                serial = f"127.0.0.1:{16384 + index * 32}"
                self.assertTrue(all(command[1:3] == ["-s", serial] for command in commands))
                self.assertEqual(commands[-1][3:], ["shell", "input", "tap", str(17 + index * 30), str(21 + index * 10)])
                worker._capture.assert_not_called()


class MultitaskLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        settings = patch.object(
            app, "QSettings",
            side_effect=lambda *_: QSettings(str(self.root / "settings.ini"), QSettings.IniFormat),
        )
        settings.start()
        self.addCleanup(settings.stop)
        self.window = app.MainWindow()
        self.window.current_file = self.root / "script.json"
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window._autosave_timer.stop)

    def test_adding_selected_task_preserves_other_tasks_logs(self) -> None:
        other = app.default_window_task(2)
        other["title_contains"] = "target"
        self.window.window_tasks.append(other)
        self.window.window_task_runs[id(self.window.window_tasks[0])] = {"worker": Mock()}
        self.window._append_log("first task is still running")
        with patch.object(app.ScriptWorker, "_find_window"):
            self.window._start_window_task(1)
            try:
                self.assertIn("first task is still running", self.window.log_view.toPlainText())
                deadline = time.monotonic() + 3
                while id(other) in self.window.window_task_runs and time.monotonic() < deadline:
                    self.qt_app.processEvents()
                    time.sleep(0.01)
                self.assertNotIn(id(other), self.window.window_task_runs)
            finally:
                self.window.window_task_runs.pop(id(self.window.window_tasks[0]), None)
                self.window._stop_all_window_tasks()
                self.window._wait_for_window_tasks()

    def test_run_all_preserves_logs_if_a_task_is_already_running(self) -> None:
        self.window.window_task_runs[123] = {"worker": Mock()}
        self.window._append_log("keep active session")
        with patch.object(self.window, "_start_window_task") as start:
            self.window._run_all_window_tasks()
            start.assert_called_once_with(0, clear_log=False)
        self.assertIn("keep active session", self.window.log_view.toPlainText())
        self.window.window_task_runs.clear()

    def test_new_batch_without_running_tasks_starts_a_fresh_log(self) -> None:
        self.window._append_log("old session")
        with patch.object(self.window, "_start_window_task"):
            self.window._run_all_window_tasks()
        self.assertNotIn("old session", self.window.log_view.toPlainText())


if __name__ == "__main__":
    unittest.main()
