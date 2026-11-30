from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import app
from image_color_tool import ImageColorPage, VisualToolThread, write_png
from visual_rules import find_color_pattern, validate_color_points, validate_region


POINTS = [
    {"dx": 0, "dy": 0, "rgb": [240, 30, 20]},
    {"dx": -3, "dy": 2, "rgb": [10, 220, 80]},
]


def pattern_frame():
    frame = np.zeros((30, 45, 3), dtype=np.uint8)
    frame[10, 20] = POINTS[0]["rgb"][::-1]
    frame[12, 17] = POINTS[1]["rgb"][::-1]
    return frame


class VisualRuleTests(unittest.TestCase):
    def test_find_color_pattern_uses_rgb_and_negative_offsets(self):
        match = find_color_pattern(pattern_frame(), POINTS, 0)
        self.assertEqual(match.location, (20, 10))
        self.assertEqual(match.count, 1)
        self.assertAlmostEqual(match.score, 1.0)

    def test_region_requires_all_feature_points_inside_and_restores_original_coords(self):
        frame = pattern_frame()
        self.assertEqual(find_color_pattern(frame, POINTS, 0, [15, 8, 8, 8]).location, (20, 10))
        self.assertIsNone(find_color_pattern(frame, POINTS, 0, [20, 8, 8, 8]).location)
        with self.assertRaisesRegex(ValueError, "超出"):
            find_color_pattern(frame, POINTS, 0, [40, 0, 10, 10])

    def test_tolerance_is_per_channel_and_does_not_overflow(self):
        frame = pattern_frame()
        frame[10, 20, 2] = 245
        self.assertIsNone(find_color_pattern(frame, POINTS, 4).location)
        self.assertEqual(find_color_pattern(frame, POINTS, 5).location, (20, 10))
        bright = np.full((2, 3, 3), 255, np.uint8)
        result = find_color_pattern(bright, [{"dx": 0, "dy": 0, "rgb": [250, 250, 250]}], 10)
        self.assertEqual(result.count, 6)

    def test_duplicate_or_invalid_color_rules_are_rejected(self):
        for points in (
            [], POINTS + [POINTS[0]], [{"dx": 1, "dy": 0, "rgb": [10, 20, 30]}],
            [{"dx": 0, "dy": 0, "rgb": [-1, 20, 30]}],
            [{"dx": 0.5, "dy": 0, "rgb": [1, 2, 3]}],
        ):
            with self.subTest(points=points), self.assertRaises(ValueError):
                validate_color_points(points)
        for region in ([0, 0, 0, 5], [-1, 0, 5, 5], [1, 2], [0, 0, 2.5, 3]):
            with self.subTest(region=region), self.assertRaises(ValueError):
                validate_region(region)

    def test_cancellation_is_checked_between_color_masks(self):
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            find_color_pattern(
                pattern_frame(), POINTS, 0, check_cancelled=Mock(side_effect=RuntimeError("stopped"))
            )


class ImageColorToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        self.page = ImageColorPage(app.ScriptWorker, settings, lambda: self.root, lambda: self.root)
        self.addCleanup(self.page.deleteLater)

    def drain(self, page=None):
        page = page or self.page
        deadline = time.monotonic() + 5
        while page.thread is not None and time.monotonic() < deadline:
            self.application.processEvents()
            QTest.qWait(10)
        self.assertIsNone(page.thread)

    def main_window(self):
        with patch.object(app, "QSettings", return_value=QSettings(
            str(self.root / "main.ini"), QSettings.IniFormat
        )):
            window = app.MainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window._autosave_timer.stop)
        self.addCleanup(window._close_timer.stop)
        return window

    def test_canvas_samples_original_pixel_after_zoom_and_selection_is_inclusive(self):
        page = self.page
        page.resize(1000, 700)
        page.set_frame(pattern_frame())
        page.show()
        self.application.processEvents()
        page.canvas.set_zoom(800)
        self.application.processEvents()
        position = page.canvas.mapFromScene(20.5, 10.5)
        QTest.mouseClick(page.canvas.viewport(), Qt.LeftButton, pos=position)
        self.assertEqual(page.samples[0], {"x": 20, "y": 10, "rgb": [240, 30, 20]})

        page.canvas.set_mode("crop")
        start = page.canvas.mapFromScene(17.5, 8.5)
        end = page.canvas.mapFromScene(22.5, 13.5)
        QTest.mousePress(page.canvas.viewport(), Qt.LeftButton, pos=start)
        QTest.mouseMove(page.canvas.viewport(), end)
        QTest.mouseRelease(page.canvas.viewport(), Qt.LeftButton, pos=end)
        self.assertEqual(page.template.shape[:2], (6, 6))
        self.assertEqual(page.template[2, 3].tolist(), [20, 30, 240])
        page.hide()

    def test_deleting_anchor_rebuilds_relative_offsets(self):
        for point in ({"x": 20, "y": 10, "rgb": [240, 30, 20]},
                      {"x": 17, "y": 12, "rgb": [10, 220, 80]}):
            self.page._add_sample(point)
        self.assertEqual(self.page.color_points(), POINTS)
        self.page.point_table.selectRow(0)
        self.page._remove_sample()
        self.assertEqual(self.page.color_points(), [{"dx": 0, "dy": 0, "rgb": [10, 220, 80]}])

    def test_read_only_color_test_and_changes_invalidate_insertion(self):
        self.page.set_frame(pattern_frame())
        self.page._add_sample({"x": 20, "y": 10, "rgb": [240, 30, 20]})
        self.page._add_sample({"x": 17, "y": 12, "rgb": [10, 220, 80]})
        with patch.object(app.ScriptWorker, "_mouse_action") as mouse:
            self.page._test()
            self.drain()
            mouse.assert_not_called()
        self.assertTrue(self.page.test_passed)
        self.assertTrue(self.page.insert_button.isEnabled())
        self.page.tolerance_spin.setValue(9)
        self.assertFalse(self.page.test_passed)
        self.assertFalse(self.page.insert_button.isEnabled())

    def test_template_test_crop_region_and_offsets_use_identical_runtime_geometry(self):
        rng = np.random.default_rng(42)
        frame = rng.integers(0, 255, (90, 120, 3), dtype=np.uint8)
        self.page.set_frame(frame)
        self.page._rectangle_selected("crop", [47, 23, 16, 14])
        self.page._rectangle_selected("region", [40, 20, 40, 40])
        self.page._test()
        self.drain()
        self.assertTrue(self.page.test_passed)
        self.assertEqual(self.page.canvas.hit_rect, [47, 23, 16, 14])
        self.assertIsNone(self.page.template_path)
        with patch("image_color_tool.QFileDialog.getSaveFileName", return_value=(str(self.root / "模板.png"), "")):
            self.assertTrue(self.page._save_template())
        self.assertTrue(self.page.test_passed)
        step = self.page.build_step("click")
        self.assertEqual(step["search_region"], [40, 20, 40, 40])
        worker = app.ScriptWorker([], self.root)
        worker._capture_window = Mock(return_value=(cv2, frame, (100, 200)))
        self.assertEqual(worker._wait_for_window_image(step), (155, 230))

    def test_color_rule_round_trip_and_invalid_rule_leaves_state_untouched(self):
        path = self.root / "rule.json"
        step = {
            "type": "window_click_color", "color_points": POINTS, "color_tolerance": 8,
            "require_unique": True, "search_region": [10, 2, 24, 24],
            "offset_x": 4, "offset_y": -2,
        }
        path.write_text(json.dumps({"version": 1, "step": step, "anchor": [20, 10]}), encoding="utf-8")
        self.page.load_rule(path)
        loaded = self.page.build_step("click")
        for name, value in step.items():
            self.assertEqual(loaded[name], value)
        path.write_text(json.dumps({"version": 1, "step": {**step, "color_points": []}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.page.load_rule(path)
        self.assertEqual(self.page.color_points(), POINTS)

    def test_import_template_resolves_relative_chinese_path(self):
        frame = pattern_frame()
        write_png(self.root / "素材.png", frame)
        path = self.root / "rule.json"
        path.write_text(json.dumps({
            "version": 1, "step": {"type": "window_wait_image", "image": "素材.png"}
        }, ensure_ascii=False), encoding="utf-8")
        self.page.load_rule(path)
        self.assertTrue(self.page.template_path.samefile(self.root / "素材.png"))
        np.testing.assert_array_equal(self.page.template, frame)

    def test_export_preserves_selected_click_action_and_one_pixel_region(self):
        self.page.set_frame(pattern_frame())
        self.page._add_sample({"x": 20, "y": 10, "rgb": [240, 30, 20]})
        self.page.action_box.setCurrentIndex(1)
        self.page._rectangle_selected("region", [20, 10, 1, 1])
        self.assertEqual(self.page.search_region(), [20, 10, 1, 1])
        path = self.root / "rule.json"
        with patch("image_color_tool.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.page._save_rule()
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["step"]["type"], "window_click_color")
        self.page.load_rule(path)
        self.assertEqual(self.page.action_box.currentData(), "click")
        self.page.region_check.setChecked(False)
        self.page.region_check.setChecked(True)
        self.assertEqual(self.page.search_region(), [20, 10, 1, 1])

    def test_import_rejects_out_of_range_or_fractional_values_without_mutating_state(self):
        path = self.root / "rule.json"
        step = {
            "type": "window_click_color", "color_points": POINTS, "color_tolerance": 8,
            "search_region": [10, 2, 24, 24],
        }
        data = {"version": 1, "step": step, "anchor": [20, 10]}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.page.load_rule(path)
        previous = self.page.build_step("click")
        for field, value in (
            ("color_tolerance", 256), ("color_tolerance", 1.25), ("color_tolerance", True),
            ("confidence", 0.02), ("timeout", 0), ("timeout", float("inf")),
            ("offset_x", 100001), ("require_unique", "false"),
            ("search_region", [100001, 0, 1, 1]),
        ):
            with self.subTest(field=field, value=value):
                path.write_text(json.dumps({**data, "step": {**step, field: value}}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.page.load_rule(path)
                self.assertEqual(self.page.build_step("click"), previous)
        for anchor in ([20.5, 10], [-1, 10], [100000, 100000]):
            with self.subTest(anchor=anchor):
                path.write_text(json.dumps({**data, "anchor": anchor}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.page.load_rule(path)
                self.assertEqual(self.page.build_step("click"), previous)

    def test_changed_template_file_cannot_be_inserted_after_successful_test(self):
        self.page.set_frame(pattern_frame())
        self.page._rectangle_selected("crop", [15, 7, 12, 10])
        path = self.root / "template.png"
        with patch("image_color_tool.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.assertTrue(self.page._save_template())
        self.page._test()
        self.drain()
        self.assertTrue(self.page.test_passed)
        inserted = Mock()
        self.page.step_requested.connect(inserted)
        write_png(path, np.full_like(self.page.template, 255))
        self.page._insert()
        inserted.assert_not_called()
        self.assertFalse(self.page.test_passed)
        self.assertIn("模板文件已变化", self.page.result_label.text())

    def test_cancel_discards_capture_result_and_never_dispatches_input(self):
        started = Mock()

        class FakeWorker(app.ScriptWorker):
            @staticmethod
            def _enumerate_windows(include_hidden=False):
                return [{"hwnd": 5, "process_name": "demo.exe", "title": "Demo"}]

            def _resolve_background_input_handle(self, _window):
                pass

            def _resolve_emulator_capture_backend(self):
                return None

            def _capture_window(self):
                started()
                while not self.stop_event.is_set():
                    self.stop_event.wait(0.01)
                return cv2, pattern_frame(), (10, 20)

        self.page.worker_type = FakeWorker
        self.page._start_thread("capture", window=FakeWorker._enumerate_windows()[0])
        deadline = time.monotonic() + 3
        while not started.called and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(started.called)
        self.page.stop()
        self.drain()
        self.assertIsNone(self.page.frame)
        self.assertFalse(self.page.test_passed)
        self.assertEqual(self.page.result_label.text(), "已停止")

    def test_worker_color_click_respects_origin_and_click_offset(self):
        worker = app.ScriptWorker([], self.root)
        worker._capture_window = Mock(return_value=(cv2, pattern_frame(), (-30, 100)))
        worker._mouse_action = Mock()
        worker.execute_step({
            "type": "window_click_color", "color_points": POINTS, "color_tolerance": 0,
            "offset_x": 5, "offset_y": -1,
        })
        worker._mouse_action.assert_called_once_with("click", -5, 109)

    def test_ambiguous_pattern_does_not_click(self):
        frame = pattern_frame()
        frame[10, 30] = POINTS[0]["rgb"][::-1]
        frame[12, 27] = POINTS[1]["rgb"][::-1]
        worker = app.ScriptWorker([], self.root)
        worker._capture_window = Mock(return_value=(cv2, frame, (0, 0)))
        worker._mouse_action = Mock()
        with self.assertRaisesRegex(app.AutomationError, "候选 2"):
            worker.execute_step({
                "type": "window_click_color", "color_points": POINTS, "color_tolerance": 0,
                "timeout": 0.1,
            })
        worker._mouse_action.assert_not_called()

    def test_color_cancellation_during_capture_or_after_recognition_prevents_click(self):
        for stage in ("capture", "recognition"):
            with self.subTest(stage=stage):
                worker = app.ScriptWorker([], self.root)
                worker._mouse_action = Mock()
                worker._capture_window = Mock(return_value=(cv2, pattern_frame(), (0, 0)))

                def cancel_capture():
                    worker.stop()
                    return cv2, pattern_frame(), (0, 0)

                def cancel_recognition(_step):
                    worker.stop()
                    return (20, 10)

                if stage == "capture":
                    worker._capture_window.side_effect = cancel_capture
                else:
                    worker._wait_for_window_color = cancel_recognition
                with self.assertRaisesRegex(app.AutomationError, "用户已停止"):
                    worker.execute_step({
                        "type": "window_click_color", "color_points": POINTS, "color_tolerance": 0,
                    })
                worker._mouse_action.assert_not_called()

    def test_invalid_image_region_fails_immediately_without_retry_or_click(self):
        path = self.root / "template.png"
        write_png(path, pattern_frame()[7:17, 15:27])
        for kind, capture in (
            ("click_image", "_capture"), ("window_click_image", "_capture_window"),
        ):
            with self.subTest(kind=kind):
                worker = app.ScriptWorker([], self.root)
                setattr(worker, capture, Mock(return_value=(cv2, pattern_frame(), (0, 0))))
                worker._mouse_action = Mock()
                worker._sleep = Mock()
                with self.assertRaisesRegex(app.AutomationError, "搜索范围超出"):
                    worker.execute_step({
                        "type": kind, "image": str(path), "search_region": [40, 0, 10, 10],
                    })
                getattr(worker, capture).assert_called_once()
                worker._sleep.assert_not_called()
                worker._mouse_action.assert_not_called()

    def test_small_window_has_no_horizontal_overflow_and_footer_stays_visible(self):
        window = self.main_window()
        previous_style = self.application.styleSheet()
        self.application.setStyleSheet(app.APP_STYLESHEET)
        self.addCleanup(self.application.setStyleSheet, previous_style)
        app.configure_ui_font(self.application)
        page = window.image_color_page
        page.set_frame(pattern_frame())
        window.main_tabs.setCurrentWidget(page)
        window.resize(920, 620)
        window.show()
        self.application.processEvents()
        self.assertLessEqual(page.options_scroll.widget().width(), page.options_scroll.viewport().width())
        for button in (page.test_button, page.insert_button):
            top_left = button.mapTo(page, QPoint(0, 0))
            bottom_right = button.mapTo(page, button.rect().bottomRight())
            self.assertTrue(page.rect().contains(top_left))
            self.assertTrue(page.rect().contains(bottom_right))
            self.assertGreaterEqual(top_left.x(), page.canvas.mapTo(page, QPoint(
                page.canvas.width(), 0
            )).x())
        window.hide()

    def test_close_cancels_capture_and_keeps_thread_owner_alive_until_finished(self):
        window = self.main_window()
        started = Mock()

        class SlowWorker(app.ScriptWorker):
            def _capture_window(self):
                started()
                self.stop_event.wait(3)
                time.sleep(0.08)
                return cv2, pattern_frame(), (0, 0)

        page = window.image_color_page
        page.worker_type = SlowWorker
        page.set_frame(pattern_frame())
        page._add_sample({"x": 20, "y": 10, "rgb": [240, 30, 20]})
        window_info = {"hwnd": 1, "process_name": "demo.exe"}
        with patch.object(SlowWorker, "_enumerate_windows", return_value=[window_info]), \
             patch.object(SlowWorker, "_resolve_background_input_handle"), \
             patch.object(SlowWorker, "_resolve_emulator_capture_backend"), \
             patch.object(window, "_confirm_discard", return_value=True) as confirm, \
             patch.object(window, "close"):
            page._start_thread("capture", window=window_info)
            deadline = time.monotonic() + 3
            while not started.called and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(started.called)
            event = QCloseEvent()
            window.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertIsNotNone(page.thread)
            self.assertTrue(page.thread.cancel.is_set())
            self.assertFalse(window.centralWidget().isEnabled())
            self.drain(page)
            self.assertFalse(window._has_running_threads())
            event = QCloseEvent()
            window.closeEvent(event)
            self.assertTrue(event.isAccepted())
            confirm.assert_called_once()

    def test_image_insertion_and_export_keep_relative_asset_portable(self):
        window = self.main_window()
        source = self.root / "source"
        path = source / "素材" / "开始.png"
        frame = pattern_frame()
        write_png(path, frame)
        window.current_file = source / "script.json"
        window._insert_visual_step({
            "type": "window_click_image", "image": str(path),
            "search_region": [10, 2, 24, 24], "pixel_similarity": 0.9,
        })
        self.assertFalse(Path(window.steps[-1]["image"]).is_absolute())
        destination = self.root / "export" / "script.json"
        with patch.object(app.QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            self.assertTrue(window._export_json())
        saved = json.loads(destination.read_text(encoding="utf-8"))
        step = saved["window_tasks"][0]["steps"][-1]
        copied = destination.parent / step["image"]
        self.assertTrue(copied.is_file())
        np.testing.assert_array_equal(app.ScriptWorker._read_color_image(copied)[1], frame)
        self.assertEqual(step["search_region"], [10, 2, 24, 24])
        self.assertEqual(step["pixel_similarity"], 0.9)

    def test_script_export_import_preserves_rules_and_inspector_edits(self):
        window = self.main_window()
        step = {
            "type": "window_click_color", "color_points": POINTS, "color_tolerance": 0,
            "require_unique": True, "search_region": [10, 2, 24, 24],
            "offset_x": 4, "offset_y": -2, "timeout": 3,
        }
        window._insert_visual_step(step)
        added = window.steps[-1]
        self.assertEqual(added["color_points"], POINTS)
        self.assertEqual(added["search_region"], [10, 2, 24, 24])
        self.assertEqual(app.validate_flow(window._active_task()["flow"]), [])
        window.color_tolerance_spin.setValue(6)
        self.assertEqual(added["color_tolerance"], 6)
        window.search_region_spins[0].setValue(11)
        self.assertEqual(added["search_region"], [11, 2, 24, 24])
        path = self.root / "script.json"
        with patch.object(app.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.assertTrue(window._export_json())
        saved = json.loads(path.read_text(encoding="utf-8"))
        normalized = window._normalize_window_task(saved["window_tasks"][0], 1)
        restored = next(item for item in normalized["steps"] if item["type"] == "window_click_color")
        self.assertEqual(restored["color_points"], POINTS)
        self.assertEqual(restored["search_region"], [11, 2, 24, 24])


if __name__ == "__main__":
    unittest.main()
