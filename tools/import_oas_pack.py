"""Import a hash-verified, deliberately limited OAS task pack without imports."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path
import shutil


COMMIT = "f1ba2a5c504876b200a8bf4416a94c5631a870bb"
SELECTIONS = {
    "GameUi": {
        "I_CHECK_MAIN", "I_MAIN_SCROLL_CLOSE", "I_MAIN_GOTO_FRIENDS",
        "I_MAIN_GOTO_DAILY", "I_MAIN_GOTO_MALL", "I_CHECK_FRIENDS",
        "I_CHECK_DAILY", "I_CHECK_MALL", "I_CHECK_MALL_PURPLE",
        "I_CHECK_MALL_RECOMMEND", "I_BACK_DAILY", "I_AD_CLOSE_RED",
    },
    "GlobalGame": {
        "I_UI_REWARD", "I_UI_BACK_RED", "I_UI_BACK_YELLOW", "I_UI_BACK_CIRCLE",
        "I_NETWORK_ABNORMAL", "I_NETWORK_ERROR",
    },
    "Pets": {
        "I_PET_HOUSE", "I_PET_CLAW", "I_PET_FEAST", "I_PET_FEED",
        "I_PET_SKIP", "I_PET_EXIT", "O_PET_FEED_AP",
    },
    "DailyTrifles": {
        "I_L_FRIENDS", "I_L_LOVE", "I_L_COLLECT", "I_ONE_CLICK_BLESS",
        "I_CLICK_BLESS", "I_LUCK_TITLE", "I_FRIENDSHIP_UP", "I_FRIEND_TAB",
        "I_ROOM_GIFT", "I_GIFT_RECOMMEND", "I_GIFT_SIGN", "O_LUCK_MSG",
    },
    "TalismanPass": {
        "I_TP_GET_ALL", "I_RED_POINT_LEVEL", "I_TP_LEVEL_1", "I_TP_LEVEL_2",
        "I_TP_LEVEL_3", "I_TP_GOTO", "I_TP_EXP", "I_OVERFLOW_CONFIRME",
        "I_TP_SOUL_1", "I_TP_SOUL_2", "I_TP_SOUL_3",
    },
}


def import_pack(source: Path, tree_path: Path, destination: Path) -> dict:
    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    if tree["sha"] != COMMIT or tree.get("truncated"):
        raise ValueError("Expected the complete pinned Git tree")
    blobs = {item["path"]: item["sha"] for item in tree["tree"] if item["type"] == "blob"}
    originals = {"LICENSE", "tasks/base_task.py", "tasks/GameUi/default_pages.py",
                 "tasks/Component/config_scheduler.py", "module/atom/image.py"}
    rules = {}
    for task, names in SELECTIONS.items():
        relative = f"tasks/{task}/assets.py"
        originals.add(relative)
        if task in {"Pets", "DailyTrifles", "TalismanPass"}:
            originals.update({f"tasks/{task}/config.py", f"tasks/{task}/script_task.py"})
        parsed = ast.parse((source / relative).read_text(encoding="utf-8-sig"))
        found = set()
        for node in ast.walk(parsed):
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
                continue
            name = getattr(node.targets[0], "id", "")
            if name not in names:
                continue
            found.add(name)
            values = {key.arg: ast.literal_eval(key.value) for key in node.value.keywords}
            values["kind"] = node.value.func.id
            values["source"] = relative
            if "file" in values:
                values["file"] = values["file"].removeprefix("./")
                originals.add(values["file"])
            rules[name] = values
        if found != names:
            raise ValueError(f"Missing rules: {names - found}")
    # Upstream constructs this rule inside run(), rather than assets.py.
    rules["I_TP_TASK_TAB"] = {
        "kind": "RuleImage", "roi_front": [1198, 328, 36, 73],
        "roi_back": [1185, 307, 64, 117], "threshold": .8,
        "method": "Template matching", "file": "tasks/TalismanPass/tp/tp_task_tab.png",
        "source": "tasks/TalismanPass/script_task.py",
    }
    originals.add(rules["I_TP_TASK_TAB"]["file"])
    hashes, payloads = {}, {}
    for relative in sorted(originals):
        payload = (source / relative).read_bytes()
        git_hash = hashlib.sha1(f"blob {len(payload)}\0".encode() + payload).hexdigest()
        if git_hash != blobs.get(relative):
            raise ValueError(f"Git hash mismatch: {relative}")
        hashes[relative] = {"git_blob": git_hash, "sha256": hashlib.sha256(payload).hexdigest()}
        payloads[relative] = payload
    # Verify the entire selected closure before changing the destination.
    for relative, payload in payloads.items():
        path = destination / "upstream" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    manifest = {
        "schema": 1, "repository": "https://github.com/nearaura/OnmyojiAutoScript",
        "commit": COMMIT, "license": "GPL-3.0",
        "reference_size": [1280, 720], "files": hashes, "rules": rules,
        "modifications": "Originals unmodified. VisionFlow adapts bounded workflows, BGR "
                         "matching, IPC, cancellation, results and scheduling separately.",
    }
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    shutil.copyfile(source / "LICENSE", destination / "COPYING")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("onmyoji_pack"))
    args = parser.parse_args()
    manifest = import_pack(args.source, args.tree, args.output)
    print(f"Verified {len(manifest['files'])} files; imported {len(manifest['rules'])} rules")


if __name__ == "__main__":
    main()
