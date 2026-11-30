from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QSettings, QThread, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog

import app
from onmyoji_catalog import TASKS
from onmyoji_node_ui import OnmyojiNodeEditor, TaskOptionsDialog
from onmyoji_nodes import full_node_options, normalize_task_node, run_task_node, task_node


class NodeDataTests(unittest.TestCase):
    def test_all_54_tasks_round_trip_and_validate_as_flow_nodes(self):
        self.assertEqual(len(TASKS), 54)
        for task in TASKS:
            with self.subTest(task=task):
                step = task_node(task)
                loaded = normalize_task_node(json.loads(json.dumps(step)))
                self.assertEqual(loaded, step)
                self.assertEqual(app.validate_flow(app.flow_from_steps([loaded])), [])

    def test_options_are_independent_between_copies_and_defaults(self):
        original = task_node()
        first = normalize_task_node(original)
        second = normalize_task_node(original)
        first["options"]["config"]["orochi_config"]["limit_count"] = 7
        self.assertEqual(second["options"]["config"]["orochi_config"]["limit_count"], 30)
        self.assertEqual(original["options"]["config"]["orochi_config"]["limit_count"], 30)
        self.assertEqual(task_node()["options"]["config"]["orochi_config"]["limit_count"], 30)

    def test_simple_page_options_convert_without_changing_meaning(self):
        self.assertFalse(full_node_options("Pets", {"pets_feast": False})["config"]["pets_config"]["pets_feast"])
        options = full_node_options("DailyTrifles", {"friend_love": True})
        self.assertTrue(options["config"]["trifles_config"]["friend_love"])
        for level, expected in (("ONE", "蛇皮/青吉鬼"), ("TWO", "金币/勾玉"), ("THREE", "体力/樱饼")):
            options = full_node_options("TalismanPass", {"level_reward": level, "harvest_soul": True})
            self.assertEqual(options["config"]["talisman"], {"level_reward": expected, "harvest_soul": True})

    def test_invalid_task_options_and_limits_are_rejected(self):
        for change in (
            {"task": "missing"}, {"task": []}, {"options": []}, {"options": {"config": {"typo": 1}}},
            {"account": ""}, {"account": 7}, {"mode": "bad"}, {"force": "false"},
            {"max_clicks": True}, {"max_seconds": float("nan")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_task_node({**task_node(), **change})
        errors = app.validate_flow(app.flow_from_steps([{**task_node(), "account": ""}]))
        self.assertTrue(any("账号" in error for error in errors))


class NodeUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        with patch.object(app, "QSettings", return_value=self.settings):
            self.window = app.MainWindow()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window._autosave_timer.stop)
        self.addCleanup(self.window._close_timer.stop)
        self.window.task_list.setCurrentRow(0)
        self.window._bind_task_steps(0)

    def insert(self, step):
        self.window._insert_onmyoji_step(step)
        index = len(self.window.steps) - 1
        self.window.step_list.setCurrentRow(index)
        return index

    def test_inspector_edits_only_selected_node_and_node_switch_reloads_values(self):
        first = self.insert(task_node("Orochi"))
        editor = self.window.onmyoji_node_editor
        editor.seconds_spin.setValue(7200)
        editor.account_edit.setText("测试账号")
        editor.force_check.setChecked(True)
        second = self.insert(task_node("EvoZone"))
        editor.clicks_spin.setValue(777)
        self.assertEqual(self.window.steps[first]["max_seconds"], 7200)
        self.assertEqual(self.window.steps[second]["max_seconds"], 3600)
        self.assertEqual(self.window.steps[second]["max_clicks"], 777)
        self.window.step_list.setCurrentRow(first)
        self.assertEqual(editor.account_edit.text(), "测试账号")
        self.assertTrue(editor.force_check.isChecked())
        self.assertEqual(editor.task_box.currentData(), "Orochi")
        self.assertEqual(self.window.steps[second]["task"], "EvoZone")

    def test_step_type_switch_creates_a_configurable_task_node(self):
        self.window.step_list.setCurrentRow(0)
        self.window.type_box.setCurrentIndex(self.window.type_box.findData("onmyoji_task"))
        self.assertEqual(self.window.steps[0]["task"], "Orochi")
        editor = self.window.onmyoji_node_editor
        editor.task_box.setCurrentIndex(editor.task_box.findData("EvoZone"))
        self.assertEqual(self.window.steps[0]["task"], "EvoZone")
        self.assertIn("evo_zone_config", self.window.steps[0]["options"]["config"])
        self.window.type_box.setCurrentIndex(self.window.type_box.findData("wait"))
        self.assertNotIn("options", self.window.steps[0])

    def test_dialog_cancel_does_not_mutate_node_and_save_validates(self):
        step = task_node()
        original = copy.deepcopy(step)
        dialog = TaskOptionsDialog("Orochi", step["options"])
        self.addCleanup(dialog.deleteLater)
        count = dict(dialog.editor.editors["config"].fields)[("orochi_config", "limit_count")]
        count.setValue(12)
        dialog.reject()
        self.assertEqual(step, original)
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.options["config"]["orochi_config"]["limit_count"], 12)
        self.assertEqual(step, original)
        evo = TaskOptionsDialog("EvoZone", task_node("EvoZone")["options"])
        self.addCleanup(evo.deleteLater)
        status = dict(evo.editor.editors["config"].fields)[("evo_zone_config", "user_status")]
        status.setCurrentIndex(status.findData("wild"))
        evo.accept()
        self.assertNotEqual(evo.result(), QDialog.Accepted)
        self.assertIn("空实现", evo.error_label.text())

    def test_editor_applies_only_accepted_dialog_options(self):
        editor = OnmyojiNodeEditor()
        self.addCleanup(editor.deleteLater)
        original = editor.value()
        def accept_dialog(dialog):
            options = copy.deepcopy(dialog.options)
            options["config"]["orochi_config"]["limit_count"] = 9
            dialog.options = options
            return QDialog.Accepted
        with patch.object(TaskOptionsDialog, "exec", accept_dialog):
            editor._edit_details()
        self.assertEqual(editor.value()["options"]["config"]["orochi_config"]["limit_count"], 9)
        self.assertEqual(original["options"]["config"]["orochi_config"]["limit_count"], 30)
        saved = editor.value()
        with patch.object(TaskOptionsDialog, "exec", return_value=QDialog.Rejected):
            editor._edit_details()
        self.assertEqual(editor.value(), saved)

    def test_current_standalone_configuration_can_be_inserted(self):
        page = self.window.onmyoji_page
        page.option_widgets["pets_feast"].setChecked(False)
        page.account_edit.setText("账号二")
        page.add_step_button.click()
        step = self.window.steps[-1]
        self.assertEqual(step["task"], "Pets")
        self.assertEqual(step["account"], "账号二")
        self.assertFalse(step["options"]["config"]["pets_config"]["pets_feast"])
        self.assertIs(self.window.main_tabs.currentWidget(), self.window.editor_page)

    def test_export_reopen_and_autosave_keep_all_nested_properties(self):
        options = task_node()["options"]
        options["config"]["orochi_config"]["limit_count"] = 23
        options["task_configs"] = {"EvoZone": task_node("EvoZone")["options"]["config"]}
        from onmyoji_schema import catalog
        options["shared"] = {"global_game": copy.deepcopy(catalog()["shared"]["global_game"]["defaults"])}
        expected = task_node(options=options, account="独立账号", force=True)
        self.insert(expected)
        self.window._write_autosave()
        with patch.object(app, "QSettings", return_value=self.settings):
            restored = app.MainWindow()
        self.addCleanup(restored.deleteLater)
        self.addCleanup(restored._autosave_timer.stop)
        self.addCleanup(restored._close_timer.stop)
        self.assertEqual(restored.steps[-1], expected)
        target = self.root / "nodes.json"
        with patch.object(app.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.assertTrue(self.window._export_json())
        with patch.object(app.QFileDialog, "getOpenFileName", return_value=(str(target), "")):
            self.window._open_script()
        self.assertEqual(self.window.steps[-1], expected)
        nodes = self.window.window_tasks[0]["flow"]["nodes"]
        self.assertEqual(next(node["step"] for node in nodes if node.get("step", {}).get("type") == "onmyoji_task"), expected)


class StubRunner(QObject):
    notice = Signal(str)
    result = Signal(object)

    def __init__(self, worker_type, window, task, options, mode, root, **kwargs):
        super().__init__()
        self.mode, self.kwargs, self.worker_type = mode, kwargs, worker_type
        self.cancel = threading.Event()


class NodeRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.worker = app.ScriptWorker([], Path.cwd())
        self.worker.last_window = {"hwnd": 123}
        self.calls = []
        self.logs = []
        self.worker.log.connect(self.logs.append, Qt.DirectConnection)

    def runner(self, responses, cancel_phase=None):
        outer = self
        class Runner(StubRunner):
            def run(self):
                outer.calls.append(self)
                self.notice.emit(self.mode)
                if self.mode == cancel_phase:
                    self.cancel.set()
                self.result.emit(copy.deepcopy(responses[self.mode]))
        return Runner

    def run_node(self, responses, *, mode="execute", cancel_phase=None):
        return run_task_node(self.worker, task_node(mode=mode),
                             runner_type=self.runner(responses, cancel_phase), root=Path.cwd())

    @staticmethod
    def results(**preview):
        return {"preview": {"status": "preview", "can_execute": True, "token": {"serial": "fake"}, **preview},
                "execute": {"status": "completed", "message": "done"}}

    def test_each_node_gets_fresh_preview_token_and_separate_device_worker(self):
        for serial in ("a", "b"):
            self.run_node(self.results(token={"serial": serial}))
        self.assertEqual([item.mode for item in self.calls], ["preview", "execute"] * 2)
        self.assertEqual(self.calls[1].kwargs["expected"], {"serial": "a"})
        self.assertEqual(self.calls[3].kwargs["expected"], {"serial": "b"})
        self.assertIs(self.calls[0].worker_type, app.ScriptWorker)
        self.assertTrue(all(item.kwargs["fixed_options"] for item in self.calls))
        self.assertTrue(all(item.cancel is self.worker.stop_event for item in self.calls))
        self.assertEqual(self.logs.count("execute"), 2)

    def test_preview_mode_never_executes(self):
        self.run_node(self.results(), mode="preview")
        self.assertEqual([item.mode for item in self.calls], ["preview"])

    def test_failed_or_unrecognised_preview_never_executes(self):
        for change in ({"status": "failed"}, {"can_execute": False}, {"token": {}}, {"status": "cancelled"}):
            self.calls.clear()
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                self.run_node(self.results(**change))
            self.assertEqual([item.mode for item in self.calls], ["preview"])

    def test_cancellation_between_phases_prevents_execution(self):
        with self.assertRaises(app.AutomationError):
            self.run_node(self.results(), cancel_phase="preview")
        self.assertEqual([item.mode for item in self.calls], ["preview"])

    def test_failure_and_cancellation_never_run_following_flow_node(self):
        for status in ("failed", "timeout", "needs_attention", "cancelled"):
            worker = app.ScriptWorker([], Path.cwd(), flow=app.flow_from_steps([task_node(), {"type": "press", "key": "ENTER"}]))
            worker.last_window = {"hwnd": 123}
            worker._press_key = Mock()
            results = self.results()
            results["execute"] = {"status": status, "message": "stop here"}
            def execute_node(current, step):
                return run_task_node(current, step, runner_type=self.runner(results), root=Path.cwd())
            with patch.object(app, "run_task_node", side_effect=execute_node), self.assertRaises(app.AutomationError):
                worker._run_flow(worker.flow)
            worker._press_key.assert_not_called()

    def test_missing_window_fails_before_starting_bridge(self):
        self.worker.last_window = None
        with self.assertRaisesRegex(RuntimeError, "MuMu"):
            self.run_node(self.results())
        self.assertEqual(self.calls, [])

    def test_real_full_runtime_runs_as_node_on_qthread_without_gui_event_loop(self):
        from onmyoji_bridge import MuMuBackend, OnmyojiThread
        from test_onmyoji import BridgeTests
        fixture = BridgeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        device = fixture.worker()
        captured = []
        logs = []
        options = {"config": {}, "task_configs": {"Orochi": task_node()["options"]["config"]}}
        step = task_node("GotoMain", options, max_seconds=25)
        from onmyoji_catalog import RunLedger
        from onmyoji_worker import read_json, write_json
        stored = copy.deepcopy(step["options"]["task_configs"]["Orochi"])
        stored["orochi_config"]["limit_count"] = 7
        stored_evo = copy.deepcopy(task_node("EvoZone")["options"]["config"])
        stored_evo["evo_zone_config"]["limit_count"] = 19
        profile = fixture.root / "profiles" / (
            RunLedger.key("127.0.0.1:5555", "默认", "shared") + ".json")
        profile.parent.mkdir()
        write_json(profile, {"model": {"orochi": stored, "evo_zone": stored_evo},
                             "options_by_task": {"GotoMain": step["options"]}})
        outer = app.ScriptWorker([step], fixture.root)
        outer.last_window = dict(fixture.window)
        outer.log.connect(logs.append, Qt.DirectConnection)
        completed = []
        outer.completed.connect(lambda *value: completed.append(value), Qt.DirectConnection)

        def runner(worker_type, *args, **kwargs):
            result = OnmyojiThread(lambda *_: device, *args, **kwargs)
            result.result.connect(captured.append, Qt.DirectConnection)
            return result

        def execute_node(worker, step):
            return run_task_node(worker, step, runner_type=runner, root=fixture.root)

        thread = QThread()
        outer.moveToThread(thread)
        thread.started.connect(outer.run)
        outer.completed.connect(thread.quit, Qt.DirectConnection)
        with patch.object(MuMuBackend, "_window_pid", return_value=444), patch.object(
            app, "run_task_node", side_effect=execute_node
        ):
            thread.start()
            try:
                self.assertTrue(thread.wait(60000), "offline node timed out")
            finally:
                if thread.isRunning():
                    outer.stop()
                    thread.quit()
                    thread.wait(10000)
        self.assertEqual([row["status"] for row in captured], ["preview", "completed"], captured)
        self.assertTrue(completed[0][0], completed)
        self.assertTrue(any("任务记录" in line for line in logs))
        configuration = read_json(Path(captured[-1]["directory"]) / "configuration.json")
        self.assertEqual(configuration["orochi"]["orochi_config"]["limit_count"], 30)
        self.assertEqual(configuration["evo_zone"]["evo_zone_config"]["limit_count"], 19)
        device._run_cancellable_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
