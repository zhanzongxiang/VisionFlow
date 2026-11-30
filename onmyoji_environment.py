# SPDX-License-Identifier: GPL-3.0-only
"""Resolve the isolated CPython 3.10 task worker and its resource directory."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def resource_root():
    override = os.environ.get("VISIONFLOW_RESOURCE_ROOT")
    return Path(override) if override else Path(
        getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def worker_source_root():
    root = resource_root()
    bundled = root / "onmyoji_worker_sources"
    return bundled if bundled.is_dir() else root


def prepare_worker_process():
    if sys.platform != "win32" or getattr(sys, "frozen", False) or not os.environ.get("VISIONFLOW_RESOURCE_ROOT"):
        return
    # Undo the frozen parent's DLL search path in this interpreter only.
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetDllDirectoryW.argtypes = [wintypes.LPCWSTR]
    kernel.SetDllDirectoryW.restype = wintypes.BOOL
    if not kernel.SetDllDirectoryW(None):
        raise ctypes.WinError(ctypes.get_last_error())
    host_root = resource_root().resolve()
    os.environ["PATH"] = os.pathsep.join(
        entry for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not Path(entry.strip('"')).resolve().is_relative_to(host_root))


def worker_python():
    override = os.environ.get("VISIONFLOW_ONMYOJI_PYTHON")
    candidates = [Path(override)] if override else []
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    candidates += [base / "runtime" / "onmyoji" / "python.exe",
                   base / ".venv-onmyoji" / "Scripts" / "python.exe",
                   base / "artifacts" / "environments" / "onmyoji-python310" / "Scripts" / "python.exe",
                   base / "build-onmyoji-python310" / "Scripts" / "python.exe",
                   base / "onmyoji-worker" / "Scripts" / "python.exe"]
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise RuntimeError("完整任务环境尚未安装；请运行 tools/setup_onmyoji_worker.py")


def full_worker_command(directory):
    return [str(worker_python()), str(worker_source_root() / "onmyoji_worker.py"),
            "--job", str(directory)]
