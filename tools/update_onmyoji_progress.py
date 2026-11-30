"""Update implementation status from a completed read-only runtime audit."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from onmyoji_catalog import COMMIT
from onmyoji_schema import task_rows


def update(report, output, package_check=None):
    frozen_tested = package_check is not None
    if frozen_tested:
        evidence = package_check.read_text(encoding="utf-8").splitlines()
        if not evidence or evidence[-1] != "PASS" or not any(
                line == "Bundled worker IPC and original courtyard recognition: OK"
                for line in evidence):
            raise ValueError("The formal executable package check must pass")
    entries = {**report["tasks"], **report["utilities"]}
    if len(report["tasks"]) != 52 or any(
            not row.get("construction") or row.get("error") for row in entries.values()):
        raise ValueError("The full runtime audit must pass before updating progress")
    tasks = {}
    for name, result in entries.items():
        row = task_rows()[name]
        tasks[name] = {
            "category": row["category"], "source_imported": True,
            "migration_status": "integrated_pending_live_validation",
            "adapter": "isolated_original_runtime",
            "configuration_validated": result["configuration"],
            "entry_import_tested": result["import"],
            "constructor_tested_without_input": result["construction"],
            "full_synthetic_workflow_test": (
                "test_onmyoji_full.DungeonWorkflowTests" if name in {"Orochi", "EvoZone"} else None),
            "native_subset_synthetic_test": (
                "test_onmyoji.EngineTests" if name in {"Pets", "DailyTrifles", "TalismanPass"} else None),
            "real_action_replay_tested": False, "live_tested": False,
        }
    payload = {
        "schema": 2, "updated": "2026-11-14", "source_commit": COMMIT,
        "baseline_inventory": "inventory.json", "runtime_audit": "runtime-check.json",
        "source_manifest": "../../onmyoji_pack/runtime-manifest.json",
        "menu_tasks_total": 52, "menu_tasks_integrated": 52,
        "remaining_menu_tasks_to_integrate": 0, "menu_tasks_live_verified": 0,
        "utility_entries": ["Restart", "GotoMain"],
        "foundation": {
            "source_files_verified": report["source_files"], "dependency_files_verified": 23,
            "worker": "isolated CPython 3.10 Windows x64", "gui_integrated": True,
            "device": "One explicitly bound MuMu ADB instance",
            "scheduler": "Enabled tasks per device/account, Filter/FIFO/Priority, next_run, cross-task queue",
            "frozen_build_tested": frozen_tested,
        },
        "upstream_limits": [
            "Pets play is disabled upstream",
            "DailyTrifles guild_wish and EvoZone wild are empty upstream",
            "SixRealms implements moon_sea only",
            "Hyakkiyakou supports ONNX Runtime / FP32; continuous_learning is forced off upstream",
            "31 missing upstream image paths: 24 lack task attribute references, "
            "6 are coordinate controls, 1 has a shared rule alias",
        ],
        "validation_limits": [
            "All entries import/construct; only explicitly named workflows have synthetic replays",
            "No current game-client action replay or live game validation",
            "PC native client and alternative capture/input drivers need separate adapters",
            "Legacy activity assets may not match currently available game events",
            *([] if frozen_tested else ["Existing packaged application has not been rebuilt"]),
        ],
        "tasks": tasks,
    }
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, default=Path("docs/onmyoji-migration/runtime-check.json"))
    parser.add_argument("--output", type=Path, default=Path("docs/onmyoji-migration/progress.json"))
    parser.add_argument("--package-check", type=Path,
                        help="Passing formal EXE report that also checked the bundled worker")
    args = parser.parse_args()
    update(json.loads(args.audit.read_text(encoding="utf-8")), args.output, args.package_check)
    print("Updated 52 task and 2 utility integration records; live validation remains pending")


if __name__ == "__main__":
    main()
