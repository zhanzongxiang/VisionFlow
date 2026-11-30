# SPDX-License-Identifier: GPL-3.0-only
"""Deterministic image/action replay for OAS adaptations; never sends input."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import time

from onmyoji_runtime import RuleBook, Snapshot, TaskEngine, normalize_frame, read_image


class ReplayClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class ReplayBackend:
    def __init__(self, states, initial, clock):
        self.states, self.state, self.clock = states, initial, clock
        self.entered, self.sequence, self.actions = clock(), 0, []
        self.events = []

    def enter(self, name):
        if name not in self.states:
            raise ValueError(f"回放缺少状态：{name}")
        self.state, self.entered = name, self.clock()

    def capture(self):
        state = self.states[self.state]
        seen = set()
        while state.get("after") and self.clock() - self.entered >= state["after"]["seconds"]:
            if self.state in seen:
                raise ValueError("回放定时状态形成循环")
            seen.add(self.state)
            self.enter(state["after"]["next"])
            state = self.states[self.state]
        self.sequence += 1
        image = state["frame"].copy()
        return Snapshot(image, self.sequence, tuple(state.get("geometry", (1280, 720))),
                        self.clock())

    def click(self, shot, point, rule):
        actions = self.states[self.state].get("actions", {})
        if rule not in actions:
            raise ValueError(f"回放在 {self.state} 不接受动作 {rule}")
        self.actions.append({"state": self.state, "rule": rule, "point": list(point)})
        self.enter(actions[rule])

    def check(self):
        if self.sequence > 100000:
            raise ValueError("回放截图次数超过限制")

    def notify(self, kind, data):
        self.events.append({"kind": kind, "data": data})

    def runtime_action(self, shot, kind, *, points, name="", **kwargs):
        rule = name or kind
        self.click(shot, points[0], rule)

    def runtime_command(self, kind, **kwargs):
        command = self.states[self.state].get("commands", {}).get(kind)
        if not isinstance(command, dict) or "result" not in command:
            raise ValueError(f"回放在 {self.state} 没有设备命令结果：{kind}")
        if "next" in command:
            self.enter(command["next"])
        return command["result"]


def replay(path, *, rules=None, ocr=None):
    path = Path(path).resolve()
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != 1:
        raise ValueError("回放格式版本无效")
    states = {}
    for name, state in document["states"].items():
        frame, _ = normalize_frame(read_image(path.parent / state["image"]))
        states[name] = {**state, "frame": frame}
    full = "config" in document.get("options", {})
    clock = time.monotonic if full else ReplayClock()
    backend = ReplayBackend(states, document["initial"], clock)
    if full:
        from onmyoji_full import run_full_queue
        with tempfile.TemporaryDirectory(prefix="VisionFlow-replay-") as directory:
            result = run_full_queue(
                backend, document["task"], document["options"], directory, serial="offline-replay",
                max_seconds=document.get("max_seconds", 180),
                max_actions=document.get("max_actions", 5000))
    else:
        engine = TaskEngine(backend, rules or RuleBook(), clock=clock, sleep=clock.sleep,
                            ocr=ocr, max_seconds=document.get("max_seconds", 180))
        result = engine.run(document["task"], document.get("options", {}))
    expected = document["expected"]
    return {
        **result, "actions": backend.actions, "events": backend.events, "final_state": backend.state,
        "matched": result["status"] == expected["status"]
                   and backend.state == expected["state"]
                   and [item["rule"] for item in backend.actions] == expected["actions"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path)
    args = parser.parse_args()
    result = replay(args.scenario)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
