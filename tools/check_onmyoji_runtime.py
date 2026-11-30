"""Read-only verification of all 52 task imports, resources and parameters."""

from __future__ import annotations

import argparse
import ast
import importlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from onmyoji_environment import prepare_worker_process

prepare_worker_process()

from onmyoji_full import activated, build_configuration, RuntimeDevice, runtime_manifest
from onmyoji_schema import catalog, validate_full_options, task_rows


class NoInputBackend:
    def __getattr__(self, name):
        raise AssertionError(f"Read-only construction attempted device operation: {name}")


def verify():
    manifest, digest = runtime_manifest()
    result = {"source_files": len(manifest["files"]), "fingerprint": digest,
              "python": sys.version, "tasks": {}, "utilities": {}}
    with tempfile.TemporaryDirectory() as folder, activated(Path(folder), materialize=False):
        for name in task_rows():
            row = {"configuration": False, "import": False, "construction": False, "live_game": False}
            try:
                options = validate_full_options(name, {"config": {}})
                row["configuration"] = True
                module = importlib.import_module(f"tasks.{name}.script_task")
                if not callable(module.ScriptTask.run):
                    raise ValueError("Missing callable task entry")
                row["import"] = True
                config = build_configuration(name, options, folder, lambda *_: None, "offline-check")
                device = RuntimeDevice(NoInputBackend(), lambda: None)
                device.config = config
                module.ScriptTask(config, device)
                row["construction"] = True
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
            result["tasks" if name in catalog()["tasks"] else "utilities"][name] = row
        root = Path.cwd()
        references = {}
        for source in (root / "tasks").rglob("*.py"):
            if source.name == "assets.py":
                continue
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8-sig"))):
                if isinstance(node, ast.Attribute):
                    references.setdefault(node.attr, []).append(
                        f"{source.relative_to(root).as_posix()}:{node.lineno}")
        missing = []
        for source in (root / "tasks").rglob("assets.py"):
            parsed = ast.parse(source.read_text(encoding="utf-8-sig"))
            for node in ast.walk(parsed):
                if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
                    continue
                name = getattr(node.targets[0], "id", "")
                for keyword in node.value.keywords:
                    if keyword.arg != "file" or not isinstance(keyword.value, ast.Constant):
                        continue
                    file = keyword.value.value
                    if not isinstance(file, str) or (root / file).is_file():
                        continue
                    missing.append({
                        "source": source.relative_to(root).as_posix(), "rule": name,
                        "file": file, "upstream_missing": True,
                        "known_adapter": "shared SummonAssets.I_SM_CONFIRM_2"
                        if name == "I_SM_CONFIRM_2" else
                        "fixed-coordinate use; no template load"
                        if name.startswith("I_WQ_FRIEND_") or name == "I_PASS_8" else None,
                        "code_references": references.get(name, []),
                        "classification": "shared_rule_alias" if name == "I_SM_CONFIRM_2" else (
                            "coordinate_only" if name.startswith("I_WQ_FRIEND_") or name == "I_PASS_8"
                            else "no_attribute_reference_in_task_source"),
                    })
        result["upstream_missing_assets"] = missing
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = verify()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    failed = {name: row["error"] for name, row in {
        **result["tasks"], **result["utilities"]}.items() if row.get("error")}
    for name, error in failed.items():
        print(f"{name}: {error}")
    print(f"Verified entries: {54 - len(failed)}/54 (52 tasks + 2 utilities); "
          f"source files: {result['source_files']}")
    print(f"Upstream asset paths absent from the pinned tree: {len(result['upstream_missing_assets'])}")
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
