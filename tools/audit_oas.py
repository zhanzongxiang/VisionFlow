"""Inventory an OAS source snapshot without importing or running its code."""

from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET


def read_ast(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=path.as_posix())


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def menu_groups(root: Path) -> dict[str, list[str]]:
    groups = {}
    for node in ast.walk(read_ast(root / "module/config/config_menu.py")):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Subscript) or dotted(target.value) != "self.menu":
            continue
        key, value = ast.literal_eval(target.slice), ast.literal_eval(node.value)
        if isinstance(key, str) and isinstance(value, list):
            groups[key] = value
    return groups


def registered_groups(root: Path) -> list[dict[str, Any]]:
    tree = read_ast(root / "module/config/config_model.py")
    model = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ConfigModel")
    imports = {
        alias.asname or alias.name: f"{node.module}.{alias.name}"
        for node in tree.body if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    groups = []
    for field in model.body:
        if not isinstance(field, ast.AnnAssign) or not isinstance(field.target, ast.Name):
            continue
        name = dotted(field.annotation)
        if not imports.get(name, "").startswith("tasks."):
            continue
        groups.append({
            "id": name,
            "config_field": field.target.id,
            "config_file": imports[name].rsplit(".", 1)[0].replace(".", "/") + ".py",
            "registry_line": field.lineno,
        })
    return groups


def local_imports(root: Path, relative: str, tree: ast.Module) -> set[str]:
    result = set()
    parent = list(Path(relative).parent.parts)
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = parent[: len(parent) - node.level + 1] if node.level else []
            base = ".".join([*prefix, *([node.module] if node.module else [])])
            modules = [base, *(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")]
        for module in modules:
            for candidate in (module.replace(".", "/") + ".py", module.replace(".", "/") + "/__init__.py"):
                if (root / candidate).is_file():
                    result.add(candidate)
    return result


def dependency_closure(entry: str, imports: dict[str, set[str]]) -> list[str]:
    seen = set()
    pending = [entry]
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        pending.extend(imports.get(path, ()))
    return sorted(seen)


def verify_snapshot(root: Path, tree_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    index = json.loads(tree_path.read_text(encoding="utf-8-sig"))
    if index.get("truncated"):
        raise ValueError("The GitHub tree is truncated; use a complete tree.")
    blobs = [entry for entry in index["tree"] if entry["type"] == "blob"]
    failures = []
    for entry in blobs:
        file = (root / entry["path"]).resolve()
        if not file.is_relative_to(root):
            raise ValueError("Tree path escapes the source directory.")
        if not file.is_file():
            failures.append({"path": entry["path"], "reason": "missing"})
            continue
        content = file.read_bytes()
        blob_hash = hashlib.sha1(b"blob " + str(len(content)).encode("ascii") + b"\0" + content).hexdigest()
        if blob_hash != entry["sha"]:
            failures.append({"path": entry["path"], "reason": "git_blob_hash_mismatch"})
    return {
        "tree_sha": index["sha"],
        "tracked_files": len(blobs),
        "verified_files": len(blobs) - len(failures),
        "failures": failures,
    }, blobs


def build_inventory(
    root: Path, tree_path: Path, commit: str, *, runtime_source_only: bool = False,
) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("--commit must be a full Git commit SHA.")
    verification, blobs = verify_snapshot(root, tree_path)
    metadata = {
        "LICENSE", "requirements-in.txt", "requirements.txt",
        "assets/i18n/zh-CN.json", "module/config/i18n/zh_CN.xml",
    }
    required = {
        entry["path"] for entry in blobs
        if not runtime_source_only
        or (entry["path"].endswith(".py") and not entry["path"].startswith("tests/"))
        or entry["path"] in metadata
    }
    fatal_failures = [failure for failure in verification["failures"] if failure["path"] in required]
    verification.update({
        "scope": "runtime_python_and_registry_metadata" if runtime_source_only else "all_tracked_files",
        "required_files": len(required),
        "required_verified_files": len(required) - len(fatal_failures),
        "full_snapshot_verified": not verification["failures"],
    })
    if fatal_failures:
        raise ValueError(f"Snapshot verification failed: {fatal_failures[:5]}")

    trees = {}
    parse_errors = []
    failed_paths = {failure["path"] for failure in verification["failures"]}
    for entry in blobs:
        relative = entry["path"]
        if relative.endswith(".py") and relative in required and relative not in failed_paths:
            try:
                trees[relative] = read_ast(root / relative)
            except (SyntaxError, UnicodeError) as exc:
                parse_errors.append({"path": relative, "error": str(exc)})
    imports = {path: local_imports(root, path, tree) for path, tree in trees.items()}
    menu = menu_groups(root)
    translations = {
        message.findtext("source"): message.findtext("translation")
        for message in ET.parse(root / "module/config/i18n/zh_CN.xml").iter("message")
        if message.findtext("translation")
    }
    translations.update(json.loads((root / "assets/i18n/zh-CN.json").read_text(encoding="utf-8-sig")))
    records = []
    infrastructure = {"Script", "Restart", "GlobalGame"}
    for group in registered_groups(root):
        name = group["id"]
        prefix = f"tasks/{name}/"
        files = [entry for entry in blobs if entry["path"].startswith(prefix)]
        entry_path = prefix + "script_task.py"
        tree = trees.get(entry_path)
        task_class = next((
            node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ScriptTask"
        ), None) if tree else None
        run = next((
            node for node in task_class.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "run"
        ), None) if task_class else None
        closure = dependency_closure(entry_path, imports) if tree else []
        calls = Counter()
        external_imports = set()
        for path in closure:
            if path not in trees:
                continue
            for node in ast.walk(trees[path]):
                if isinstance(node, ast.Call):
                    called = dotted(node.func)
                    if called.startswith(("self.device.", "self.config.")) or called in {
                        "sleep", "time.sleep", "subprocess.run", "subprocess.Popen",
                        "os.system", "requests.get", "requests.post",
                    }:
                        calls[called] += 1
                elif isinstance(node, ast.Import):
                    external_imports.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    external_imports.add(node.module.split(".")[0])
        categories = [category for category, members in menu.items() if name in members]
        records.append({
            **group,
            "label": translations.get(name, name),
            "kind": "infrastructure" if name in infrastructure else "game_task",
            "menu_groups": categories,
            "entry_file": entry_path if tree else None,
            "entry_run_line": run.lineno if run else None,
            "entry_run_declaration": (
                "declared" if run else "not_declared_in_entry_class" if task_class else None
            ),
            "entry_class_bases": [ast.unparse(base) for base in task_class.bases] if task_class else [],
            "source_status": "entry_present" if task_class else "needs_entry_review",
            "migration_status": "not_started",
            "validation": {"offline_replay": False, "live_game": False},
            "files": dict(sorted(Counter(Path(entry["path"]).suffix or "<none>" for entry in files).items())),
            "source_bytes": sum(entry["size"] for entry in files),
            "direct_local_imports": sorted(imports.get(entry_path, ())),
            "reachable_local_python_files": closure,
            "reachable_import_roots": sorted(external_imports - {"module", "tasks"}),
            "reachable_selected_calls": dict(sorted(calls.items())),
        })
    registered_ids = {record["id"] for record in records}
    entry_folders = {
        entry["path"].split("/")[1]
        for entry in blobs if re.fullmatch(r"tasks/[^/]+/script_task\.py", entry["path"])
    }
    menu_ids = {name for members in menu.values() for name in members}
    shared_prefixes = ("tasks/Component/", "tasks/GameUi/", "tasks/GlobalGame/", "tasks/Utils/")
    return {
        "schema_version": 1,
        "upstream": {
            "repository": "https://github.com/nearaura/OnmyojiAutoScript",
            "commit": commit,
            "license": "GPL-3.0 (repository LICENSE)",
        },
        "method": (
            "Static AST and Git tree audit only. No upstream imports, task execution, "
            "dependency installation, model evaluation or game inputs. Reachability includes "
            "conditional/test imports and excludes dynamic imports; counts are not runtime coverage."
        ),
        "snapshot_verification": verification,
        "summary": {
            "registered_groups": len(records),
            "registered_game_tasks": sum(record["kind"] == "game_task" for record in records),
            "menu_game_tasks": sum(record["kind"] == "game_task" and bool(record["menu_groups"]) for record in records),
            "game_tasks_with_entry": sum(
                record["kind"] == "game_task" and record["source_status"] == "entry_present"
                for record in records
            ),
            "python_files_parsed": len(trees),
            "python_parse_errors": parse_errors,
            "python_files_outside_audit_scope": [
                entry["path"] for entry in blobs
                if entry["path"].endswith(".py") and entry["path"] not in required
            ],
            "repository_file_extensions": dict(sorted(Counter(
                Path(entry["path"]).suffix or "<none>" for entry in blobs
            ).items())),
            "task_file_extensions": dict(sorted(Counter(
                Path(entry["path"]).suffix or "<none>" for entry in blobs
                if entry["path"].startswith("tasks/")
            ).items())),
            "model_files_in_tree": [
                entry["path"] for entry in blobs
                if Path(entry["path"]).suffix.lower() in {".onnx", ".pt", ".pth", ".tflite", ".pb"}
            ],
            "entries_without_registered_group": sorted(entry_folders - registered_ids),
            "registered_game_tasks_without_menu": sorted(
                record["id"] for record in records
                if record["kind"] == "game_task" and not record["menu_groups"]
            ),
            "menu_tasks_without_registered_group": sorted(
                menu_ids - registered_ids - set(menu.get("Tools", []))
            ),
        },
        "menu": menu,
        "shared_python_files": sorted(
            path for path in trees if path.startswith(shared_prefixes) or path == "tasks/base_task.py"
        ),
        "groups": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Extracted, pinned OAS source snapshot")
    parser.add_argument("--tree", required=True, type=Path, help="GitHub recursive Git tree JSON")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--runtime-source-only", action="store_true",
        help="Require runtime Python and registry metadata hashes; report missing assets/tests separately",
    )
    args = parser.parse_args()
    try:
        inventory = build_inventory(
            args.source.resolve(), args.tree.resolve(), args.commit,
            runtime_source_only=args.runtime_source_only,
        )
    except (OSError, ValueError, KeyError, StopIteration, SyntaxError) as exc:
        parser.exit(1, f"Audit failed: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = inventory["summary"]
    print(json.dumps({
        key: summary[key] for key in (
            "registered_groups", "registered_game_tasks", "menu_game_tasks",
            "game_tasks_with_entry", "python_files_parsed", "python_parse_errors",
        )
    }, ensure_ascii=False))
    print(f"Inventory: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
