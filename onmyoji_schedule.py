# SPDX-License-Identifier: GPL-3.0-only
"""Select enabled tasks for one explicitly selected device and account."""

from __future__ import annotations

from datetime import datetime

from onmyoji_catalog import RunLedger
from onmyoji_schema import catalog, task_rows


def due_tasks(options_by_task, history, profile, serial, account, *, now=None, rule=None):
    from onmyoji_full import _apply_changes
    now = now or datetime.now().astimezone()
    candidates = []
    for name, options in options_by_task.items():
        if name not in task_rows():
            continue
        row = task_rows()[name]
        if not row["field"]:
            continue
        defaults = row["defaults"].get("scheduler", {})
        requested = options.get("config", {}).get("scheduler", defaults)
        saved = profile.get("model", {}).get(row["field"], {}).get("scheduler", defaults)
        earlier = profile.get("options_by_task", {}).get(name, {}).get(
            "config", {}).get("scheduler", defaults)
        scheduler = _apply_changes(saved, earlier, requested)
        if not scheduler.get("enable"):
            continue
        next_run = datetime.fromisoformat(scheduler["next_run"]).astimezone()
        record = history.get("tasks", {}).get(RunLedger.key(serial, account, name), {})
        if record.get("next_run"):
            next_run = max(next_run, datetime.fromisoformat(record["next_run"]).astimezone())
        if next_run <= now:
            candidates.append((scheduler.get("priority", 5), next_run, name))
    rule = rule or profile.get("model", {}).get("script", {}).get(
        "optimization", {}).get("schedule_rule", "Filter")
    if rule == "FIFO":
        return sorted(candidates, key=lambda row: (row[2] != "Restart", row[1]))
    if rule == "Priority":
        return sorted(candidates, key=lambda row: (row[0], row[2] != "Restart", row[1]))
    order = {name: i for i, name in enumerate(catalog().get("scheduler_priority", []))}
    return sorted(candidates, key=lambda row: (order.get(row[2], len(order)), row[1], row[2]))
