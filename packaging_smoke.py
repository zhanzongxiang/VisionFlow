"""Exercise frozen visual tools, image/color matching and OCR without showing UI."""

import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import Mock, patch

if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--visionflow-onmyoji-worker":
    from onmyoji_worker import run_job
    raise SystemExit(run_job(sys.argv[2]))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def check_full_package(record, frame, rules):
    """Check the shipped interpreter and original worker without a game device."""
    from onmyoji_environment import full_worker_command, resource_root, worker_python, worker_source_root
    from onmyoji_full import runtime_manifest
    from onmyoji_worker import read_json, write_json
    import cv2

    interpreter = worker_python()
    require(interpreter.is_relative_to(Path(sys.executable).parent / "runtime"),
            "Frozen application must use its bundled worker interpreter")
    environment = {**os.environ, "VISIONFLOW_RESOURCE_ROOT": str(resource_root()),
                   "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONIOENCODING": "utf-8"}
    for key in ("PYTHONHOME", "PYTHONPATH"):
        environment.pop(key, None)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryDirectory(prefix="VisionFlow package ") as folder:
        directory = Path(folder)
        result = subprocess.run(
            [str(interpreter), "-s", "-c",
             "import json,sys; print(json.dumps([list(sys.version_info[:2]),sys.base_prefix]))"],
            capture_output=True, text=True, encoding="utf-8", env=environment, cwd=directory,
            timeout=20, check=True, creationflags=flags)
        version, prefix = json.loads(result.stdout)
        require(version == [3, 10] and Path(prefix).resolve() == interpreter.parent,
                "Bundled Python depends on another installation")
        helper = subprocess.run(
            [str(interpreter), "-s", "-m", "frida_tools.repl", "--help"],
            capture_output=True, env=environment, cwd=directory, timeout=20, creationflags=flags)
        require(helper.returncode == 0, "Bundled helper CLI could not start:\n" +
                helper.stderr.decode("utf-8", errors="replace"))
        record("Bundled helper CLI starts without a device: OK")
        audit = directory / "runtime-check.json"
        audited = subprocess.run(
            [str(interpreter), str(worker_source_root() / "tools/check_onmyoji_runtime.py"),
             "--output", str(audit)], env=environment, cwd=directory, capture_output=True,
            timeout=60, creationflags=flags)
        require(audited.returncode == 0, "Bundled task audit failed:\n" +
                audited.stdout.decode("utf-8", errors="replace") +
                audited.stderr.decode("utf-8", errors="replace"))
        audit_result = read_json(audit)
        entries = {**audit_result["tasks"], **audit_result["utilities"]}
        require(len(entries) == 54 and all(row["construction"] for row in entries.values()),
                "Bundled worker failed the 54-entry read-only audit")
        record("Bundled portable CPython 3.10 and 54 original task entries: OK")

        write_json(directory / "job.json", {
            "task": "Orochi", "options": {"config": {}}, "serial": "package-check",
            "mode": "preview", "max_seconds": 40, "max_clicks": 10,
            "fingerprint": rules.fingerprint, "runtime_fingerprint": runtime_manifest()[1]})
        process = subprocess.Popen(full_worker_command(directory), cwd=directory, env=environment,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=flags)
        sequence, captures = 0, 0
        deadline = time.monotonic() + 50
        try:
            while not (directory / "result.json").is_file():
                require(time.monotonic() < deadline, "Bundled worker IPC timed out")
                request_path = directory / f"request-{sequence + 1:06d}.json"
                if request_path.is_file():
                    request = read_json(request_path)
                    sequence += 1
                    if request["operation"] == "capture":
                        captures += 1
                        (directory / "current.png").write_bytes(cv2.imencode(".png", frame)[1].tobytes())
                        data = {"frame_id": captures, "geometry": [1280, 720],
                                "captured": time.monotonic()}
                    else:
                        require(request["operation"] == "event",
                                "Read-only packaged worker attempted a device operation")
                        data = {}
                    write_json(directory / f"response-{sequence:06d}.json",
                               {"id": sequence, "data": data})
                if process.poll() is not None:
                    break
                time.sleep(.01)
            _, errors = process.communicate(timeout=5)
            require(process.returncode == 0, errors.decode("utf-8", errors="replace"))
            result = read_json(directory / "result.json")
            require(result["status"] == "preview" and result["can_execute"] and captures >= 2,
                    "Bundled worker could not recognize the synthetic courtyard")
            record("Bundled worker IPC and original courtyard recognition: OK")
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)


def main(report_path=None) -> int:
    report = Path(report_path) if report_path else (
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd() / "packaging-smoke.log")
    def record(message: str) -> None:
        with report.open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
            stream.flush()

    report.write_text("", encoding="utf-8")
    try:
        record("Importing OpenCV and NumPy")
        import cv2
        import numpy as np
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        import app
        from capture_collection import CaptureSession
        from game_entry import EntryMatcher, EntryRunner, load_entry_profile
        from onmyoji_runtime import RuleBook, Snapshot
        from visual_rules import ResolutionMapping, find_color_pattern
        from yolo_runtime import YoloDetector

        record(f"VisionFlow {app.APP_VERSION}")
        require(callable(YoloDetector), "YOLO adapter import failed")
        record(f"OpenCV {cv2.__version__}, NumPy {np.__version__}: OK")
        oas_rules = RuleBook()
        oas_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        main_rule = oas_rules.rules["I_CHECK_MAIN"]
        main_template = oas_rules.templates["I_CHECK_MAIN"]
        mx, my = main_rule["roi_front"][:2]
        mh, mw = main_template.shape[:2]
        oas_frame[my:my + mh, mx:mx + mw] = main_template
        require(
            "庭院" in oas_rules.observe(Snapshot(oas_frame, 1, (1280, 720), 0)),
            "OAS task-pack template recognition failed",
        )
        record("OAS task-pack hashes, templates and resource root: OK")
        from onmyoji_full import runtime_manifest
        from onmyoji_schema import catalog, validate_full_options
        manifest, _ = runtime_manifest()
        require(len(catalog()["tasks"]) == 52, "Full OAS catalog is incomplete")
        for task_name in catalog()["tasks"]:
            validate_full_options(task_name, {"config": {}})
        record(f"OAS full runtime hashes ({len(manifest['files'])} files) and 52 schemas: OK")
        if getattr(sys, "frozen", False):
            check_full_package(record, oas_frame, oas_rules)
        qt_app = QApplication.instance() or QApplication([])
        app.configure_ui_font(qt_app)
        from PySide6.QtGui import QPixmap
        from onmyoji_environment import resource_root
        for name in ("arrow-up", "arrow-down", "check"):
            require(not QPixmap(str(resource_root() / "assets" / "icons" / f"{name}.png")).isNull(),
                    f"Dark-theme control icon is missing: {name}")
        record("Dark-theme control icons: OK")
        with tempfile.TemporaryDirectory() as folder:
            settings_path = Path(folder) / "smoke.ini"
            with patch.object(
                app, "QSettings", side_effect=lambda *_args: QSettings(str(settings_path), QSettings.IniFormat)
            ):
                window = app.MainWindow()
                require(hasattr(window, "collection_page"), "Collection page is missing")
                require(hasattr(window, "nav_collection_button"), "Collection navigation is missing")
                require(hasattr(window, "annotation_page"), "Annotation page is missing")
                require(hasattr(window, "nav_annotation_button"), "Annotation navigation is missing")
                require(hasattr(window, "image_color_page"), "Image/color page is missing")
                require(hasattr(window, "nav_image_color_button"), "Image/color navigation is missing")
                require(hasattr(window, "game_entry_page"), "Game-entry page is missing")
                require(hasattr(window, "onmyoji_page"), "Onmyoji page is missing")
                from onmyoji_nodes import normalize_task_node, task_node
                from onmyoji_node_ui import TaskOptionsDialog
                from onmyoji_schema import task_rows
                require(window.type_box.findData("onmyoji_task") >= 0,
                        "Onmyoji automation node type is missing")
                require(len([normalize_task_node(task_node(name)) for name in task_rows()]) == 54,
                        "Onmyoji node catalog is incomplete")
                window.task_list.setCurrentRow(0)
                window._bind_task_steps(0)
                window._insert_onmyoji_step(task_node("Orochi"))
                window.onmyoji_node_editor.seconds_spin.setValue(7200)
                require(window.steps[-1]["max_seconds"] == 7200,
                        "Onmyoji node properties did not update the flow")
                dialog = TaskOptionsDialog("Orochi", window.steps[-1]["options"])
                notes = dialog.editor.editors["config"].help_labels
                require("30 分钟" in notes[("orochi_config", "limit_time")].text(),
                        "Onmyoji beginner help is missing from detailed properties")
                require("不会自动登录" in window.onmyoji_node_editor.help_labels["account"].text(),
                        "Onmyoji account help is missing from the inspector")
                dialog.accept()
                require(dialog.options["config"]["orochi_config"]["limit_count"] == 30,
                        "Onmyoji detailed properties did not preserve task defaults")
                dialog.deleteLater()
                require(window._normalize_window_task(
                    json.loads(json.dumps(window.window_tasks[0])), 1
                )["steps"][-1]["max_seconds"] == 7200, "Onmyoji node JSON round trip failed")
                record("54 Onmyoji flow nodes, inspector, detailed properties and JSON: OK")
                record("Onmyoji visible Chinese field help and time examples: OK")
                require(not window.onmyoji_page.execute_button.isEnabled(),
                        "Onmyoji execution must require a read-only check")
                require(hasattr(window, "nav_game_entry_button"), "Game-entry navigation is missing")
                require(
                    not window.game_entry_page.execute_button.isEnabled(),
                    "Game-entry execution must require a live preview",
                )
                require(hasattr(window.image_color_page, "resolution_editor"), "Resolution controls are missing")
                color_frame = np.zeros((32, 48, 3), dtype=np.uint8)
                color_frame[10, 20] = (20, 30, 240)
                color_frame[12, 17] = (80, 220, 10)
                page = window.image_color_page
                page.set_frame(color_frame)
                page._add_sample({"x": 20, "y": 10, "rgb": [240, 30, 20]})
                page._add_sample({"x": 17, "y": 12, "rgb": [10, 220, 80]})
                page._rectangle_selected("region", [10, 8, 24, 18])
                color_step = page.build_step("click")
                match = find_color_pattern(
                    color_frame, color_step["color_points"], 0, color_step["search_region"]
                )
                require(match.location == (20, 10) and match.count == 1, "Color rule geometry differs")
                normalized_color = window._normalize_step(color_step)
                require(
                    normalized_color["color_points"] == color_step["color_points"]
                    and normalized_color["search_region"] == [10, 8, 24, 18],
                    "Color rule was not preserved on import",
                )
                require(
                    hasattr(window.annotation_page, "rename_class_button")
                    and hasattr(window.annotation_page, "delete_class_button"),
                    "Annotation class controls are missing",
                )
                require(
                    hasattr(window, "pixel_similarity_spin"),
                    "Image color verification control is missing",
                )
                require(
                    window._normalize_step({
                        "type": "window_click_image", "pixel_similarity": 0.9,
                    })["pixel_similarity"] == 0.9,
                    "Image color threshold was not preserved on import",
                )
                selected_window = {
                    "hwnd": 101, "title": "VisionFlow smoke target",
                    "process_name": "smoke-game.exe", "process_id": 1001,
                    "x": 0, "y": 0, "width": 1280, "height": 760,
                    "client_width": 1280, "client_height": 720,
                }
                other_window = {
                    **selected_window, "hwnd": 202, "process_id": 2002,
                    "title": "VisionFlow smoke target-1",
                }
                require(app.ScriptWorker._matching_windows(
                    [other_window, selected_window], selected_window["title"], "smoke-game.exe",
                ) == [selected_window], "Complete-title lookup selected another instance")
                task = window.window_tasks[0]
                task["title_contains"] = selected_window["title"]
                task["process_name"] = selected_window["process_name"]
                with patch.object(app.ScriptWorker, "_enumerate_windows",
                                  return_value=[other_window, selected_window]):
                    window._refresh_window_task_list(0)
                    window.task_window_choice_box.setCurrentIndex(0)
                    window.task_window_choice_box.setCurrentIndex(2)
                with patch.object(app.ScriptWorker, "_enumerate_windows",
                                  return_value=[selected_window, other_window]):
                    window._refresh_window_task_list(0)
                require(window.task_window_choice_box.currentData()["hwnd"] == 101,
                        "Refreshing task choices changed the selected window")
                target_step = window._task_script_steps(task)[0]
                require(target_step["selected_window"]["hwnd"] == 101,
                        "Task startup lost the manually selected window")
                worker = app.ScriptWorker([], Path(folder))
                worker._enumerate_windows = Mock(return_value=[other_window, selected_window])
                worker._resolve_background_input_handle = Mock()
                worker._resolve_emulator_capture_backend = Mock(return_value=None)
                worker._background_input_hwnd = Mock(return_value=101)
                require(worker._find_window(target_step)["hwnd"] == 101,
                        "Worker lookup switched to another window")
                worker._enumerate_windows.return_value = [other_window]
                try:
                    worker._find_window(target_step)
                except app.AutomationError:
                    pass
                else:
                    raise RuntimeError("Closed selection fell back to another instance")
                record("Selected-window binding, exact-title lookup and closed-window rejection: OK")
                window._autosave_timer.stop()
                window.deleteLater()
                record("Qt window and image/color workbench: OK")

            path = Path(folder) / "中文模板.png"
            frame = np.full((128, 256, 3), 255, dtype=np.uint8)
            cv2.putText(frame, "Test 123", (12, 82), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
            success, png = cv2.imencode(".png", frame)
            require(success, "PNG encoding failed")
            path.write_bytes(png.tobytes())
            session = CaptureSession(
                Path(folder), "采集自检", {"hwnd": 1, "title": "Smoke"},
                interval=1, limit=3, dedup=True,
            )
            capture_args = {"backend": "smoke", "origin": (0, 0), "captured_at": "smoke"}
            first = session.save(frame, manual=False, **capture_args)
            require(first is not None, "Collection failed to save first frame")
            require(session.save(frame, manual=False, **capture_args) is None, "Collection dedup failed")
            require(session.save(frame, manual=True, **capture_args) is not None, "Manual collection was dropped")
            session.finish("stopped", "smoke")
            require(session.saved == 2 and session.skipped == 1, "Collection counters differ")
            require((session.directory / "frames.jsonl").is_file(), "Collection manifest is missing")
            record("Collection storage, dedup and manual capture: OK")
            _cv2, decoded = app.ScriptWorker._read_color_image(path)
            require(decoded.shape == frame.shape, "Decoded image dimensions differ")
            worker = app.ScriptWorker([], Path(folder))
            worker._capture = lambda: (cv2, frame, (0, 0))
            worker._capture_window = lambda: (cv2, frame, (100, 200))
            step = {"image": str(path), "confidence": 0.95, "timeout": 1}
            require(worker._wait_for_image(step) == (128, 64), "Screen image match returned incorrect coordinates")
            require(worker._wait_for_window_image(step) == (228, 264), "Window image match returned incorrect coordinates")
            record("Chinese-path screen/window image steps: OK")
            tinted = (frame.astype(np.float32) * 0.35 + 145).astype(np.uint8)
            tinted_match = app.find_template_match(cv2, tinted, frame)
            require(tinted_match.score >= 0.95, "Overlay test lost the structural match")
            require(
                app.template_pixel_similarity(cv2, tinted, frame, tinted_match) < 0.9,
                "Overlay passed the image color threshold",
            )
            record("Image color threshold rejects overlay: OK")
            scaled = cv2.resize(frame, None, fx=0.9, fy=0.9, interpolation=cv2.INTER_AREA)
            scaled_frame = cv2.copyMakeBorder(scaled, 12, 12, 18, 18, cv2.BORDER_CONSTANT)
            scaled_match = app.find_template_match(cv2, scaled_frame, frame)
            require(scaled_match.score >= 0.95 and abs(scaled_match.scale - 0.9) < 0.001, "Multi-scale matching failed")
            fitted, content = app.fit_frame_to_size(cv2, frame, 300, 300)
            require(fitted.shape[:2] == (300, 300) and content[2:] == (300, 150), "Aspect-fit geometry differs")
            record("Multi-scale matching and aspect-fit capture: OK")
            worker._capture_window = lambda: (cv2, color_frame, (100, 200))
            require(worker._wait_for_window_color(color_step) == (120, 210), "Window color coordinates differ")
            roi_frame = np.random.default_rng(42).integers(0, 256, (70, 90, 3), dtype=np.uint8)
            roi_template = roi_frame[22:36, 37:53].copy()
            roi_match, roi_pixel = worker._test_template_rule(
                roi_frame, roi_template, {"search_region": [30, 15, 32, 30]}
            )
            require(
                roi_match.location == (37, 22) and roi_match.score >= 0.99 and roi_pixel >= 0.99,
                "Region template match did not restore original coordinates",
            )
            record("Window color patterns and image search regions: OK")
            entry_frames = {}
            entry_states = []
            for role in ("start", "ready"):
                entry_frame = np.zeros((70, 90, 3), np.uint8)
                targets = []
                for index, (x, y) in enumerate(((37, 22), (5, 2))):
                    template = np.random.default_rng(
                        10 + index + (100 if role == "ready" else 0)
                    ).integers(0, 256, (10, 14, 3), dtype=np.uint8)
                    entry_frame[y:y + 10, x:x + 14] = template
                    name = f"entry-{role}-{index}.png"
                    ok, encoded = cv2.imencode(".png", template)
                    require(ok, "Entry template encoding failed")
                    (Path(folder) / name).write_bytes(encoded.tobytes())
                    targets.append({
                        "image": name, "search_region": [max(0, x - 5), max(0, y - 2), 26, 20],
                        "confidence": 0.95, "pixel_similarity": 0.95,
                    })
                entry_states.append({"id": role, "role": role, "targets": targets})
                entry_frames[role] = entry_frame
            entry_path = Path(folder) / "entry-profile.json"
            entry_path.write_text(json.dumps({
                "version": 1, "name": "Smoke entry", "reference_size": [90, 70],
                "states": entry_states,
            }), encoding="utf-8")
            entry_profile = load_entry_profile(entry_path)
            entry_matcher = EntryMatcher(entry_profile, worker)
            entry_backend = Mock()
            entry_backend.capture.return_value = (entry_frames["start"], (100, 200))
            preview = EntryRunner(entry_profile, entry_backend, entry_matcher).run()
            require(preview.observation.role == "start", "Entry preview did not recognize start")
            require(not entry_backend.click.called, "Entry preview dispatched input")
            entry_backend.capture.side_effect = [
                (entry_frames[role], (100, 200))
                for role in ("start", "start", "start", "ready", "ready")
            ]
            outcome = EntryRunner(
                entry_profile, entry_backend, entry_matcher, sleep=lambda _seconds: None
            ).run(execute=True)
            require(outcome.status == "ready" and outcome.clicks == 1, "Entry closed loop failed")
            require(entry_backend.click.call_args.args == (144, 227), "Entry origin mapping differs")
            record("Game-entry preview and simulated closed-loop confirmation: OK")
            adapted_frame = np.zeros((120, 120, 3), np.uint8)
            adapted_step = {
                **color_step, "reference_size": [48, 32], "scale_mode": "fit",
                "color_tolerance": 0, "offset_x": 4, "offset_y": -2,
            }
            mapping = ResolutionMapping.for_frame(adapted_frame, adapted_step)
            anchor = mapping.point(20, 10)
            for point in mapping.color_points(adapted_step["color_points"]):
                adapted_frame[anchor[1] + point["dy"], anchor[0] + point["dx"]] = point["rgb"][::-1]
            worker._capture_window = lambda: (cv2, adapted_frame, (100, 200))
            with patch.object(worker, "_mouse_action") as mouse:
                worker.execute_step(adapted_step)
                mouse.assert_called_once_with("click", 160, 240)
            adapted_template = np.random.default_rng(9).integers(0, 256, (8, 12, 3), dtype=np.uint8)
            candidate = mapping.template(cv2, adapted_template)
            x, y = mapping.point(12, 8)
            adapted_frame[y:y + candidate.shape[0], x:x + candidate.shape[1]] = candidate
            adapted_match, adapted_pixel = worker._test_template_rule(
                adapted_frame, adapted_template, {**adapted_step, "search_region": []}
            )
            require(
                adapted_match.location == (x, y) and adapted_pixel >= 0.99,
                "Resolution-adapted template did not match",
            )
            record("Reference resolution, letterbox mapping and scaled click offsets: OK")
            record("Starting RapidOCR inference")
            worker._run_ocr(frame)
            record("RapidOCR inference: OK")
        record("PASS")
        return 0
    except Exception:
        record(traceback.format_exc())
        record("FAIL")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
