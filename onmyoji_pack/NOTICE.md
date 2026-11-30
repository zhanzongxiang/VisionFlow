# OAS Task Pack

Source: https://github.com/nearaura/OnmyojiAutoScript

Pinned commit: `f1ba2a5c504876b200a8bf4416a94c5631a870bb`.

The unmodified files under `upstream/` and `runtime/`, including original author notices
(`runhey` and other upstream contributors), are distributed under the upstream
GNU GPL version 3 license. See `COPYING` and `upstream/LICENSE`.
`manifest.json` records the original 63-file bounded adaptation pack.
`runtime-manifest.json` records all 2,728 files in the complete task runtime,
with both pinned Git blobs and SHA-256 values. Reproduce these selections with
`tools/import_oas_pack.py` and `tools/import_oas_runtime.py`.

VisionFlow's `onmyoji_*.py` adapters and their tests are modifications/adaptations
of the selected task behavior and are provided under GPL-3.0 as well.
Modifications dated 2026-11-14: bounded navigation and reward verification,
full original task execution in an isolated CPython 3.10 worker, RapidOCR
integration, RGB/BGR conversion, raw ADB coordinate adaptation, schema editors,
immutable worker messages, cancellation and process ownership, per-account
state/history, linked-task execution, scheduling, native Qt UI, portable worker
discovery and checks performed by the formal Windows executable.

Full mode imports and executes original task/navigation/battle/recognition code
from a disposable copy of `runtime/`. VisionFlow supplies device, configuration,
logger and OCR boundaries. The original GUI/server/device hosts do not run.
The older bounded mode uses selected original PNGs and adapted task logic.
Original files stay unmodified; the DailyTrifles summon-rule alias and stricter
reward handling are applied by the separate adapter.

## External Extensions

`dependencies/` contains the exact unpacked contents of these PyPI wheels:

- `oashya==0.0.7`, wheel SHA-256
  `8ec58533ce3194db36e2eeebe05aae02b322af63a76fec2cd6351da319e7e235`.
  Includes an FP32 ONNX model and a Windows x64 CPython 3.10 tracker extension.
  The wheel METADATA declares MIT through its license classifier; it contains
  no separate MIT license file. That declaration does not establish additional
  model training-data provenance.
- `oas-checkin-biggod==0.0.1`, wheel SHA-256
  `294209b934395e23aa0a7678740305a586dd2b2b2fe07ae163780b51a586f699`.
  METADATA declares MIT. Includes Android Frida-server 17.6.2 and Windows ADB
  tools, whose bundled `platform_tools/NOTICE.txt` is preserved.

The original wheel METADATA, WHEEL and RECORD files remain alongside their
packages. `dependencies-manifest.json` records all 23 files and their hashes.
License declarations for wrapper packages do not replace component notices
for bundled third-party binaries.

```powershell
.\.venv\Scripts\python.exe -m pip download --no-deps `
  --dest artifacts/downloads/build-onmyoji-dependencies oashya==0.0.7 oas-checkin-biggod==0.0.1
.\.venv\Scripts\python.exe tools/import_oas_dependencies.py artifacts/downloads/build-onmyoji-dependencies
.\.venv\Scripts\python.exe tools/setup_onmyoji_worker.py
```

The environment installer uses `requirements-onmyoji-worker.lock` with hashes.
The extension importer rejects wheels whose bytes differ from the above.
No account operation, notification delivery, Frida/ADB operation or game input
is performed by these import or installation commands; the final check only
imports and constructs task entries without a device.

This notice does not change the license of unrelated preexisting VisionFlow
files. Distributing a combined derived application requires corresponding
source and compliance with GPL sections 5 and 6; process isolation alone does
not remove these obligations. Include this directory, adapted source, build
specification and dependency instructions in any corresponding source release.
