# 阴阳师任务迁移调研

调研日期：2026-11-14。目标是将 OAS 已有游戏流程接入 VisionFlow，保留当前的窗口任务、图色工具、采集和标注功能。

最初的交付是源码核对、可重复运行的静态清单工具和迁移设计。`inventory.json` 保留调研时的历史基线，其中所有任务的 `migration_status` 均为 `not_started`，不随实现改写。现已接入 52 个菜单任务及两个辅助入口，完整实现见 [使用与验证说明](implementation.md)、[迁移进度](progress.json) 和 [54 个入口检查记录](runtime-check.json)。下文设计与批次表保留调研背景；当前通过适配独立运行进程复用原始任务。这些状态仍不代表实机兼容性已确认。

## 源码基线

```text
仓库：https://github.com/nearaura/OnmyojiAutoScript
默认分支：dev
核对提交：f1ba2a5c504876b200a8bf4416a94c5631a870bb
许可证：仓库根目录 LICENSE，GNU GPL version 3
```

迁移应固定到上述提交，不在打包时自动追随分支。后续更新需要对任务入口、规则、素材、配置和依赖重新生成差异。

功能统计以 `module/config/config_menu.py`、`module/config/config_model.py` 和实际 `tasks/*/script_task.py` 交叉核对。`module/config/argument/task.yaml` 仍含其他游戏的旧内容，不能据此建立阴阳师任务清单。

## 全量范围

配置模型中有 56 个任务/设置组：53 个游戏任务配置，另外 3 个是 `Script`、`Restart`、`GlobalGame`。其中界面列出 52 个游戏任务；`OrochiMoans` 是未出现在菜单、也没有独立 `script_task.py` 的配置项，不能作为第 53 个已实现的独立流程。

下表按上游菜单分组，名称保留源码 ID，便于精确找到目录；每个任务的上游名称、配置位置、入口、文件数量和静态依赖见 [机器清单](inventory.json)。上游未提供中文翻译的名称保留 ID。

| 菜单 | 数量 | 任务 ID |
| --- | ---: | --- |
| 日常 | 13 | `DailyTrifles`、`AreaBoss`、`GoldYoukai`、`ExperienceYoukai`、`Nian`、`TalismanPass`、`DemonEncounter`、`Pets`、`SoulsTidy`、`Delegation`、`WantedQuests`、`Tako`、`AutoCheckinBigGod` |
| 御魂 | 6 | `Orochi`、`Sougenbi`、`FallenSun`、`EternitySea`、`SixRealms`、`OtherWorldTwilight` |
| 刷本等 | 8 | `BondlingFairyland`、`EvoZone`、`GoryouRealm`、`Exploration`、`Hyakkiyakou`、`HeroTest`、`FindJade`、`MemoryScrolls` |
| 阴阳寮 | 11 | `KekkaiUtilize`、`KekkaiActivation`、`RealmRaid`、`RyouToppa`、`Dokan`、`CollectiveMissions`、`Hunt`、`AbyssShadows`、`GuildBanquet`、`DemonRetreat`、`GuildActivityMonitor` |
| 每周 | 6 | `TrueOrochi`、`RichMan`、`Secret`、`WeeklyTrifles`、`MysteryShop`、`Duel` |
| 活动 | 8 | `ActivityShikigami`、`MetaDemon`、`FrogBoss`、`FloatParade`、`Quiz`、`KittyShop`、`DyeTrials`、`BudokaiTournament` |

基础范围还包括 `Restart`、没有注册为普通配置组的 `GotoMain`，以及所有被这些入口调用的公共组件和跨任务流程。不能只复制 52 个入口文件。

“全量”指迁移这个固定提交实际实现的能力，不代表覆盖阴阳师的全部玩法、全部活动历史版本、所有皮肤或未来版本。

## 已核对的能力边界

以下是代码行为，不应在迁移时扩大为产品承诺：

| 位置 | 实际行为 | 迁移处理 |
| --- | --- | --- |
| `tasks/OrochiMoans/` | 没有独立执行脚本；悲鸣已由 `Orochi.config.Layer.ELEVEN` 表示 | 保留兼容记录，使用 `Orochi` 的层数选项；不额外显示为独立可运行任务 |
| `tasks/Exploration/script_task.py` | `ScriptTask` 继承 `solo.ScriptTask`，本文件没有自己的 `run` | 跟踪继承链，带上 `base.py`、`solo.py` 和相应依赖；不能把 `pass` 误判为空实现 |
| `tasks/SixRealms/script_task.py` | 主流程调用 `run_moon_sea()` | 按月之海实现验收，其他六道路线单列后续开发 |
| `tasks/Pets/script_task.py` | 投喂可执行，玩耍调用被注释 | 首版只暴露实际接通的投喂能力 |
| `tasks/DailyTrifles/script_task.py` | `guild_wish` 分支是 `pass` | 不把寮祈愿显示成已经迁移完成 |
| `tasks/Hyakkiyakou/script_task.py` | 使用外部 `oashya.Tracker`；代码仅允许 ONNX Runtime / FP32 | 单独核对该包及模型来源、许可和推理效果，检测器不能直接替换成任意 YOLO 模型 |
| `tasks/Hyakkiyakou/slave/hya_device.py` | 快速截图/点击直接走专用设备方法 | 截获这些专用入口，不能只包装 `Device.click()` |
| `tasks/AutoCheckinBigGod/script_task.py` | 使用 `oas-checkin-biggod`、ADB、Root/Frida 和网络请求 | 作为独立能力评估；它不属于纯截图识别流程，不能通过视觉适配器直接获得等价实现 |
| `tasks/FindJade/script_task.py` | 切换账号，并动态加载、扩展 `WantedQuests` | 显式记录账号和动态任务依赖，不能只靠普通 import 扫描判断完整性 |
| `tasks/base_task.py::ui_get_reward()` | 等待超时后同样返回 `True`，奖励动画内还有独立循环 | 迁移时区分成功、无奖励、超时，并检查最终画面；不能原样视为领取成功 |
| 活动任务 | 绑定该提交的活动入口和素材 | 需要对应活动画面才能验证；过期活动记录为等待验证，不能用导入成功代替完成 |

## 需要迁移的公共代码

| 范围 | 上游位置 | 作用 |
| --- | --- | --- |
| 任务基类 | `tasks/base_task.py` | 出现判断、点击、等待、奖励处理、运行次数、结束和下次执行 |
| 页面导航 | `tasks/GameUi/` | 庭院、探索、商店等页面识别、路径规划、跳转与异常弹窗 |
| 战斗 | `tasks/Component/GeneralBattle/` | 准备、战斗中、结算、失败退出、绿标和预设阵容 |
| 其他组件 | `tasks/Component/` | 换御魂、组队邀请、房间、加成、换阴阳师、皮肤、切账号、购买等 |
| 识别原语 | `module/atom/`、`module/ocr/` | 图像、掩码、多尺度、SIFT、OCR、列表、滑动、长按、动画稳定判断 |
| 全局素材 | `tasks/GlobalGame/`、各任务目录 | JSON 规则、PNG、皮肤变体、点击区域和文字区域 |
| 配置与调度 | `module/config/`、`tasks/Component/config_*`、`tasks/Script/` | 参数校验、持久化、优先级、服务器刷新、成功/失败间隔、下次运行 |
| 设备接口 | `module/device/` | 截图、点击、滑动、按键、应用启停、实例绑定和恢复；需要适配而不是整体替换 VisionFlow |

这个仓库主要通过图像规则、OCR、页面状态和任务逻辑完成自动化。移植这些流程本身不要求先训练一个通用 AI。现有采集图片可以先用于页面识别和模板验证；复杂目标检测另行训练或评估现有模型。

## 接入设计

建议新增独立的阴阳师任务包及运行进程，VisionFlow 继续管理界面、选定窗口、任务互斥、停止和日志。一个目标窗口同一时间只允许一个任务控制。

```text
VisionFlow 界面 / 窗口任务
        |
        +-- 任务目录、配置、调度、日志、运行状态
        |
        +-- 阴阳师工作进程
                |
                +-- 固定版本的任务 + 公共导航/战斗 + 规则/素材
                |
                +-- 设备适配：截图 / 点击 / 滑动 / 长按 / 按键
                +-- 配置适配：任务参数 / next_run / task_call / 持久化
                +-- 生命周期：取消 / 时限 / 异常 / 退出
```

独立进程用于解决 Python 依赖、`module`/`tasks` 导入路径、全局缓存、工作目录及异常退出的冲突，并提供停止兜底。它不是自动解除 GPL 义务的许可边界。

第一步先打通 MuMu/ADB 的一个明确绑定实例；PC 原生客户端另做设备能力验证。上游已有 PC 客户端实现，但不能由此推断 VisionFlow 当前的窗口消息路径对其完全兼容。

### 截图和坐标

上游 `module/device/screenshot.py:206` 要求 1280×720；`module/device/desktop_device.py` 也会调整客户区以对齐此基准。`RuleImage.load_image()` 和 Windows 截图路径使用 RGB，而 VisionFlow 的 OpenCV 截图是 BGR。

VisionFlow 当前的 `app.py::_capture_emulator_frame()` 会把安卓原图适配到窗口尺寸，再由 `_adb_input_point()` 映射回安卓坐标。OAS 任务适配器应尽量保留 1280×720 的安卓原图和已有识别素材，避免先缩小到窗口、再放大回来损失细节。

每帧应包含原始尺寸、内容区域、时间、帧标识和映射版本。任务内部只使用一个明确的 1280×720 坐标空间；输入边界只映射一次到实际设备坐标。PC 窗口、DPI、黑边、裁剪和子窗口偏移在适配器处理。

已有 `visual_rules.py::ResolutionMapping` 可复用，但不能同时叠加上游窗口缩放和本项目 ADB 逆映射。窗口改变尺寸后必须使旧帧对应的待点击目标失效。

### 识别和只读模式

上游 `BaseTask.screenshot()` 会调用 `_burst()`，后者可能点击接受、拒绝或忽略好友邀请。因此只读预览应直接采集设备画面，然后调用纯识别接口，不能调用整个任务的截图方法。

先保留上游规则的 ROI、阈值、匹配算法、OCR 模式和点击语义，逐个验证等价性。当前 VisionFlow 的简单模板匹配或 OCR 文字包含判断不能直接替换上游的掩码/SIFT、计数、时长、文字区域、列表滑动和动画规则。

回放环境用预先确定的画面序列及动作记录检查流程，遇到缺帧或画面不匹配立即停止。简单把 click 改为空函数再运行原任务，会使等待画面变化的循环无法结束，不构成有效预演。

### 停止和异常

上游有大量循环和普通 `sleep`，其 `BaseTask.limit_time` 注释也明确是软限制。设备截图、输入、等待、子进程和网络调用均需传递取消信号和时限。工作进程退出前释放仍按下的输入；超时兜底只处理本任务拥有的进程。

`script.py::run()` 将 `TaskEnd` 视为正常任务结束，部分异常会安排 `Restart`，另有 `exit(1)`。需要转换为 VisionFlow 能显示的完成、等待、取消、失败、需人工处理等结果，而不是让上游退出整个界面进程。

`TaskEnd` 本身不充分说明领取成功；需要结合任务记录、后置画面和下一次运行时间判断。

### 配置和调度

为每个任务保留原参数及其校验范围，任务耗材、次数、阵容、层数等在运行前可见。`task_call` 的跨任务请求由统一调度器处理。持续任务按运行窗口执行，不强行按一次性签到任务处理。

迁移成功/失败重试、服务器刷新时间、周任务时间和手动触发语义；避免再嵌入一套相互竞争的调度器。跨天保存 `next_run`，重启应用后不能重复领取或重复消耗次数。

上游配置模型使用 Pydantic v2，文件路径依赖工作目录。工作进程应有独立配置目录和资源根目录，不在主界面中调用 `os.chdir()`。

## 实施顺序

下列批次覆盖 52 个菜单任务；批次顺序表示依赖和验证难度，不表示已经完成。

| 批次 | 范围 | 完成条件 |
| --- | --- | --- |
| 0 | 许可证方案、来源锁定、任务目录、设备/配置适配器、停止机制 | 固定源码/依赖；界面能启动和停止空工作进程；只读采集无输入 |
| 1 | `Pets`、`DailyTrifles`、`TalismanPass`，共 3 项 | 从庭院进入、处理、识别完成、返回；已完成日常可跳过；可取消 |
| 2 | 其他 9 个普通日常 + 6 个每周任务，共 15 项 | 保留全部已实现选项；验证时间、次数、购买/整理等参数；故障有明确结果 |
| 3 | 6 个御魂任务 + 除 `Hyakkiyakou`/`FindJade` 外的 6 个刷本任务，共 12 项 | 通用战斗、阵容、加成、体力/门票不足、失败和次数停止可验证 |
| 4 | 11 个阴阳寮任务 | 队伍/邀请、结界、活动时间、多人页面和实例互斥可验证 |
| 5 | 8 个活动任务 | 对应活动和当前页面可用；缺少活动画面的项目保留等待验证状态 |
| 6 | `Hyakkiyakou`、`FindJade`、`AutoCheckinBigGod`，共 3 项 | 专用模型/快速输入、切账号/动态依赖、外部 APP 能力分别通过评估和验证 |

`Restart`、`GotoMain`、公共导航和战斗组件随相应批次提供。`OrochiMoans` 单列为兼容性处理，不虚增完成数量。每个任务内部的已实现子功能同样需要验收，不能只验证默认配置。

## 验证标准

每个任务分别记录以下状态，禁止用“已显示在菜单”替代“可用”：

1. 来源已登记：入口、配置、公共依赖和素材完整。
2. 适配已完成：识别、输入、调度和生命周期接通。
3. 离线已验证：代表画面、未知页面、遮挡、无奖励、重复运行、异常和停止通过回放。
4. 实机已验证：在记录过的游戏版本、客户端/模拟器、皮肤、分辨率和账号设置下完成实际流程。

每次验证记录截图、识别分数、状态变化、动作、取消/超时结果和最终后置画面。购买、御魂整理等可能改变游戏资源的选项，测试配置和实际效果需要明确记录。

已有阴阳师采集批次可用于第 3 类验证；静态截图不能证明点击后转场、战斗或最终到账已经成功。新增任务时应补采对应页面和结果画面。

## 依赖与发布

上游直接依赖中固定了 NumPy 1.24.3、OpenCV 4.7.0.72，并使用 `ppocr-onnx`、ADB/uiautomator、Pydantic、RPC、通知等；VisionFlow 当前要求 NumPy >=1.26、OpenCV >=4.9，并使用 RapidOCR。不要把两份 requirements 直接合并到当前环境。

建议先在独立运行环境锁定最小依赖，再决定是否兼容新版本；GUI/Web/RPC/模拟器管理中未使用的部分可在验证依赖后裁剪。`oashya`、`oas-checkin-biggod` 及模型等外部资源需要另行核对版本、可获取性和许可，不能假设根仓库已包含。

直接复制或改编 GPL-3.0 代码并发布派生应用，需要按许可证处理对应源码、构建所需内容、版权声明、修改说明和许可证分发，重点核对 LICENSE 第 5、6 节。独立进程部署不自动免除这些义务。若现有项目的授权目标与此不兼容，应先取得适当授权或确定另一种实现方案。

调研基线没有执行代码。当前已导入并校验 2728 个原始运行文件和 23 个外部扩展文件，完整模式在隔离进程执行原始任务。来源与修改说明见 `onmyoji_pack/NOTICE.md`、`runtime-manifest.json` 和 `dependencies-manifest.json`；保留 GPL 全文与原作者声明。原有简化适配的 63 文件清单仍在 `manifest.json`。应用构建与产物目录见 [打包说明](../packaging.md)，没有发布到仓库。

## 复现清单

工具仅使用 Python 标准库，不导入上游模块、不安装其依赖，也不执行任务。它用 Git blob SHA-1 对照递归 Git 树校验本地文件，再通过 AST 分析注册项、菜单、入口和本地 import 可达关系。

本次按 `--runtime-source-only` 范围生成清单：456 个运行相关 Python 文件及 5 个注册/许可/依赖元数据文件全部通过哈希核对。整仓快照有 3066/3189 个文件通过核对；网络下载未完成的 92 个 PNG、19 个规则 JSON、12 个上游测试源码逐项记录在清单中，不能把此目录当成完整可运行的素材包。任务素材总数来自完整 Git 树，不表示所有素材已下载或已验证识别效果。

```powershell
.\.venv\Scripts\python.exe tools\audit_oas.py `
  artifacts\archive\research\build-oas-audit-20261114\OnmyojiAutoScript-f1ba2a5c504876b200a8bf4416a94c5631a870bb `
  --tree artifacts\archive\research\build-oas-audit-20261114\tree.json `
  --commit f1ba2a5c504876b200a8bf4416a94c5631a870bb `
  --runtime-source-only `
  --output docs\onmyoji-migration\inventory.json
```

快照和 API 响应整理到被 Git 忽略的 `artifacts/archive/research/build-oas-audit-20261114`；清单只记录代码事实，不包含私人游戏截图或账号数据。另附 [验证记录](verification.md)。

不带 `--runtime-source-only` 时，工具要求整仓所有受跟踪文件的哈希通过；调研时不完整素材快照会被拒绝，且不会生成成功清单。后续通过 `tools/import_oas_runtime.py --fetch-missing` 补齐并逐文件校验当前所选的 2728 个运行文件，未把历史清单改写成整仓已完整。固定 Git 树本身缺少的 31 个图片路径另有分类，见当前运行检查记录。

静态 import 可达关系包含条件导入和测试入口导入，不等于实际执行路径；动态加载、运行时修改、外部包和素材路径还需要人工核对。清单中的 `entry_present` 只表示找到了任务入口类，`entry_run_declaration` 用来区分本文件声明和继承入口，不代表已验证运行。
