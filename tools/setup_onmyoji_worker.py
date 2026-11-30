"""Install the isolated Windows CPython 3.10 environment for all OAS tasks."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    directory = (args.directory or root / ".venv-onmyoji").resolve()
    executable = directory / "Scripts" / "python.exe"
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv is required to install the isolated CPython 3.10 worker")
    if not executable.is_file():
        subprocess.run([uv, "venv", "--python", "3.10", str(directory)], check=True)
    subprocess.run([uv, "pip", "install", "--python", str(executable),
                    "--require-hashes",
                    "-r", str(root / "requirements-onmyoji-worker.lock")], check=True)
    subprocess.run([str(executable), str(root / "tools/check_onmyoji_runtime.py")],
                    check=True, cwd=root)
    print(f"Worker ready: {executable}")


if __name__ == "__main__":
    main()
