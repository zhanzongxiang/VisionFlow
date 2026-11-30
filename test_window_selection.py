from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import app


def window_info(hwnd: int, title: str) -> dict:
    return {
        "hwnd": hwnd, "title": title, "process_name": "MuMuNxDevice.exe",
        "process_path": r"C:\MuMu\MuMuNxDevice.exe", "process_id": hwnd + 1000,
        "x": 0, "y": 0, "width": 1280, "height": 760,
        "client_width": 1280, "client_height": 720,
    }


TITLE = "MuMu\u5b89\u5353\u8bbe\u5907"


class WindowLookupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.main = window_info(101, TITLE)
        self.second = window_info(202, TITLE + "-1")
        self.worker = app.ScriptWorker([], Path.cwd())
        self.worker._enumerate_windows = Mock(return_value=[self.second, self.main])
        self.worker._resolve_background_input_handle = Mock()
        self.worker._resolve_emulator_capture_backend = Mock(return_value=None)
        self.worker._background_input_hwnd = Mock(return_value=101)
        self.step = {
            "title_contains": TITLE, "process_name": "MuMuNxDevice.exe",
            "window_timeout": 0.1,
        }

    def test_complete_title_wins_over_suffixed_title_in_either_order(self) -> None:
        for windows in ([self.second, self.main], [self.main, self.second]):
            self.worker._enumerate_windows.return_value = windows
            self.assertEqual(self.worker._find_window(self.step)["hwnd"], 101)

    def test_unique_keyword_still_finds_window(self) -> None:
        self.worker._enumerate_windows.return_value = [self.second]
        self.assertEqual(self.worker._find_window(self.step)["hwnd"], 202)

    def test_ambiguous_keyword_does_not_choose_first_window(self) -> None:
        self.step["title_contains"] = "MuMu"
        with self.assertRaisesRegex(app.AutomationError, "\u591a\u4e2a\u7a97\u53e3"):
            self.worker._find_window(self.step)
        self.worker._resolve_background_input_handle.assert_not_called()

    def test_explicit_selection_distinguishes_identical_titles(self) -> None:
        self.second["title"] = TITLE
        self.step["selected_window"] = dict(self.main)
        self.assertEqual(self.worker._find_window(self.step)["hwnd"], 101)
        self.worker._enumerate_windows.assert_called_with(include_hidden=True)

    def test_closed_or_replaced_selection_never_falls_back(self) -> None:
        self.step["selected_window"] = dict(self.main)
        for windows in (
            [self.second],
            [{**self.main, "process_id": 9999}, self.second],
            [{**self.main, "title": "Other"}, self.second],
        ):
            with self.subTest(windows=windows):
                self.worker._enumerate_windows.return_value = windows
                with self.assertRaisesRegex(app.AutomationError, "\u91cd\u65b0\u9009\u62e9"):
                    self.worker._find_window(self.step)
        self.worker._resolve_background_input_handle.assert_not_called()


class WindowSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        settings_path = self.root / "settings.ini"
        settings = patch.object(
            app, "QSettings",
            side_effect=lambda *_args: QSettings(str(settings_path), QSettings.IniFormat),
        )
        settings.start()
        self.addCleanup(settings.stop)
        self.main = window_info(101, TITLE)
        self.second = window_info(202, TITLE + "-1")
        self.windows = [self.second, self.main]
        enumeration = patch.object(
            app.ScriptWorker, "_enumerate_windows", side_effect=lambda **_kwargs: self.windows,
        )
        enumeration.start()
        self.addCleanup(enumeration.stop)
        self.window = app.MainWindow()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window._autosave_timer.stop)
        self.task = self.window.window_tasks[0]
        self.task["title_contains"] = TITLE
        self.task["process_name"] = "MuMuNxDevice.exe"
        self.window._refresh_window_task_list(0)

    def select_main(self) -> None:
        combo = self.window.task_window_choice_box
        combo.setCurrentIndex(0)
        for index in range(1, combo.count()):
            if combo.itemData(index)["hwnd"] == self.main["hwnd"]:
                combo.setCurrentIndex(index)
                return
        self.fail("Main window is missing")

    def test_legacy_task_displays_complete_title_instead_of_first_match(self) -> None:
        self.assertEqual(self.window.task_window_choice_box.currentData()["hwnd"], 101)

    def test_manual_selection_survives_refresh_order_and_task_switch(self) -> None:
        self.second["title"] = TITLE
        self.window._refresh_task_window_choices()
        self.select_main()
        self.windows.reverse()
        self.window._refresh_window_task_list(0)
        self.assertEqual(self.window.task_window_choice_box.currentData()["hwnd"], 101)
        other = app.default_window_task(2)
        self.window.window_tasks.append(other)
        self.window._refresh_window_task_list(1)
        self.window.task_list.setCurrentRow(0)
        self.assertEqual(self.window.task_window_choice_box.currentData()["hwnd"], 101)
        self.assertEqual(
            self.window._task_script_steps(self.task)[0]["selected_window"]["hwnd"], 101,
        )

    def test_missing_selection_remains_marked_instead_of_switching_instances(self) -> None:
        self.select_main()
        self.windows = [self.second]
        self.window._refresh_task_window_choices()
        combo = self.window.task_window_choice_box
        self.assertEqual(combo.currentData()["hwnd"], 101)
        self.assertIn("\u5931\u6548", combo.currentText())

    def test_editing_window_criteria_releases_manual_binding(self) -> None:
        self.select_main()
        self.window.task_title_edit.setText(self.second["title"])
        self.assertNotIn("selected_window", self.window._task_script_steps(self.task)[0])

    def test_runtime_handles_are_not_written_to_export_or_draft(self) -> None:
        self.select_main()
        self.window._write_autosave()
        payload = json.loads(str(self.window._draft_settings.value("draft")))
        self.assertNotIn("selected_window", payload["window_tasks"][0])
        self.assertNotIn("hwnd", json.dumps(payload))
        destination = self.root / "script.json"
        with patch.object(app.QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            self.assertTrue(self.window._export_json())
        self.assertNotIn("hwnd", destination.read_text(encoding="utf-8"))

    def test_run_button_passes_selected_window_to_worker(self) -> None:
        self.select_main()
        step = app.default_step("wait")
        step["seconds"] = 0
        self.task["flow"] = app.flow_from_steps([step])
        self.window._bind_task_steps(0)
        with patch.object(app.ScriptWorker, "_find_window") as find:
            self.window._run_selected_window_task()
            try:
                deadline = time.monotonic() + 3
                while self.window.window_task_runs and time.monotonic() < deadline:
                    self.qt_app.processEvents()
                    time.sleep(0.01)
                self.assertFalse(self.window.window_task_runs)
                find.assert_called_once()
                self.assertEqual(find.call_args.args[0]["selected_window"]["hwnd"], 101)
                self.assertEqual(self.window.task_window_choice_box.currentData()["hwnd"], 101)
            finally:
                self.window._stop_all_window_tasks()
                self.window._wait_for_window_tasks()


if __name__ == "__main__":
    unittest.main()
