"""Materialize the complete pinned OAS task runtime, verifying every Git blob.

This tool only parses/copies source data. It never imports or runs OAS tasks.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path, PurePosixPath
import time
from urllib.request import Request, urlopen


COMMIT = "f1ba2a5c504876b200a8bf4416a94c5631a870bb"
REPOSITORY = "https://github.com/nearaura/OnmyojiAutoScript"


def blob_hash(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def selected(path):
    if path in {"LICENSE", "requirements.txt", "requirements-in.txt"}:
        return True
    if path == "dev_tools/assets_test.py":
        return True
    if path.startswith(("tasks/", "assets/i18n/", "module/")):
        return not (path.startswith("module/gui/") or
                    PurePosixPath(path).name.startswith("test_") or
                    "/__pycache__/" in path)
    return False


def checked_path(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes runtime root: {relative}")
    return path


def import_runtime(source, tree_path, output, *, fetch=False, workers=6):
    tree = json.loads(tree_path.read_text(encoding="utf-8-sig"))
    if tree.get("sha") != COMMIT or tree.get("truncated"):
        raise ValueError("Expected the complete pinned Git tree")
    entries = [e for e in tree["tree"] if e["type"] == "blob" and selected(e["path"])]

    def obtain(entry):
        relative = entry["path"]
        local = checked_path(source, relative)
        payload = local.read_bytes() if local.is_file() else b""
        if blob_hash(payload) != entry["sha"]:
            if not fetch:
                raise ValueError(f"Missing or corrupt pinned file: {relative}")
            error = None
            for attempt in range(4):
                try:
                    url = f"https://raw.githubusercontent.com/nearaura/OnmyojiAutoScript/{COMMIT}/{relative}"
                    request = Request(url, headers={"User-Agent": "VisionFlow-pinned-import"})
                    with urlopen(request, timeout=25) as response:
                        payload = response.read()
                    if blob_hash(payload) != entry["sha"]:
                        raise ValueError(f"Downloaded Git hash mismatch: {relative}")
                    local.parent.mkdir(parents=True, exist_ok=True)
                    local.write_bytes(payload)
                    break
                except Exception as exc:
                    error = exc
                    time.sleep(min(attempt + 1, 3))
            else:
                raise ValueError(f"Could not fetch {relative}: {error}")
        return relative, payload, {
            "git_blob": entry["sha"], "sha256": hashlib.sha256(payload).hexdigest(),
        }

    payloads, hashes, failures = {}, {}, []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(obtain, entry): entry["path"] for entry in entries}
        for future in as_completed(futures):
            try:
                relative, payload, digest = future.result()
                payloads[relative], hashes[relative] = payload, digest
            except Exception as exc:
                failures.append(str(exc))
    if failures:
        raise ValueError("Runtime import aborted before writing output:\n" + "\n".join(failures))
    for relative, payload in sorted(payloads.items()):
        target = checked_path(output / "runtime", relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    manifest = {
        "schema": 1, "repository": REPOSITORY, "commit": COMMIT,
        "license": "GPL-3.0-only", "files": dict(sorted(hashes.items())),
        "execution": "Original task logic with VisionFlow device/config/lifecycle adapters",
    }
    (output / "runtime-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--tree", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("onmyoji_pack"))
    parser.add_argument("--fetch-missing", action="store_true")
    args = parser.parse_args()
    result = import_runtime(args.source.resolve(), args.tree, args.output.resolve(),
                            fetch=args.fetch_missing)
    print(f"Imported {len(result['files'])} verified original runtime files", flush=True)


if __name__ == "__main__":
    main()
