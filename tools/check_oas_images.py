"""Check captured images against the pinned OAS rules without device access."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from onmyoji_runtime import RuleBook, Snapshot, normalize_frame, read_image


def check_images(directory):
    rules = RuleBook()
    counts, errors, rows = Counter(), [], []
    paths = sorted(path for path in Path(directory).iterdir()
                   if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"} and path.is_file())
    for number, path in enumerate(paths, 1):
        try:
            frame, mapping = normalize_frame(read_image(path))
            found = rules.observe(Snapshot(frame, number, mapping.frame_size, 0))
            counts.update(found.keys() if found else ["未知画面"])
            rows.append({"image": path.name, "pages": found})
        except Exception as exc:
            errors.append({"image": path.name, "error": str(exc)})
    return {
        "source_commit": rules.manifest["commit"], "fingerprint": rules.fingerprint,
        "images": len(paths), "counts": dict(counts), "errors": errors, "results": rows,
        "validation": "Read-only still-image check; does not validate action transitions or reward receipt.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = check_images(args.images)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"},
                     ensure_ascii=True, indent=2))
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
