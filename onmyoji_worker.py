# SPDX-License-Identifier: GPL-3.0-only
"""Headless task process. File IPC also works in a windowed PyInstaller EXE."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from onmyoji_environment import prepare_worker_process

prepare_worker_process()

from onmyoji_catalog import validate_limits, validate_options
from onmyoji_runtime import Cancelled, RuleBook, Snapshot, TaskEngine, read_image


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    path = Path(path)
    if path.stat().st_size > 2_000_000:
        raise ValueError("IPC 消息过大")
    return json.loads(path.read_text(encoding="utf-8"))


class RpcBackend:
    def __init__(self, directory, deadline):
        self.directory, self.deadline = Path(directory), deadline
        self.sequence = 0

    def check(self):
        if (self.directory / "cancel").exists():
            raise Cancelled("已停止")
        if time.monotonic() >= self.deadline:
            from onmyoji_runtime import TaskTimeout
            raise TaskTimeout("工作进程超过时限")

    def request(self, operation, **data):
        self.check()
        self.sequence += 1
        write_json(self.directory / f"request-{self.sequence:06d}.json", {
            "id": self.sequence, "operation": operation, **data,
        })
        while True:
            self.check()
            response_path = self.directory / f"response-{self.sequence:06d}.json"
            if response_path.exists():
                response = read_json(response_path)
                if response.get("id") == self.sequence:
                    if response.get("error"):
                        raise RuntimeError(response["error"])
                    self.check()
                    return response.get("data")
            time.sleep(.025)

    def capture(self):
        data = self.request("capture")
        return Snapshot(read_image(self.directory / "current.png"), int(data["frame_id"]),
                        tuple(data["geometry"]), float(data["captured"]))

    def click(self, shot, point, rule):
        self.request("click", frame_id=shot.id, geometry=shot.geometry, point=point, rule=rule)

    def runtime_action(self, shot, kind, **data):
        return self.request("runtime_action", frame_id=shot.id, geometry=shot.geometry,
                            kind=kind, **data)

    def runtime_command(self, kind, **data):
        return self.request("runtime_command", kind=kind, **data)

    def notify(self, kind, data):
        self.request("event", kind=kind, data=data)


def run_job(directory):
    directory = Path(directory).resolve()
    try:
        job = read_json(directory / "job.json")
        validate_limits(job["max_seconds"], job["max_clicks"])
        options = validate_options(job["task"], job["options"])
        backend = RpcBackend(directory, time.monotonic() + job["max_seconds"])
        if job.get("supervised"):
            while not (directory / "ready").is_file():
                backend.check()
                time.sleep(.025)
        rules = RuleBook()
        if rules.fingerprint != job["fingerprint"]:
            raise ValueError("主进程与工作进程的任务素材版本不一致")
        backend.check()
        if "config" in options:
            from onmyoji_full import run_full_queue, runtime_manifest
            _, fingerprint = runtime_manifest()
            if fingerprint != job.get("runtime_fingerprint"):
                raise ValueError("完整任务包版本发生变化")
            result = run_full_queue(
                backend, job["task"], options, directory, serial=job["serial"],
                preview=job["mode"] == "preview", max_seconds=job["max_seconds"],
                max_actions=job["max_clicks"],
            )
        else:
            engine = TaskEngine(
                backend, rules, check=backend.check, notify=backend.notify,
                max_seconds=job["max_seconds"], max_clicks=job["max_clicks"],
            )
            result = engine.run(job["task"], options, preview=job["mode"] == "preview")
    except Cancelled:
        result = {"status": "cancelled", "message": "已停止", "clicks": 0}
    except Exception as exc:
        result = {"status": "failed", "message": str(exc), "clicks": 0}
    write_json(directory / "result.json", result)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", type=Path, required=True)
    return run_job(parser.parse_args().job)


if __name__ == "__main__":
    raise SystemExit(main())
