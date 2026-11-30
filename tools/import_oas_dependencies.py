"""Import the two pinned OAS extension wheels without executing their code."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


WHEELS = {
    "oashya-0.0.7-py3-none-any.whl":
        "8ec58533ce3194db36e2eeebe05aae02b322af63a76fec2cd6351da319e7e235",
    "oas_checkin_biggod-0.0.1-py3-none-any.whl":
        "294209b934395e23aa0a7678740305a586dd2b2b2fe07ae163780b51a586f699",
}


def import_dependencies(directory, output):
    entries = []
    payloads = {}
    for name, expected in WHEELS.items():
        wheel = directory / name
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        if digest != expected:
            raise ValueError(f"Pinned wheel hash mismatch: {name}")
        with ZipFile(wheel) as archive:
            for relative in archive.namelist():
                path = PurePosixPath(relative)
                if path.is_absolute() or ".." in path.parts:
                    raise ValueError("Unsafe archive path")
                if relative.endswith("/"):
                    continue
                payloads[relative] = archive.read(relative)
        entries.append({"wheel": name, "sha256": expected,
                        "source": f"https://pypi.org/project/{name.split('-')[0].replace('_', '-')}/",
                        "license_metadata": "MIT", "binary_abi": "CPython 3.10 Windows x64"
                        if name.startswith("oashya") else "Android x86_64 / Windows tools"})
    for relative, data in payloads.items():
        path = output / "dependencies" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    manifest = {"schema": 1, "wheels": entries,
                "files": {name: hashlib.sha256(data).hexdigest()
                          for name, data in sorted(payloads.items())}}
    (output / "dependencies-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, default=Path("onmyoji_pack"))
    args = parser.parse_args()
    result = import_dependencies(args.directory, args.output)
    print(f"Imported {len(result['files'])} verified dependency files")


if __name__ == "__main__":
    main()
