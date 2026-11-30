# Windows 打包与产物目录

打包入口是 `tools/package_windows.ps1`，从当前源码构建，无需先提交 Git。需要现有 `.venv` 中安装 PyInstaller、应用依赖，以及 `uv` 和已配置的独立 Windows x64 CPython 3.10 任务环境。

```powershell
.\tools\organize_artifacts.ps1
.\tools\package_windows.ps1 -ReleaseName VisionFlow-20261114-onmyoji-windows-x64
```

产物目录统一使用项目根目录下的 `artifacts/`，已被 Git 忽略：

| 目录 | 内容 |
| --- | --- |
| `releases/<版本>/` | 可运行应用目录，入口是 `VisionFlow.exe` |
| `packages/` | 完整便携 ZIP，分发时使用此文件 |
| `build/<版本>/` | PyInstaller 构建缓存、中间文件和分析结果 |
| `checks/<版本>/` | 安装日志、54 个入口检查、源码自检、正式 EXE 自检和窗口启动结果 |
| `environments/` | 当前工作区的开发任务环境；不作为分发运行时 |
| `downloads/` | 固定版本的依赖 wheel 缓存 |
| `archive/releases/` | 历次应用，保留原目录名和目录内文件 |
| `archive/checks/` | 旧验证程序及其附属文件 |
| `archive/build/` | 旧构建缓存和验证截图 |
| `archive/research/` | 原始上游调研快照和 Git 树 |
| `archive/diagnostics/` | 根目录原有日志、注册表备份和界面检查截图 |

`organization-<时间>.json` 逐项记录原路径与新路径。整理脚本仅处理根目录的旧产物，验证源、目标在工作区内，拒绝移动 Git 跟踪的源码和覆盖已有归档，不删除历史版本。新构建直接写入分类目录，同名版本存在时会拒绝覆盖。

便携目录包含：

```text
VisionFlow.exe
runtime/onmyoji/python.exe
runtime/onmyoji/Lib/...
source/VisionFlow-source.zip
licenses/
README.txt
ONMYOJI.md
package-manifest.json
```

独立运行环境从本机已验证的基础 CPython 复制，并在复制后的目录中安装 `requirements-onmyoji-worker.lock` 的带哈希依赖。没有直接分发引用本机基础 Python 路径的虚拟环境。EXE 自动发现旁边的 `runtime/onmyoji/python.exe`；整个目录可以一起移动，不能只复制 EXE。解压目录中的 `source` 是包含对应源码的归档，与外部源码工作区分开。

冻结包内的工作进程源码独立放在 `onmyoji_worker_sources`，防止任务环境从主程序目录导入 CPython 3.11 扩展。独立解释器启动时清理从冻结父进程继承的 DLL 搜索目录与主程序 PATH 条目，主程序自身的 DLL 环境保持不变。

构建脚本先运行源码自检，再通过同一个正式 EXE 的 `--visionflow-package-check <报告>` 检查 Qt、图片、图色、OCR、全部任务包哈希、便携 Python 的基础路径、54 个无输入入口和真实工作进程 IPC。另有主窗口启动与正常关闭检查。这些检查使用合成图片，不连接游戏。

解压分发包并在新路径下复测：

```powershell
.\tools\check_portable_package.ps1 `
  -Package artifacts/packages/VisionFlow-20261114-onmyoji-windows-x64-portable.zip `
  -OutputDirectory 'artifacts/checks/便携包迁移测试 20261114'
```

该检查核对解压后的全部文件哈希，将 `PATH` 限制到 Windows 系统目录并清除 Python 路径覆盖，再运行正式 EXE 自检与主窗口启动检查。使用与工作区不同的目录，验证便携环境路径自动发现。

`package-manifest.json` 记录应用、解释器、依赖、许可证及源码归档的 SHA-256；`artifacts/SHA256SUMS-<版本>.txt` 记录 EXE 和分发 ZIP 的哈希。发布便携 ZIP 时，保留其中的源码、许可证和任务来源说明。新电脑的系统依赖和真实游戏仍需实机验证。
