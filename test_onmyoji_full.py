# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

from datetime import datetime, timedelta
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np

from onmyoji_environment import worker_python
from onmyoji_full import (
    activated, build_configuration, dump_model, RuntimeDevice, RuntimeHalt, _apply_changes,
    run_full_queue,
)
from onmyoji_runtime import Cancelled, Snapshot
from onmyoji_schema import catalog, validate_full_options


class EnvironmentTests(unittest.TestCase):
    def test_bundled_worker_precedes_developer_environment_after_relocation(self):
        import onmyoji_environment
        with tempfile.TemporaryDirectory(prefix="VisionFlow portable ") as folder:
            root = Path(folder)
            bundled = root / "runtime" / "onmyoji" / "python.exe"
            developer = root / ".venv-onmyoji" / "Scripts" / "python.exe"
            for path in (bundled, developer):
                path.parent.mkdir(parents=True)
                path.touch()
            with patch.dict(os.environ, {"VISIONFLOW_ONMYOJI_PYTHON": ""}), \
                    patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(root / "VisionFlow.exe")):
                self.assertEqual(onmyoji_environment.worker_python(), bundled.resolve())

    def test_external_worker_sources_are_separate_from_host_binary_extensions(self):
        import onmyoji_environment
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sources = root / "onmyoji_worker_sources"
            sources.mkdir()
            with patch.object(onmyoji_environment, "resource_root", return_value=root), \
                    patch.object(onmyoji_environment, "worker_python", return_value=Path("python.exe")):
                command = onmyoji_environment.full_worker_command(Path("job"))
                self.assertEqual(command[1], str(sources / "onmyoji_worker.py"))


class FullSchemaTests(unittest.TestCase):
    def test_all_menu_tasks_and_default_options(self):
        self.assertEqual(len(catalog()["tasks"]), 52)
        for name in catalog()["tasks"]:
            with self.subTest(task=name):
                value = validate_full_options(name, {"config": {}})
                self.assertIsInstance(value["config"], dict)

    def test_dungeon_options_reject_unknown_fields_ranges_and_invalid_enums(self):
        for config in (
            {"orochi_config": {"layer": "not-a-floor"}},
            {"orochi_config": {"limit_count": True}},
            {"general_battle_config": {"preset_group": 9}},
            {"scheduler": {"success_interval": "tomorrow"}},
            {"typo": True},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                validate_full_options("Orochi", {"config": config})
        value = validate_full_options("Orochi", {"config": {
            "orochi_config": {"user_status": "alone", "limit_count": 3, "layer": "悲鸣"}}})
        self.assertEqual(value["config"]["orochi_config"]["limit_count"], 3)

    def test_runtime_history_survives_unchanged_user_options(self):
        prior = {"last_complete": "old", "enabled": False, "count": 10}
        state = {"last_complete": "new", "enabled": False, "count": 5}
        request = {"last_complete": "old", "enabled": True, "count": 10}
        self.assertEqual(_apply_changes(state, prior, request),
                         {"last_complete": "new", "enabled": True, "count": 5})


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        image = np.full((720, 1280, 3), [10, 20, 30], np.uint8)
        self.backend.capture.return_value = Snapshot(image, 7, (1280, 720), time.monotonic())
        self.device = RuntimeDevice(self.backend, lambda: None)

    def test_rgb_capture_and_fast_methods_share_bound_ipc(self):
        self.assertEqual(self.device.screenshot()[0, 0].tolist(), [30, 20, 10])
        self.device.click_minitouch(30, 40)
        self.device.click_window_message(50, 60, fast=True)
        self.device.swipe((20, 30), (50, 60), duration=.2)
        self.device.long_click(20, 30, duration=2)
        self.device.draw_adb([(30, 40), (60, 80)])
        self.assertEqual([call.args[1] for call in self.backend.runtime_action.call_args_list],
                         ["tap", "tap", "swipe", "hold", "draw"])
        self.assertEqual(self.backend.capture.call_count, 5)

    def test_cancel_and_action_limit_block_before_dispatch(self):
        self.device.screenshot()
        self.device.max_actions = 1
        self.device.click(1, 2)
        with self.assertRaises(RuntimeHalt):
            self.device.click(1, 2)
        self.assertEqual(self.backend.runtime_action.call_count, 1)
        self.device.guard = Mock(side_effect=RuntimeHalt(Cancelled("cancel")))
        with self.assertRaises(RuntimeHalt):
            self.device.click(1, 2)


class FullBoundaryTests(unittest.TestCase):
    def test_checkin_helper_uses_relocatable_interpreter_and_bound_serial(self):
        from types import SimpleNamespace
        from onmyoji_full import _adapt_checkin_processes
        device = SimpleNamespace(
            config=SimpleNamespace(script=SimpleNamespace(device=SimpleNamespace(serial="selected"))),
            guard=Mock(), sent=0, max_actions=10)
        backend, extension = Mock(), SimpleNamespace()
        with patch("subprocess.Popen") as launch:
            _adapt_checkin_processes(extension, device, backend)
            extension.subprocess.Popen(["frida", "-U", "-f", "offline-test"], stdout=-1)
        launch.assert_called_once_with(
            [sys.executable, "-m", "frida_tools.repl", "-D", "selected", "-f", "offline-test"],
            stdout=-1)
        backend.runtime_command.assert_called_once_with("external_process", program="frida")
        self.assertEqual(device.sent, 1)

    def backend(self):
        from types import SimpleNamespace
        from onmyoji_bridge import MuMuBackend
        worker = Mock()
        worker._run_cancellable_command.return_value = SimpleNamespace(
            returncode=0, stdout=b"", stderr=b"")
        worker._capture_emulator_frame.return_value = np.full((1080, 1920, 3), 23, np.uint8)
        backend = MuMuBackend.__new__(MuMuBackend)
        backend.worker, backend.guard, backend.window = worker, lambda: None, {}
        backend.binding = {"adb": "test-adb.exe"}
        backend.serial, backend.sent, backend.frame_id = "selected-device", 0, 0
        backend.last, backend.initial_geometry, backend.package = None, None, None
        backend.validate_window = Mock(return_value=(0, 0, 900, 540))
        return backend

    def test_consecutive_clicks_refresh_real_parent_observation(self):
        parent = self.backend()
        rpc = Mock()
        rpc.capture.side_effect = parent.capture
        def dispatch(shot, kind, **data):
            parent.runtime_action({"frame_id": shot.id, "geometry": shot.geometry,
                                   "kind": kind, **data})
        rpc.runtime_action.side_effect = dispatch
        device = RuntimeDevice(rpc, lambda: None, sleep=lambda _: None)
        device.screenshot()
        device.click(100, 200)
        device.click(200, 300)
        self.assertEqual(parent.sent, 2)
        commands = parent.worker._run_cancellable_command.call_args_list
        self.assertEqual(commands[0].args[0][-2:], ["150", "300"])
        self.assertEqual(commands[1].args[0][-2:], ["300", "450"])
        self.assertEqual(rpc.capture.call_count, 2)

    def test_changed_frame_prevents_runtime_action(self):
        from onmyoji_runtime import RecognitionError
        parent = self.backend()
        shot = parent.capture()
        parent.worker._capture_emulator_frame.return_value[:] = 200
        with self.assertRaises(RecognitionError):
            parent.runtime_action({"frame_id": shot.id, "geometry": shot.geometry,
                                   "kind": "tap", "points": [[100, 200]], "duration": .1})
        parent.worker._run_cancellable_command.assert_not_called()

    def test_missing_app_pid_is_false_and_window_is_checked(self):
        from types import SimpleNamespace
        parent = self.backend()
        parent.worker._run_cancellable_command.return_value = SimpleNamespace(
            returncode=1, stdout=b"", stderr=b"")
        self.assertFalse(parent.runtime_command({"kind": "app_running",
                                                "package": "com.netease.onmyoji"}))
        parent.validate_window.assert_called_once()
        self.assertEqual(parent.sent, 0)

    @unittest.skipUnless(sys.platform == "win32", "Windows job objects")
    def test_job_close_reaps_child_and_grandchild(self):
        import ctypes
        from ctypes import wintypes
        from onmyoji_process import OwnedProcessTree
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            code = (
                "import pathlib,subprocess,sys,time\n"
                "root=pathlib.Path(sys.argv[1])\n"
                "while not (root/'start').exists(): time.sleep(.01)\n"
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
                "(root/'pid').write_text(str(p.pid))\n"
                "p.wait()\n")
            process = subprocess.Popen([sys.executable, "-c", code, str(root)])
            tree = None
            handle = None
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            try:
                tree = OwnedProcessTree(process)
                (root / "start").touch()
                deadline = time.monotonic() + 5
                while not (root / "pid").is_file() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue((root / "pid").is_file())
                pid = int((root / "pid").read_text())
                handle = kernel.OpenProcess(0x100000, False, pid)
                self.assertTrue(handle)
                tree.close()
                process.wait(timeout=3)
                self.assertEqual(kernel.WaitForSingleObject(handle, 3000), 0)
            finally:
                if tree:
                    tree.close()
                if handle:
                    kernel.CloseHandle(handle)
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)


class ScheduleAndFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def test_every_task_form_preserves_defaults(self):
        from onmyoji_forms import FullTaskEditor
        from onmyoji_schema import task_rows
        for name, row in task_rows().items():
            with self.subTest(task=name):
                editor = FullTaskEditor(name, {"config": {}})
                result = validate_full_options(name, editor.value())
                self.assertEqual(result["config"], row["defaults"])
                editor.deleteLater()
                self.qt.processEvents()

    def test_schedule_uses_selected_serial_and_runtime_next_run(self):
        import copy
        from onmyoji_catalog import RunLedger
        from onmyoji_schedule import due_tasks
        now = datetime.now().astimezone()
        options = validate_full_options("Orochi", {"config": {"scheduler": {
            "enable": True, "next_run": (now - timedelta(days=1)).replace(tzinfo=None).isoformat()}}})
        history = {"tasks": {RunLedger.key("other", "account", "Orochi"): {
            "next_run": (now + timedelta(days=1)).isoformat()}}}
        self.assertEqual(due_tasks({"Orochi": options}, history, {}, "selected", "account")[0][2],
                         "Orochi")
        saved = copy.deepcopy(options["config"])
        saved["scheduler"]["next_run"] = (now + timedelta(hours=1)).replace(tzinfo=None).isoformat()
        profile = {"model": {"orochi": saved}, "options_by_task": {"Orochi": options}}
        self.assertEqual(due_tasks({"Orochi": options}, history, profile, "selected", "account"), [])

    def test_upstream_filter_fifo_and_priority_order(self):
        from onmyoji_schedule import due_tasks
        now = datetime.now().astimezone()
        def options(name, days, priority):
            return validate_full_options(name, {"config": {"scheduler": {
                "enable": True, "priority": priority,
                "next_run": (now - timedelta(days=days)).replace(tzinfo=None).isoformat()}}})
        tasks = {"Orochi": options("Orochi", 2, 5), "EvoZone": options("EvoZone", 1, 1)}
        for rule, expected in (("Filter", "Orochi"), ("FIFO", "Orochi"), ("Priority", "EvoZone")):
            self.assertEqual(due_tasks(tasks, {}, {}, "selected", "account", rule=rule)[0][2],
                             expected)

class QueueTests(unittest.TestCase):
    def test_followup_uses_shared_budget_and_persisted_configuration(self):
        from onmyoji_worker import write_json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            calls = []
            def run(backend, task, options, directory, **kwargs):
                calls.append((task, kwargs["max_actions"]))
                write_json(root / "configuration.json", {
                    "true_orochi": catalog()["tasks"]["TrueOrochi"]["defaults"]})
                return {"status": "completed", "clicks": 3,
                        "task_calls": [{"task": "TrueOrochi"}] if task == "Orochi" else [],
                        "schedules": []}
            result = run_full_queue(Mock(), "Orochi", {"config": {}}, root,
                                    max_actions=10, runner=run)
            self.assertEqual(calls, [("Orochi", 10), ("TrueOrochi", 7)])
            self.assertEqual(result["clicks"], 6)
            self.assertEqual(result["status"], "completed")

    def test_followups_can_be_disabled_and_failure_is_not_completed(self):
        from onmyoji_worker import write_json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_json(root / "configuration.json", {})
            run = Mock(return_value={"status": "failed", "message": "no reward", "clicks": 1})
            result = run_full_queue(Mock(), "Orochi", {"config": {}}, root, runner=run)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(run.call_count, 1)

    def test_disabled_followups_and_task_cycles(self):
        from onmyoji_worker import write_json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_json(root / "configuration.json", {})
            run = Mock(return_value={"status": "completed", "clicks": 1,
                                     "task_calls": [{"task": "Orochi"}]})
            result = run_full_queue(Mock(), "Orochi", {"config": {}, "follow_task_calls": False},
                                    root, runner=run)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(run.call_count, 1)
            run.reset_mock()
            result = run_full_queue(Mock(), "Orochi", {"config": {}}, root, runner=run)
            self.assertEqual(result["status"], "needs_attention")
            self.assertEqual(run.call_count, 2)

class WorkerTests(unittest.TestCase):
    def test_full_worker_readonly_ipc_uses_original_recognizer(self):
        from onmyoji_bridge import worker_command
        from onmyoji_full import runtime_manifest
        from onmyoji_runtime import RuleBook
        from onmyoji_worker import read_json, write_json
        rules = RuleBook()
        frame = np.full((720, 1280, 3), 23, np.uint8)
        template = rules.templates["I_CHECK_MAIN"]
        x, y, _, _ = rules.rules["I_CHECK_MAIN"]["roi_front"]
        h, w = template.shape[:2]
        frame[y:y+h, x:x+w] = template
        with tempfile.TemporaryDirectory(prefix="VisionFlow ") as folder:
            directory = Path(folder)
            write_json(directory / "job.json", {
                "task": "Orochi", "options": {"config": {}}, "serial": "mock",
                "mode": "preview", "max_seconds": 30, "max_clicks": 10,
                "fingerprint": rules.fingerprint,
                "runtime_fingerprint": runtime_manifest()[1]})
            process = subprocess.Popen(worker_command(directory, full=True),
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            count, captures = 0, 0
            deadline = time.monotonic() + 40
            try:
                while not (directory / "result.json").is_file():
                    if time.monotonic() >= deadline:
                        self.fail("Full worker IPC timed out")
                    request_path = directory / f"request-{count + 1:06d}.json"
                    if request_path.is_file():
                        request = read_json(request_path)
                        count += 1
                        if request["operation"] == "capture":
                            captures += 1
                            cv2.imencode(".png", frame)[1].tofile(str(directory / "current.png"))
                            data = {"frame_id": captures, "geometry": [1280, 720],
                                    "captured": time.monotonic()}
                        else:
                            self.assertEqual(request["operation"], "event")
                            data = {}
                        write_json(directory / f"response-{count:06d}.json",
                                   {"id": count, "data": data})
                    if process.poll() is not None:
                        break
                    time.sleep(.01)
                stdout, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, stderr.decode(errors="replace"))
                result = read_json(directory / "result.json")
                self.assertEqual(result["status"], "preview", result)
                self.assertTrue(result["can_execute"])
                self.assertGreaterEqual(captures, 2)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()


class DungeonWorkflowTests(unittest.TestCase):
    def test_original_dungeon_navigation_preparation_two_rewards_and_return(self):
        from onmyoji_full import BoxedResult, run_full_task
        for name, config_field, fire, unlocked, layer in (
            ("Orochi", "orochi_config", "I_OROCHI_FIRE", "I_OROCHI_UNLOCK", "悲鸣"),
            ("EvoZone", "evo_zone_config", "I_EVOZONE_FIRE", "I_EVOZONE_UNLOCK", "拾层"),
        ):
            with self.subTest(task=name), tempfile.TemporaryDirectory() as folder:
                with activated(Path(folder), materialize=False):
                    module = importlib.import_module(f"tasks.{name}.script_task")
                    config = build_configuration(name, validate_full_options(name, {"config": {}}),
                                                 folder, lambda *_: None, "mock")
                    owner = module.ScriptTask(config, RuntimeDevice(Mock(), lambda: None))
                    def page(*keys):
                        frame = np.full((720, 1280, 3), 23, np.uint8)
                        for key in keys:
                            rule = getattr(owner, key)
                            rule.load_image()
                            image = cv2.cvtColor(rule.image, cv2.COLOR_RGB2BGR)
                            x, y, _, _ = rule.roi_front
                            h, w = image.shape[:2]
                            frame[y:y+h, x:x+w] = image
                        return frame
                    entry = ("I_EXPLORATION_GOTO_SOUL_ZONE" if name == "Orochi"
                             else "I_EXPLORATION_GOTO_AWAKE_ZONE")
                    frames = {
                        "main": page("I_CHECK_MAIN", "I_MAIN_GOTO_EXPLORATION"),
                        "explore": page("I_CHECK_EXPLORATION", entry, "I_UI_BACK_YELLOW"),
                        "zone": page("I_CHECK_SOUL_ZONES", "I_OROCHI", "I_UI_BACK_YELLOW")
                        if name == "Orochi" else page(
                            "I_CHECK_AWAKE", "I_LIGHTNING_KIRIN", "I_UI_BACK_YELLOW"),
                        "dungeon": page(
                            "I_OROCHI_CHECK_11" if name == "Orochi" else "I_CHECK_AWAKE",
                            fire, unlocked, "I_FORM_TEAM",
                            "I_UI_BACK_YELLOW" if name == "Orochi" else "I_BACK_Y"),
                        "prepare": page("I_PREPARE_HIGHLIGHT"),
                        "battle": page("I_BATTLE_INFO"),
                        "reward": page("I_REWARD"),
                    }
                    transitions = {
                        ("main", owner.I_MAIN_GOTO_EXPLORATION.name): "explore",
                        ("explore", getattr(owner, entry).name): "zone",
                        ("zone", owner.I_OROCHI.name if name == "Orochi"
                         else owner.I_LIGHTNING_KIRIN.name): "dungeon",
                        ("dungeon", getattr(owner, fire).name): "prepare",
                        ("prepare", owner.I_PREPARE_HIGHLIGHT.name): "battle",
                        ("dungeon", owner.I_UI_BACK_YELLOW.name): "explore",
                        ("explore", owner.I_UI_BACK_YELLOW.name): "main",
                    }
                    if name == "EvoZone":
                        transitions[("dungeon", owner.I_BACK_Y.name)] = "zone"
                        transitions[("zone", owner.I_UI_BACK_YELLOW.name)] = "explore"
                state = {"page": "main", "captures": 0, "battle_reads": 0, "rewards": 0}
                backend = Mock()
                actions, events = [], []
                def capture():
                    state["captures"] += 1
                    if state["captures"] > 200:
                        raise AssertionError(f"Unfinished dungeon replay: {state}, {actions}")
                    if state["page"] == "battle":
                        state["battle_reads"] += 1
                        if state["battle_reads"] > 1:
                            state["page"] = "reward"
                    return Snapshot(frames[state["page"]], state["captures"], (1280, 720),
                                    time.monotonic())
                def action(shot, kind, **data):
                    key = data.get("name", "")
                    actions.append((state["page"], key))
                    if state["page"] == "reward":
                        state["rewards"] += 1
                        state["page"] = "dungeon"
                    elif state["page"] == "dungeon" and not key:
                        return  # The layer list uses the isolated OCR response below.
                    else:
                        target = transitions.get((state["page"], key))
                        if target is None:
                            raise AssertionError(f"Unexpected action: {state['page']}, {key}")
                        state["page"] = target
                        if target == "battle":
                            state["battle_reads"] = 0
                backend.capture.side_effect = capture
                backend.runtime_action.side_effect = action
                backend.notify.side_effect = lambda kind, data: events.append((kind, data))
                backend.check.return_value = None
                options = {"config": {
                    config_field: {"user_status": "alone", "layer": layer, "limit_count": 2},
                    "general_battle_config": {"lock_team_enable": False, "preset_enable": False,
                                             "green_enable": False,
                                             "random_click_swipt_enable": False}},
                    "follow_task_calls": False,
                    "shared": {"script": {"optimization": {
                        "screenshot_interval": .05, "combat_screenshot_interval": .05}}}}
                box = BoxedResult(np.array([[10, 10], [60, 10], [60, 40], [10, 40]]), layer, .99)
                with patch("onmyoji_full.OCRModel.detect_and_ocr", return_value=[box]):
                    result = run_full_task(backend, name, options, folder,
                                           max_seconds=45, max_actions=40)
                self.assertEqual(result["status"], "completed", (result, state, actions, events[-6:]))
                self.assertEqual(result["battles"], {"attempted": 2, "won": 2, "lost": 0})
                self.assertEqual(state["rewards"], 2)
                self.assertEqual(state["page"], "main")
                self.assertIn(("prepare", "GB_PREPARE_HIGHLIGHT"), actions)


class OriginalRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.scope = activated(Path(cls.folder.name))
        cls.scope.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.scope.__exit__(None, None, None)
        cls.folder.cleanup()

    def configuration(self, name, options=None):
        options = validate_full_options(name, {"config": options or {}})
        return build_configuration(name, options, Path(self.folder.name), lambda *_: None, "mock")

    def test_all_regular_entries_construct_without_device_input(self):
        for name in catalog()["tasks"]:
            if name == "Hyakkiyakou" and sys.version_info[:2] != (3, 10):
                continue
            with self.subTest(task=name):
                config = self.configuration(name)
                backend = Mock()
                device = RuntimeDevice(backend, lambda: None)
                device.config = config
                module = importlib.import_module(f"tasks.{name}.script_task")
                instance = module.ScriptTask(config, device)
                self.assertTrue(callable(instance.run))
                backend.runtime_action.assert_not_called()

    def test_scheduler_preserves_interval_and_cross_task_requests(self):
        config = self.configuration("Orochi")
        start = datetime(2026, 11, 14, 8)
        config.model.orochi.scheduler.success_interval = timedelta(hours=2)
        config.task_delay("Orochi", start_time=start, success=True)
        self.assertEqual(config.model.orochi.scheduler.next_run, start + timedelta(hours=2))
        self.assertTrue(config.task_call("TrueOrochi"))
        self.assertEqual(config.calls[-1]["task"], "TrueOrochi")

    def test_original_soul_and_awakening_solo_count_loop(self):
        """Real dungeon run_alone loops call real prepare/battle/reward methods."""
        from module.atom.image import RuleImage
        from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
        for name, fire_name, enter_name in (
            ("Orochi", "I_OROCHI_FIRE", None),
            ("EvoZone", "I_EVOZONE_FIRE", "evozone_enter"),
        ):
            with self.subTest(task=name):
                module = importlib.import_module(f"tasks.{name}.script_task")
                config = self.configuration(name)
                backend = Mock()
                device = RuntimeDevice(backend, lambda: None)
                device.config = config
                task = module.ScriptTask(config, device)
                task.goto_page = Mock()
                task.check_layer = Mock()
                task.check_lock = Mock()
                if enter_name:
                    setattr(task, enter_name, Mock())
                task.limit_count = 2
                task.limit_time = timedelta(minutes=10)
                task.current_count = 0
                # ScriptTask's control flow is exercised; battle's own exact
                # image replay is tested separately below.
                state = {"page": "dungeon", "reads": 0}
                def capture():
                    state["reads"] += 1
                    if state["reads"] > 30:
                        raise AssertionError("Dungeon failed to stop at count limit")
                task.screenshot = capture
                task.appear = lambda rule, **kw: (
                    rule is getattr(task, fire_name) and state["page"] == "dungeon")
                def click(rule, **kw):
                    if rule is getattr(task, fire_name):
                        state["page"] = "battle"
                        return True
                    return False
                task.appear_then_click = click
                def battle(**kw):
                    task.current_count += 1
                    state["page"] = "dungeon"
                    return True
                task.run_general_battle = Mock(side_effect=battle)
                task.run_alone()
                self.assertEqual(task.run_general_battle.call_count, 2)
                self.assertEqual(task.current_count, 2)
                self.assertEqual(task.goto_page.call_count, 2)

    def test_real_battle_image_matching_reward_and_loss(self):
        from tasks.Component.GeneralBattle.general_battle import GeneralBattle
        from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
        config = self.configuration("Orochi")
        for outcome in ("I_REWARD", "I_FALSE"):
            with self.subTest(outcome=outcome):
                backend = Mock()
                device = RuntimeDevice(backend, lambda: None, sleep=lambda _: None)
                device.screenshot_interval = 0
                device.config = config
                task = GeneralBattle(config, device)
                rule = getattr(task, outcome)
                image = np.full((720, 1280, 3), 23, np.uint8)
                rule.load_image()
                x, y, _, _ = rule.roi_front
                h, w = rule.image.shape[:2]
                image[y:y+h, x:x+w] = cv2.cvtColor(rule.image, cv2.COLOR_RGB2BGR)
                state = {"reward": True, "captures": 0}
                def capture():
                    state["captures"] += 1
                    if state["captures"] > 30:
                        raise AssertionError("Battle loop did not terminate")
                    frame = image if state["reward"] else np.full_like(image, 23)
                    return Snapshot(frame, state["captures"], (1280, 720), time.monotonic())
                backend.capture.side_effect = capture
                backend.runtime_action.side_effect = lambda *a, **k: state.update(reward=False)
                self.assertEqual(task.battle_wait(False), outcome == "I_REWARD")
                self.assertEqual(device.sent, 1)

    def test_vertical_ocr_and_positional_threshold_use_rapidocr_compatibility(self):
        from types import SimpleNamespace
        from onmyoji_full import OCRModel
        from tasks.SixRealms.oas_ocr import VerticalText
        recognizer = Mock(return_value=([("月之海", .8)], .01))
        class Engine:
            text_rec = recognizer
            text_score = .5
            text_det = SimpleNamespace(postprocess_op=SimpleNamespace(
                box_thresh=.5, unclip_ratio=1.6))
            def __call__(self, image, **kwargs):
                self.kwargs = kwargs
                self.text_rec([np.zeros((60, 20, 3), np.uint8)], False)
                return [[[[0, 0], [20, 0], [20, 60], [0, 60]], "月之海", .8]], [.01]
        model = OCRModel()
        model.engine = Engine()
        ocr = VerticalText(name="vertical", mode="Full", method="Default",
                           roi=(0, 0, 80, 100), area=(0, 0, 80, 100), keyword="")
        ocr.__dict__["model"] = model
        result = ocr.detect_and_ocr(np.zeros((120, 100, 3), np.uint8))
        self.assertEqual(result[0].ocr_text, "月之海")
        self.assertEqual(recognizer.call_args.args[0][0].shape, (20, 60, 3))
        self.assertEqual(model.engine.kwargs["box_thresh"], .2)
        self.assertEqual(model.engine.kwargs["text_score"], .1)
        self.assertIs(model.engine.text_rec, recognizer)
        self.assertEqual(model.text_detector.box_thresh, .6)
        result = model.detect_and_ocr(np.zeros((100, 80, 3), np.uint8), .7)
        self.assertEqual(len(result), 1)
        self.assertEqual(model.engine.kwargs["text_score"], .7)
        self.assertEqual(model.engine.text_score, .5)


if __name__ == "__main__":
    unittest.main()
