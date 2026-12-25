# ShizukuWizard：AI 滚动交接文档

> **这是后续 AI 接手时第一份应该读的文件。**  
> 最后更新：2026-12-25 14:43（北京时间，UTC+8）  
> 更新人：Antigravity  
> 当前阶段：**已正式发布至 GitHub（`https://github.com/AkitsukiAya/ShizukuWizard`）并迭代至独立单文件 Release `ShizukuWizard-v0.1.9.exe`！全项目深度排查与加固已完成：(1) 公开仓补齐 `resource/base/pipeline/selftest_ocr.json` 与 `scripts/setup_tools.ps1`、修复 GitHub Actions 对 `--windowed` EXE 的冒烟测试、移除旧 C# 外壳脚本；(2) 动态无线端口自动同步至启动命令与 `devices.json`、CLI 补齐 USB 单设备兜底、多实例并发按设备 ID 隔离实时预览/日志/进度/息屏恢复状态；(3) 阅读静止 25 秒提前 OCR 探针恢复跨天/网络弹窗、`work/runs/` 自动轮转完整保留最近 20 次运行目录（不删除内部任何文件，超出 20 次清理最旧目录）、`OcrEngine` 线程安全复用单实例、`EventCatalog` 按 `episodeNo` 排序对齐、`atexit` 清理、左侧列表指纹跳过 `開催中` 防右侧动态背景干扰；(4) 修复三语文案笔误与日/英控制台摘要前缀、同型号设备重名自动防覆盖、安全退出立即释放占用锁、低电量阈值持久化、日志/摘要上限与界面展示 `v0.1.9` 版本号。全量 187 项单元测试、`ruff` 与开源卫生检查全通过。每次 Release 均按版本号独立保存至 `C:\Users\NagasakiSoyo\Documents\agy\pjsk\Release\ShizukuWizard-v*.exe`（不覆盖旧版）。**

## 0. 接班先看这十行

- 项目目录：`C:\Users\NagasakiSoyo\Documents\agy\pjsk\pjsk-story-auto`（独立 GitHub 发布脱敏副本位于 `C:\Users\NagasakiSoyo\Documents\agy\pjsk\ShizukuWizard`；原 `pjsk-deepseek` 严禁改动）。
- 桌面端入口：GitHub Releases 直接提供全内置单文件 **`ShizukuWizard.exe`**（由 `python scripts/build_release.py` 使用 PyInstaller `--onefile --windowed` 打包生成，内置 ADB + PP-OCRv6 small + 字体 + 三语语言包，双击即用，所有 `.bat` 已彻底删除）；开发者源码启动可用 `python -m shizuku_wizard gui`。
- **两条硬红线（用户明确要求）**：
  1. **严禁在桌面端塞任何网页/浏览器内核**（无 `QtWebEngine`/WebView2/Chromium/`pywebview`，`test_gui_no_webview_imports` 已做 AST 守卫）；
  2. **所有 UI 文案必须外置到独立本地化文件** `src/shizuku_wizard/locales/zh_CN.json`，由 `src/shizuku_wizard/i18n.py` 读取（`test_all_gui_i18n_keys_exist_in_zh_cn_catalog` 守卫零漏配）。
- 桌面端核心模块（`src/shizuku_wizard/gui/`）：
  - `app.py`：无边框单层沉浸式窗口（`FramelessWindowHint` + Windows 11 DWM 原生圆角/细边框 + `startSystemMove`/`startSystemResize` + `SetCurrentProcessExplicitAppUserModelID` 任务栏品牌图标），启动自动用 `QFontDatabase.addApplicationFont()` 加载内置 `gui/assets/fonts/SarasaGothicSC-{Regular,Bold}.ttf`；拦截主界面右上角关闭统一走安全退出弹窗 → 再见页。
  - `icons.py` & `assets/icons/*.svg`：20 个 Google 官方 `Material Symbols Rounded` 离线矢量 SVG（含 `language.svg`，`QSvgRenderer` 2x HiDPI 渲染）。
  - `widgets/m3_controls.py`：纯 `QPainter` 自绘控件（`M3Switch`、`BatteryRingWidget`、`StatusIconWidget`、`M3ProgressBar` 60fps 缓动、`SafeExitButton`、`_OutlinePillButton`、`PhonePreviewWidget` 按真机比例黑框横屏预览 + 竖屏横转 + Pillow 真高斯模糊 + 双层厚黑晕文字、`AlertStackWidget` 右上角独立滑入/淡出动画悬浮告警栈）。
  - `wizard_view.py` / `main_view.py` / `dialogs.py` / `goodbye_view.py`：3 步引导向导（3 列对称顶栏步骤胶囊绝对居中 + 右上角语言切换弹窗 + 进入主界面后台线程锁定息屏与左侧加载动画）、控制台/设备管理/实时日志/系统偏好设置（含 Bark 总开关 + 点击明文/小圆点输入框 + 界面语言切换卡片 + 3 秒实时电量温度轮询 + 1.2 秒实时预览刷新 + ≥42°C 高温告警不中断任务 + 本地告警演示开关 + 每次进入主界面自动切回控制台）。
- 后端与阅读器新增强：
  - `locales/zh_CN.json` & `i18n.py`：全程序（GUI、主要日志摘要、任务结束报告、Bark 推送、息屏保护、阅读目标、自动化报错与状态提示）文案 100% 外置，支持动态扫描 `_meta.language_name`、持久化至 `work/preferences.json` 并经 `SHIZUKU_WIZARD_LOCALE` 透传给子进程；
  - `story_runner.py` & `backend.py`：原子覆盖写入 `work/latest_preview.jpg` + `latest_preview.json` 实现导航与剧情阅读全程实时预览；
  - `story_runner.py` & `screen_layout.py`：新增「お知らせ」公告弹窗关闭、连续阅读 3 按钮跳过确认框（精准点击 `一覧に戻る`）、活动最后一章无连续阅读复选框自动跳过勾选、启动时章节列表/开始阅读弹窗/剧情中自动归位筛选、完整完成活动判定补齐（无未读且无 SKIP 必计入完整完成）、黄金点击坐标 `(0.380, 0.500)`（兼顾灰色转场条与避开中央奖励水晶）、红叹号防上一行卡片粉衣误判（`dx: 705..775, dy: -52..+5, >= 5%`），以及连续 2 分钟画面静止（`64×36` 灰度指纹 `MAD < 1.5`）原地报错停机；
  - `notify.py` & `cli.py`：Bark 全生命周期通知全覆盖（含启动门等待 1 分钟提醒、跨天恢复静默播报、`safety_limit`/`target_not_confirmed` 明确原因、未捕获异常兜底告警）；
  - `event_catalog.py` & `story_runner.py`：接入 Moesekai（`metadata.exmeaning.com`、`storage.pjsk.moe`、`storage.exmeaning.com`）与 Sekai-World 多镜像日服活动目录及剧情台词缓存（保存在 git-ignored `work/`）；进入章节前即刻用 OCR + 数据库校准活动名/章节名；连续阅读模式启用 `ContinuousDialogueTracker` 后台裁剪底部对话框 OCR（连续 3 句不同台词唯一锁定、歧义续读、章末/换章期自适应 `6.0s → 1.5s` 扫频、稳态 3 句后降回 `6.0s`，彻底免疫纯白/纯黑转场）；
  - `device_io.py` 与 `backend.py` 全链路补齐 `CREATE_NO_WINDOW`，彻底消除桌面端运行期间弹出黑框；旧设备原息屏时间与原亮度自动回填保存到 `work/devices.json`；`main_view.py` 取消阅读目标字号缩放动画、当前活动下方同风格展示当前章节（退出回列表自动隐藏）并修复右下角日志强制贴底滚动。
- 当前测试：**165 项全部通过**、`ruff check src tests` 零警告。
- 隐私红线不变：绝不把任何游戏截图、模板、日志、个人 IP/设备序列号或 Bark Key 提交到 GitHub；`work/` 被 `.gitignore` 排除。
- 当前没有后台任务，没有程序正在操作手机。**最后一次由程序确认游戏主页是 2026-12-18 00:58:08；用户 01:25–01:26 的首次 BAT 尝试在连接本机 ADB 服务时失败，没有到达手机截图/启动门，故当前实时画面未由程序确认，以用户手机为准，不要称“刚验证还在主页”。**
- 2026-12-18 01:10 新增 [亲自实验.bat](../亲自实验.bat)、`scripts/experiment_launcher.py`、24 项电脑端测试和说明。随后用户本人在 01:25:46 首次实际启动（选 `chapters 2`，手动输入新地址）；01:26:05 因本机 ADB 写 `%TEMP%\adb.log` 被拒而失败。助手 01:26–01:28 已复现并修复入口的 TEMP/TMP，**尚未等到用户重试**。详见 [全过程操作记录](全过程操作记录.md) §14。
- 当前活动：`ワンダーランズ×ショウタイム Memories`。已确认游戏里读过的章节：**1、2、3、4、5、6、7、20**；仍显示 `SKIP` 的最小章节是 **8**（之后还有 9～19）。
- 最新正式进度文件 `work/reading_task.json`：**已被 01:25:46 的失败启动覆盖**为目标 `chapters / count=2`，`completed_events=0`、`completed_chapters=0`、`finished=false`、`stop_reason=null`，updated_at `2026-12-18T01:25:46+08:00`。这不是读到一半或读完2章，更不是成功；上一次成功仍是 `20261218-005411` 的 chapters1 goal_reached（00:58:08）。
- 正式入口只有：`run --mode all`、`run --mode events --count N`、`run --mode chapters --count N`。**`--resume` 已被用户要求删除，不要再加回。**
- 用户亲自实验入口：双击根目录 [亲自实验.bat](../亲自实验.bat)，中文菜单选正式目标；最后输入 `Y` 才启动。运行中按 `S` 或 `Enter`（或第一次 `Ctrl+C`）请求主动停止。BAT 依赖完整项目目录及 `.venv`，不是独立 exe；详细步骤与预期见 [亲自实验指南](亲自实验指南.md)。
- 最重要的最新规则：**每次进入活动时完整盘点一次；同一活动内按清单逐章读，不在章间重扫整表。** 达到目标直接回主页，不重复确认。
- 正常阅读、正常收尾、安全上限、OCR/ADB 异常均不点游戏 `SKIP`。**唯一例外：用户主动中途停止且程序正在读这一章时，允许自动用游戏内 SKIP 结束当前章并回主页，该章不计完成。**
- 用户澄清：**颜色判断和 OCR 都可用**；真正的红线是**不得把任何游戏截图、素材或识别内容当项目素材上传 GitHub**。运行数据只在本机 `work/`，它被 `.gitignore` 排除。工作区目前也没有 `.git` 仓库。
- 当前测试：**122 项全部通过**（原 98 项 + 新启动器 24 项，01:29 回归通过）、`ruff check src tests` 与新增脚本/测试的检查、`ruff format --check` 通过；只余两条原有 Pillow `getdata` 弃用警告。`scripts/download_tools.py` 是旧下载脚本，沿用原检查范围未纳入本次 lint 整改。
- 仍未完成：用户主动停止的实际 SKIP 清理链路、events/all 的实机、未读红叹号的连续阅读、多场/空筛选、断线/锁屏等。**不要把已通过的单章试验外推成整个成品通过。** 新 BAT：电脑端退出/取消、模拟主动停止、本地 ADB 服务启动环境已验证；用户首次真机尝试在 ADB 启动处失败并已修复，**还没收到修复后的成功重试，更没验到 SKIP**。

## 1. 用户到底要什么

### 1.1 产品目标

在电脑上启动的程序通过无线 ADB 看安卓手机、操作日服《Project SEKAI》的故事界面，让程序像人一样按正常对话推进，自动读完用户指定的活动剧情量。

不是游戏外挂：只做正常截图、普通触摸、正常菜单操作；不注入游戏进程、不读改内存/封包/游戏数据，不改手机分辨率或 DPI。

### 1.2 用户最终确认的三种任务

| 目标 | 用户指令 | 何时停 | 未读红叹号是否开连续阅读 | SKIP 章是否开连续阅读 |
|---|---|---|---|---|
| a 一直读 | `--mode all` | 没有可读内容时正常结束（不是永远空转）；用户也可主动停止 | 开 | 关 |
| b 读完 N 场 | `--mode events --count N` | 确认完整读过的活动数达到 N；或在达到前无内容 | 开 | 关 |
| c 读完 N 章 | `--mode chapters --count N` | 确认正常读完的章节数达到 N；或在达到前无内容 | **关** | 关 |

- “all”是“不限数量，直到无可读”，不是字面上的无限循环。
- `events` / `chapters` 要有正整数 `--count`；`all` 不能带 count。未给目标时程序在连接手机前就报中文提示并返回 2。
- `SKIP` 表示“以前跳过这一章”，**不是让程序点 SKIP**。程序要补读它：选编号最小的可见 `SKIP`，正常逐句读。
- 读完一章才计一章：所有“已确认读完”的数字只来自程序自己的正常阅读和随后证据。用户主动叫停后被游戏 SKIP 的章不计；人工点过的 SKIP 更不计。

### 1.3 一次进入活动的最终节奏（用户明确纠正过）

1. 启动只读识别：手机必须是游戏主页。不是主页（包括息屏、竖屏、剧情中）只提示，不自动唤醒、解锁或点击。
2. 从主页正常导航：`ストーリー` → `メイン／イベントストーリー` → 右上筛选 → 选 `未読/スキップ` → `決定` → 进入排在最上面的活动。
3. **进场时完整盘点一次**：从顶到底慢速滚动，只记录游戏实际露出的行；`SKIP` 归属不明则停；不要求 1～N 连续。生成一次性的待读顺序：所有 `SKIP` 编号升序，之后未读红叹号按画面从上到下。
4. **同一活动内按这张清单逐章读**，不再整表重扫：
   - 找下一章时允许朝目标行滑动，点击前核对那一行实际还是盘点时状态；
   - 开开始弹窗后等停稳，核对该章应开的连续阅读状态，选 `ボイスなし`，开始阅读；
   - 约 0.5 秒点安全区域 `(1200,520)`，对白与宽银幕旁白都正常逐句推进；
   - 读完回章节列表，只看**返回后的当前这一帧**，目标章行可见且已变已读才加 1 章。不滚动去找，不重扫整场；目标仍待读或看不到就返回 `target_not_confirmed`，不虚报。
5. 章节数目标达到就**立即**正常收尾：章节列表按左上返回 → 活动总览 → 故事菜单 → 主页，确认主页。不为了重复确认再刷表。
6. 清单耗尽而仍需继续：退出到活动总览 → 重新筛选/进入下一场；**下一次进入**才重新完整盘点。连续阅读可能自动带过别的章，所以退出重进后比较活动标题：同一活动又出现，不算新完成一场；不同活动或筛选为空，才把上一场计完。

### 1.4 用户主动停止：唯一允许的程序内游戏 SKIP

用户原话意思：**“如果用户中途停止程序，那么这个时候就 SKIP 掉这一章回到主页面。”**

- 标准触发：第一次 `Ctrl+C`（CLI 安装 SIGINT 处理，写入 `manual_stop` 事件）或创建 `--stop-file` 指定文件。再按一次 Ctrl+C 才是强杀逃生。
- 只有当前确实还在阅读本章（普通对白或旁白）才允许用游戏内 SKIP：右上三点菜单 → 菜单里的 `スキップ` → 确认框 `スキップ` → 等回章节列表 → 正常返回主页。被跳过的章不加章节数、不加活动数，任务记 `user_stopped`、未完成。
- 若停止时已在章节列表/活动总览/菜单/主页或对话框：绝不点 SKIP，只取消弹窗或正常返回。
- 自动安全停止（`--max-taps-per-read`、`--max-minutes` 触顶）以及 OCR/ADB 错误、未知画面**不属于用户主动停止，不点游戏 SKIP**。停在哪就报告在哪。`--max-taps-per-read`/`--max-minutes` 只是安全上限。
- 实际界面依据：普通剧情右上三点实测 `(2235,63)`；菜单 SKIP `(2105,450)`；确认框 `(1372,633)`。这些在代码中仍是已校准坐标，颜色/OCR 均可用。
- 旁白帧（黑边宽银幕）没有可见三点按钮。代码在主动停止清理里加了一个**推断性补救**：先按正常安全点推进，等普通对白界面出现三点后再走 SKIP；最多 300 次或 150 秒。该路径未真机验证；如果无法完成就报告清理失败，不假称回主页。
- **这条完整“用户主动停止→自动 SKIP→主页”的实机链路还没验收。** 只有电脑端模拟测试通过。不要因为用户提过它就跳过验证。

### 1.5 最新约束与隐私红线

- **颜色和 OCR 都允许**，不必把程序强改为纯 OCR。`classify_reading_frame` 像素法、复选框粉色像素检测、红色未读叹号颜色检测均保留合法。
- **绝不能把任何 PJSK 游戏内容上传到 GitHub。** 运行截图、OCR JSON、日志只在自动程序运行时保存在本机被忽略的 `work/`；不要粘贴进源码、测试 fixture、README 图片或提交记录，不要 push/PR。
- 本工作区没有 `.git`。`.gitignore` 已排除 `work/`、`outputs/`、`profiles/`、`.venv/`、`.tools/`、`resource/`、`*.onnx`、`*.log`等；若以后建库，要先检查暂存区确实无游戏截图/日志/地址再提交。
- Clean-Room 硬红线：不读取或复用旧项目 `Documents/agy/pjsk/MaaForPJSK` 和上游 `SouthOfAsia/MaaForPJSK` 的源码、模板、JSON、截图；只依据用户自述、公开文档、本项目自己的代码与自己的设备截图。见 [CLEAN_ROOM_PROVENANCE.md](CLEAN_ROOM_PROVENANCE.md)。不要自行联网搜索或拉取这两个项目。
- 不改手机分辨率或 DPI；只接受这台机已校准的横屏截图 `2388×1080`。竖屏/息屏属于非主页，启动门只读提示。
- 许可证 `AGPL-3.0-only`；用户接受。

## 2. 当前手机、环境、文件状态

| 项 | 事实 |
|---|---|
| 手机 | vivo V2314A（iQOO Z8），Android 15 |
| 游戏 | 日服 `com.sega.pjsekai`，此前实测版本 7.2.0 |
| 实际游戏截图 | **2388×1080** 横屏；物理竖屏 1080×2388；未改分辨率/DPI |
| 无线 ADB | 本轮地址 `192.168.99.161:37425`。端口可能随无线调试重开变化；重启后保持配对一般只需重新打开无线调试，端口可能变 |
| ADB 工具 | `.tools/platform-tools/adb.exe` 官方 platform-tools 37.0.3 |
| Python | `.venv/Scripts/python.exe`，Python 3.14.2（项目 requires-python >=3.12）；dev 工具 pytest 9.2.0、ruff 0.17.7 |
| 依赖 | `maafw==6.0.0`、Pillow 13.0.0 |
| OCR | 本机 `resource/base/model/ocr/v6_small/`（未被版本库跟踪），MaaFramework `Resource` + `CustomController` 只对本地截图 OCR |
| 运行数据 | `work/runs/<YYYYMMDD-HHMMSS>/`：PNG 截图、`actions.jsonl`；`work/reading_task.json` 最新进度；`work/reading_plan.json` 是旧版遗留，新程序不读 |
| 设备证据 | `work/device/` 有大量探索/求助截图、OCR、`next_probe.py` 等临时 helper；均非交付代码 |
| ADB 临时目录 | `work/adb-temp/`：01:26 修复后由 BAT/启动器设置子进程 `TEMP/TMP` 指向这里，ADB daemon 自己的 `adb.log` 写在此处；已被 `.gitignore` 的 `work/` 排除。测试后已清掉该目录内的测试日志（下次启动自动创建），测试用 ADB 服务均已 kill；交付时无需管理员权限。 |
| 后台任务 | **无。** 最近一次成功仍是00:58:08试验退出0；助手01:10只新增启动器，01:26后只本机排查/修复ADB启动环境并做本地测试，未向手机截图或点按。 |
| 亲自实验入口 | 根目录 `亲自实验.bat` → `scripts/experiment_launcher.py` → 正式 `python -m pjsk_story_auto run`。属于电脑端交互包装，不直接 ADB，未改原 `src` 自动化。 |

注意：每次新 PowerShell 里运行项目裸 `adb` 时可能需先 `adb connect 当前手机上显示的地址`；正式 CLI 的 `AdbClient.start()` 在指定含冒号地址时会尝试连接。用户01:26手动输入的是无线调试页上当时的**新地址**（具体串只记在本机 `work/runs/20261218-012546/actions.jsonl`，不要在文档/git扩散）；旧交接里写的 `192.168.99.161:37425` 已不是当前值，端口以后仍可能变。连接是否可用要只读检查，不要假定旧地址永远有效。设备若息屏/锁屏，请用户点亮解锁回主页后再说，不要自行绕过锁屏；不要再次用旧临时 helper 在未知画面做返回判断（曾因此点错，用户手动回主页）。

## 3. 代码地图（`src/pjsk_story_auto/`）

| 文件 | 当前职责与注意点 |
|---|---|
| `story_runner.py`（核心状态机） | 画面识别 `Observation.kind`（含 `download_dialog`/`downloading`/`daily_reset_dialog`/`title_screen`/`network_error_dialog`/`maintenance_or_update`）；自适应像素分类 `classify_reading_frame`；`may_advance_reading`；启动体检 `_preflight_device_check`；进场一次盘点 `_scan_inventory`；边缘行轻滑 `_bring_chapter_into_view`；跨活动补足章数与活动完成 Bark 播报；纯弹窗跨天恢复 `_recover_from_reset_to_home`；正常回主页 `_return_home_normally`（防淡入误判）；用户主动停止专用 SKIP `_skip_current_chapter` / `_skip_from_pause_menu` |
| `screen_layout.py`（新增） | 全机型/平板分辨率自适应：横屏校验、`height/1080` 缩放、OCR 优先找字（故事菜单限定左上象限）、OCR 文字锚点定位复选框/红叹号、圆形内接掩码动态搜索顶角返回键/三点/三横线按钮 |
| `notify.py`（新增） | 纯标准库 Bark HTTPS POST 推送：读取 `work/notify.json`/环境变量/`--bark-key`；提供 `notify_event_completed`（`all` 模式报累计完读活动数）、`notify_run_summary`、`notify_problem` |
| `instance_lock.py`（新增） | 跨平台操作系统级单实例文件锁（Windows `msvcrt` / POSIX `fcntl`），锁定 `work/runner.lock` 防双开 |
| `launcher.py`（新增） | `python -m pjsk_story_auto app` 全流程中文交互控制台：启动先列已注册设备并选择/注册（绑定 `android_id` 防重、默认手机名、无线自动发现/手动 IP/USB），选定后一键刷剧情、Bark 配置与测试、环境体检、自动补全工具 |
| `reading_task.py` | `GoalMode`（all/events/chapters）、`ReadingGoal` 参数校验与达标记；`choose_next_chapter`；`TaskProgress` 原子 JSON 保存 |
| `reading_plan.py` | 进场一次盘点的内存队列结构 `ReadingPlan` |
| `ocr_runtime.py` | `OcrEngine.recognize`（无文本帧返回 `[]`） |
| `cli.py` | 子命令 `app` / `run` / `notify-test` / `doctor` / `device list` / `self-test`；接入 `SingleInstanceLock` 与全套 Bark 通知 |
| `device_io.py` | `AdbClient`：启动连接、只读体检（`is_package_installed`/`is_screen_awake`）、指数退避断线重连（`2s→4s→8s→15s`）、截图与 0.50s 节流输入 |
| `adb.py`/`profiles.py`/`geometry.py`/`paths.py`/`session_lease.py`/`doctor.py`/`model_info.py`/`selftest.py` | 基础工具/资料/环境体检/合成图 OCR 自检等；不都接入了真机控制器。`work` 路径、缓存等由 `Paths.discover()` 定位 |

测试：`tests/test_reading_task.py`（目标/队列选择/进度文件）；`tests/test_task_flow.py`（一次盘点队列、计数、不重扫、连续重进不重复计、停止清理）；`tests/test_automation_helpers.py`（分类、OCR匹配、复选框、tap guard、CLI参数等）；`tests/test_experiment_launcher.py`（新增 24 项，模拟目标菜单、参数、停止标记、子进程和环境）；其余为底工具。总收集 **122 passed**。

### 3.0 新增的亲自实验入口（2026-12-18 01:10）

| 文件 | 职责与边界 |
|---|---|
| `亲自实验.bat` | 根目录双击入口；必须保存为 UTF-8 无 BOM + **CRLF**，有 `chcp 65001`。设置 `PYTHONUTF8`、`PYTHONPATH=%~dp0src`，并创建 `work\adb-temp`、把 `TEMP/TMP` 设为它（修复01:26 ADB共享临时日志权限失败），调用 `.venv\Scripts\python.exe -X utf8 -u scripts\experiment_launcher.py`，结束后 `pause` 保留窗口；缺 venv/helper/本地临时目录时明确报错。**不能单独复制到别的目录当 exe。** |
| `scripts/experiment_launcher.py` | 纯标准库中文交互辅助器：菜单（chapters 1/N、events N、all、0 退出）；地址留空交给正式 CLI 自动发现，或粘贴 `IP:端口`（全角冒号规范化）；最后一次输入 `Y` 才 `Popen` 正式模块。命令经参数列表传递，不经过 shell；`_child_environment(root)` 自动设置 UTF-8/PYTHONPATH，并把子进程 `TEMP/TMP` 指向 `root/work/adb-temp`（`mkdir`失败则中文报错返回2，不要提权）。仅显示 `work/reading_task.json` 的旧计数摘要（不显示设备地址/游戏文本）。 |
| 运行中按键 | 子进程运行时父进程用 `msvcrt.kbhit/getwch` 读 `S`/`Enter`；只写一次 `work/experiment_stop.<父pid>.request`，随后正式 CLI 通过 `--stop-file` 收到主动停止请求。父进程在子进程期间屏蔽自己的 SIGINT，让子进程的正式处理器处理第一次 Ctrl+C；结束后恢复信号处理器并清理本次标记。**启动器不直接调用 ADB。** |
| 退出处理 | 退出码 0 正常；130 主动停止/强断；1 未确认正常完成/错误；2 参数或启动失败。返回菜单，选 0 才退出。非 0 时提醒不要未确认主页就重试。新增 `docs/亲自实验指南.md` 给用户逐步说明和待验收预期。 |

注意：`ExperimentPlan` 内部支持 `max_minutes`/`max_taps_per_read` 并生成正式参数，**当前菜单故意只提供四个主要目标，没暴露安全上限输入**；命令行仍可直接使用。BAT 是交互入口，不是新的阅读逻辑；原始 `src/pjsk_story_auto/` 在01:10新增入口及01:29修复时均未改，根因修在入口的环境设置，不改系统ACL、不要求管理员。`scripts/download_tools.py` 是原有独立下载脚本，其 lint 历史问题不在本次整改范围；检查新代码请用 `ruff check src tests scripts\experiment_launcher.py`。

### 3.1 当前任务控制器的关键细节

- `run(goal)` 每次创建全新 `TaskProgress` 并保存（覆盖 `work/reading_task.json`）；没有读取旧任务。进度只用于本地记录。
- `run` 首先 `client.start()`→`_wait_for_home_at_start()`：对息屏/非横屏/非主页只观察提示，不点击。随后 `apply_unread_filter_and_enter()` → 扫描一次得到 `plan,bottom_obs` → `_run_goal(plan, snapshot_obs)`。
- `_run_goal` 每次 `choose_next_chapter(skip_chapters=plan.skip_chapters, unread_chapters=plan.unread_chapters, goal)`；选择后 `_start_chosen_chapter` 只向目标滑动并核对行，实际点击章节缩略图→等开始弹窗→检查复选框→点无语音→进入对白。
- 读完 `read_until_not_story` 只返回 `ReadResult.status`；正常 `left_story` 后 `_settle_to_chapter_list()` 等稳定章节列表（奖励则 dismiss，过渡只等不点）。
- `_confirm_chapter_without_rescan` 只在返回当前帧用 `_statuses_in_frame` 检查目标行：仍是 skip/unread 或根本不可见→None→`target_not_confirmed`；`read`→加一章。
- 加章后 `plan.consume(chapter)` 把该章从队列拿掉。达到 `goal_reached` 立刻 `_conclude_at_list("goal_reached", finished=True)`→`_return_home_normally()`。**不调用 `_scan_inventory`。**
- 非连续清单耗尽：`completed_events +=1`，若未达目标则 `apply_unread_filter_and_enter()` + `_scan_inventory()` 作为下一次进场新盘点。
- 连续读：目标确认后因游戏可能自动带过后续章，旧队列不再可信；退出重进（离开活动后才允许重新盘点）。`_after_continuous_read_reenter` 比较 `new_plan.event_title` 与旧标题：相同不重复计场；不同或筛选空才给上一场 `completed_events+=1`。这条只有电脑端桩测试，无实机。
- `run` 捕获 `_UserStopRequested`→`_finish_after_user_stop`；普通异常将 stop_reason 记 `error` 并重抛。CLI 捕获为中文错误退出1。安全上限可能让任务记录 `safety_limit` 并停手，不自动补数。
- `target_not_confirmed` 时 `_conclude_at_list` 仍正常回主页，finished=False、计数不涨。
- 读循环的 tap guard：只有 `kind in {"story","narration"}` 才允许 `client.tap(SAFE_TAP)`；遇到 `loading`/`unknown` 只等并按12秒规则判 `left_story_unknown`；遇到 `other_button` 立即停并返回 `left_story`。不要把旧版“加载时也继续点”的注释或逻辑加回来，那会导致退场多点。

### 3.2 已修复的关键时序问题（不要回退）

1. **章间不重扫**：最初草稿错误地每读完一次就全表扫描，浪费约55秒且违背用户要求。最终只用进场队列；旧 `_scan_after_read_for` / `_finish_final_chapter_goal` 已从现行代码移除（文档第8节还提到它们是历史草稿）。新增/修改 `_run_goal` 时不要复活每章全表 inventory。
2. **退场不再多点**：`read_until_not_story` 的 watcher 线程持续截图，主线程节拍点。旧版 latest kind 是 `loading`/`unknown` 时仍点，导致回到章节列表前后多点。现在严格只有 `may_advance_reading(kind)` 真即剧情/旁白才点击；其他 kind 只等待，绝不再点。若回故事继续；若 `other_button` 立即 `status=left_story`、冻结 taps，然后只读截图确认。回主页的左上返回键仍旧每页一次，是正常导航不是 bug。
3. **空 OCR 帧**：`OcrEngine.recognize` 对 `detail.nodes` 为空或 `recognition is None` 返回`[]`。若吞掉/改成抛异常，使用中会再次中断。

### 3.3 已知未完成/风险（诚实清单）

- **用户主动中途停止后的自动游戏 SKIP 实机未测**；尤其停止触发/清理若在过渡帧可能继续等待或失败，需设计安全短测。旁白推进补救未测。不要声称已验收。
- **events/all 的完整多场/空筛选未真机**；`_after_continuous_read_reenter` 只有假测试。未读红叹号与连续阅读真正跑多章未测。
- **连续阅读的章节数少报风险**：当前 `completed_chapters` 只统计程序启动并核对的每个目标一次，a/b 连续阅读自动带过的额外章不准确计数；`events` 场数靠重进/空筛选判定。需实测后决定准确口径。不要伪报实际总章数。
- 当前每次完成章节需要返回后当前帧看到目标行变已读；若换位/看不到则 `target_not_confirmed`，不滚动找。这是保守设计，不是 bug；是否放宽需用户同意。
- 恢复能力还没正式做：`--resume` 已删除，进程重启只能新任务；自然中断/异常留下的游戏中途不会自动从Home外接续（启动门拒绝）。断线恢复/后台切换/单实例锁/日志轮转仍未完成。
- **新 BAT 的验证边界**：已实际用 `cmd.exe` + 管道验证退出菜单（退出0）和取消（退出0，不启动子进程）；真实控制台按 `S`/`Enter` 由 `msvcrt` 读取，仅在单元测试中用模拟按键/模拟子进程验证，尚未经真实桌面按键和真机子进程联调。父进程屏蔽 SIGINT 让子进程处理的 Ctrl+C 路径也只有代码审查，没有自动化实测；指南因此把 `S`/`Enter` 作为首选停止法。BAT 必须保留 **CRLF**；用只写 LF 的工具改写后 cmd 会错位解析（本次已发现并转回）。
- **ADB 临时日志权限已修但待用户重试**：01:25–01:26 用户首次用 BAT 选 chapters2 后，ADB daemon 在共享 `%TEMP%\adb.log` 上 Permission denied，外层 `AdbClient.start()` 误报手机尚未连接；run只有两条日志，无截图/点按/连接成功。助手在受限环境复现同错，确认是 ADB 写自己日志权限，不是手机无线调试或管理员权限。现在 BAT/启动器两层把子进程 `TEMP/TMP` 指向 `work\adb-temp`；用启动器同款环境在独立端口5041/5042启动过ADB并kill，另用正式只读`device list`在默认端口启动成功（无设备列表，非手机验证）。**未清系统临时日志、未提权、未动手机。** 用户重试若仍失败，先保留完整新报错，不马上以管理员或删系统文件硬试。见 [亲自实验指南](亲自实验指南.md) §8。
- 新 BAT 仍不是独立安装包、单实例锁或无人值守控制器；依赖项目内 `.venv`、`.tools`、OCR 模型和辅助脚本。不要把 BAT 单独复制到别处期待工作。
- 只针对这一台 2388×1080；其他机型/分辨率不支持。颜色阈值、固定坐标是已校准硬编码，换机会拒或需校准。
- `work/` 旧 `reading_plan.json`、帮助/说明的历史章节可能仍含旧规则；以本文和现行代码为准。

## 4. 截至现在的真实试验账本（2026-12-18 凌晨部分）

全部共有 **18** 个 `work/runs/*` 目录（旧11个在 [全过程操作记录](全过程操作记录.md)；12月18日凌晨新增7个如下）。以下是实际发生，不是设想。每个目录内 `actions.jsonl` 是本机日志，`*.png` 是自动程序截图，全部只在本地不入库。**第18个 `20261218-012546` 是用户首次用BAT的失败启动记录，不是一次真机阅读；截至01:29实际到达手机并执行的仍是前17个。**

| run目录 | 操作 | 结果/意义 |
|---|---|---|
| `20261218-003211` | 旧修正初版，`--mode chapters --count 1`；从主页、进场盘点选第4话，连续关；正常读338次/173.2秒；00:38:00到主页 | **第一次读一章并回家**。但读完后做了不必要整表重扫约55秒，用户指出；且回列表前后多点了数次。计数1 |
| `20261218-003856` | 第二次启动；用户强调“不要重扫、进场只盘一次”后中止 | 只到导航 story_menu；进程被杀，无正常收尾日志。随后旧helper误点加用户手动返回主页。**不要把它当成功或正常停止样本** |
| `20261218-004156` | 按一次盘点改版，00:42进场只扫一次选第5话；00:43:14点无语音后，00:43:38报 `OCR 没有可读取的识别详情` | 失败样本：空白过渡帧没文字被当异常；未计入完成。此时游戏已走到第5话中途。修复 `OcrEngine.recognize` 空文本返回[]。 |
| `20261218-004411` | **恢复脚本，不是正式新任务**：00:44:23起从第5话中途正常点，00:46:30到列表，00:46:34结束读275次/143秒；随后只按返回，00:47:00 OCR到主页 | 恢复干净正常阅读，无SKIP、无计数；补完第5话但不把该成绩混做 controller 验收。其日志无 run-start（所以搜索时注意） |
| `20261218-004704` | 修空帧后，00:47:04正式chapters1：只一次inv扫描；选第6话；正常378次/193.3秒；00:51:42 watcher报not-story taps378；00:51:47 read-finished；00:51:50只查当前帧 chapter6 read→计1；无新一轮inventory；00:52:14主页 | **“一次进入只盘一次、读完不重扫、直接回家”真机验收通过**。但发现退场在过渡段多点：日志00:51:34 loading taps362→notstory taps378，过渡期间+16。 |
| `20261218-005411` | 修复过渡仍点后的重测，00:54:11 chapters1：进场只扫一次选7；00:55:33 inventory queue[7..19]；正常168次/111.0秒；00:57:31 loading taps168→00:57:36 other_button taps168（增量为0）；00:57:43确认read计1；00:58:08主页 | **退场误点修复真机通过**；无重扫。**最近一次成功真机记录仍是此run**；`reading_task.json` 之后被失败启动覆盖。 |
| `20261218-012546` | **用户本人首次双击新BAT**：01:25:46选 `[2] chapters N=2`、手动输入无线调试页的新 `IP:端口`，01:26:05正式CLI报ADB无法打开共享 `%TEMP%\adb.log`（Permission denied）、failed to start daemon，输出`[已安全停止] ... 尚未连接或未授权`，退出1。run目录只有 `actions.jsonl` 两条：`run-start`、`task-active`（goal chapters2），无PNG/无手机动作 | **失败在电脑本机ADB启动，不是手机、授权或脚本选择问题，也不需要管理员。** `reading_task.json` 被写为 chapters2、events0、chapters0、finished=false、stop_reason=null、updated_at 01:25:46，不能当完成/读到一半。助手随后修复入口TEMP/TMP；待用户重试，未新增成功实验。 |

当前游戏界面事实：最后一次全表是00:55:33，仅看到待读skip7..19；随后读完7，故现在已读至少1..7、20，最小skip8。未完整重读全表验证，这是由盘点+游戏消耗推理。**不声称该活动全读完。**

## 5. 测试与常用命令

在项目目录下（PowerShell）：

```powershell
cd C:\Users\NagasakiSoyo\Documents\agy\pjsk-deepseek\pjsk-story-auto
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
```

新启动器相关检查（同样不连接手机）：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests\test_experiment_launcher.py
.\.venv\Scripts\ruff.exe check scripts\experiment_launcher.py tests\test_experiment_launcher.py
.\.venv\Scripts\ruff.exe format --check scripts\experiment_launcher.py tests\test_experiment_launcher.py
```

当前结果：**122 passed**、2 warnings（原有 Pillow getdata Deprecation）；其中新启动器 **24 passed**（01:29 修复TEMP环境后回归通过）。`ruff check src tests scripts\experiment_launcher.py`、`ruff format --check src tests scripts\experiment_launcher.py tests\test_experiment_launcher.py` 通过；不要对整个 `scripts` 目录跑 lint 后误把旧 `download_tools.py` 的既有4条告警当成本轮回归。最近一次成功真机测试仍是00:58；用户01:25尝试只留下失败启动记录。01:26后电脑端已实际用启动器同款环境在测试端口5041/5042启动ADB并kill，用正式只读 `device list` 验证默认端口ADB服务可启动（当时无设备列表）；BAT退出菜单重测退出0。没有连接、截图或点击手机，也没有让ADB常驻：测试端口均已关闭。

查看帮助（不触手机）：

```powershell
$env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m pjsk_story_auto run --help
```

运行（会真的操作手机、改变游戏进度，只有用户同意/当前任务需要才做）：

```powershell
.\.venv\Scripts\python.exe -m pjsk_story_auto run --address 192.168.99.161:37425 --mode chapters --count 1 --max-minutes 15
```

如需用停止文件做用户主动停止测试：命令加 `--stop-file <某个尚不存在的本地文件>`；确认程序进入剧情并正在点后，用独立命令创建该文件。测试后清理标志。不要用 `--max-taps-per-read` 当“用户主动停止”验收，因为安全上限按规则不点 SKIP。`--address` 端口可能变化；连接前先只读确认，不要盲用旧地址。

只读检查当前屏幕可以看本机工具，例如 `work/device/next_probe.py` 会截图并 OCR 保存到 `work/device`；它是临时诊断，不是生产入口。若它显示未知或过渡，**不要**马上点击；等稳定或多看一帧。不要在文档/聊天中贴大量游戏文本/画面。

### 5.1 日志与证据怎么读

- `work/runs/<时间>/actions.jsonl`：一行一个 JSON；`time` 是时:分:秒本地时间，`event` 是机器事件名，后跟该事件数据。PNG 命名如 `0001-start-gate.png`、`0016-inventory-scroll.png`、`0022-reading-left_story.png`、`0024-return-home.png`；临时诊断文件在 `work/device/`。
- 现行正式 run 的开头通常：`run-start`（goal_mode/count）→`task-active`→`start-gate-home`→`navigate-state`（home→story_menu→event_list）→`filter-open`；盘点时 `inventory-page` page0..→`inventory-complete`（event_title、全图状态、queue）；选择时 `target-selected`（chapter/status/continuous/x/y）→`start-dialog-checkbox`→`voice-no-tap`→`voice-choice-advanced`；阅读时 `transition-seen`、`reading-progress`（每20拍，含taps/平均间隔/kind）→`not-story`→`read-finished`（status/taps/elapsed/screenshot）；随后 `chapter-confirmation-seen`→`chapter-confirmed`→`goal-reached`→`return-home-start`→`return-home-state`→`return-home-done`→`run-finished`（completed、stop_reason、at_home、skipped_current_chapter）。错误为 `task-stopped-error`；主动停止路径含 `user-stop-requested`、`user-stop-cleanup-start`、`user-stop-location`、`user-stop-skip-*`、`user-stop-cleanup-done/failed`等。
- `reading-progress.avg_interval_s` 是最近20次实际点按的开始间隔；修过渡暂停后，因自然过场停顿，它可能显示0.5~0.7，不是节拍坏；看 `kind`/transition 计数判断是否停顿。
- 判断“退场是否还多点”：比较最后一个 `transition-seen`（尤其 `loading`/`unknown`）的 `taps` 与随后 `not-story` / `read-finished.taps`。最新正确样本00:57:31 loading taps168 → 00:57:36 not-story taps168；旧问题样本00:51:34 loading taps362 → not-story taps378（+16）。**没有新的 inventory-page/inventory-complete 就表示没有再整表盘点。**
- `work/reading_task.json` 是最后一次正式 run 的终/中态；`updated_at` 本地时区 ISO。只反映最后一份任务；先前 success 可能被 error 新任务覆盖，完整历史以 runs日志为准。`work/runs/20261218-004411` 是恢复脚本日志，无 `run-start/task-active`，不能当正式任务统计。
- 旧运行（`20261217-*`）字段有 `max_events/no_continuous/max_chapters/chapters_done` 等历史字段，不能套最新约定；`work/reading_plan.json` 是陈旧遗留，别读成当前待办。

## 6. 下一步推荐（等用户指示再动手机）

0. **现在先等用户关闭旧窗口、用修复后的 BAT 重试。** 用户明确说“我要亲自实验”；助手不要抢先用 BAT 或改手机。01:26故障的根因和修复见指南§8；**无需管理员、无需删除系统临时日志**。用户反馈后：把实际选择（上次菜单是 chapters2）、窗口结论、`work/runs` 新目录、手机最终画面记到 §4，更新已读章/最小SKIP与未验项，再决定修复或下一测。若只读启动前报错且没有新run，也要记失败但不要算真机阅读。
1. **用户主动停止后的 SKIP 清理实机验收**：最高优先。当前最小待读8。用户可从 BAT 选 `chapters1`（初始地址留空自动发现，失败再用手机无线调试页面 IP:端口），等进入剧情后按一次 `S`/`Enter`；启动器写的是正式 `--stop-file`。预期自动三点→SKIP→确认→列表→活动总览→故事菜单→主页；该章仍保留SKIP，计数不增，日志 `run-finished.skipped_current_chapter=true`、`at_home=true`，退出码130。若失败：先看手机/日志，不乱补点；用户没授权时不要自行重做。还要在章节列表停止验证不点SKIP；自动安全上限/异常不点SKIP。此项没有真机通过之前，绝不能吹“已实现可放心打断”。
2. **旁白中停止**：普通对白有效后，找真进入旁白时再停止，验证先正常推进到普通对白再用SKIP的补救；没机会就保持未验，不要假设。
3. **events/all**：最好先选择较小/安全的任务，实机验证跨场标题比较、相同活动不双计、连续阅读额外完成章如何汇报、筛选为空正常结束。可能耗时很长（当前剩多章），需用户同意与计划。
4. **加固**：断线重连/锁屏/后台、单实例、防重复、日志轮转、真实终端下 BAT 的按键/SIGINT 行为、少术语中文错误等。都不在前两轮试验验收范围。
5. 任何新实现更新本节5与下面更新日志、README和总记录。不要忘 Clean-Room 与不放游戏素材。

## 7. 滚动更新规范（后续 AI 必须遵守）

这是一份**活文档**：每次对项目做实质工作结束时，先更新它再回复用户，不能只写最终聊天。最低限度：

1. 顶部“最后更新/当前阶段”；第0节十行现状（时间、手机主页/状态、已读章和最小SKIP、最新task内容、后台是否空、测试数、最新真机结果）。
2. 每次实际手机/电脑运行在 §4 或新的“本轮账本”追加一行：时间、run目录、目标、关键日志、实际结果（成功/失败/取消/恢复必须区分），不删不美化前面失败。
3. 规则/接口改动同步：“用户最终确认规则” §1、代码地图 §3、风险 §3.3、测试命令 §5。若跟旧文档冲突，明确日期和“已被用户纠正/取代”，并把旧文档标历史或更正。
4. 更新历史日志：在下面 §8 追加日期、改了什么、依据哪个用户要求或试验。
5. 更新 README顶部当前状态、给非技术用户的通俗摘要；`全过程操作记录`追加发生的事实，`项目进展与下一步规划`只保留当前摘要并指向本文，不让旧参数/旧规则被当真。
6. 新增/修改用户入口时同步 `docs/亲自实验指南.md`，不要让指南里的菜单、按键、退出码/预期比代码旧；BAT 需保持UTF-8无BOM与CRLF，命令后保留窗口。只用无手机测试验证入口，用户未要求不要代试真机。
7. 隐私：不得把任何游戏截图/OCR文本大段/地址/日志作为 git 可跟踪文件；不要上传/推送/创建PR图片；文档只做运行事实与代码说明。每次若初始化git，先查 `.gitignore` 和 `git status`。
8. 文档写事实：预测、待验证、未完成不要写成已验收。明确哪个是试作恢复脚本结果，不混做正式controller成绩。

## 8. 交接版本更新日志

| 时间 | 修改 | 依据 |
|---|---|---|
| 2026-12-18 01:00 | 创建本交接文档，汇总最新规则、代码、17个本机run目录、测试、未验项与滚动更新规范 | 用户要求“完善所有日志和说明文件，生成非常详细的交接文档并滚动更新，后续可能让其他AI接手” |
| 2026-12-18 01:10 | 新增亲自实验BAT、标准库交互辅助器、24项电脑端测试和用户指南；98→122项测试。记录CRLF/终端按键验证边界、为下一步用户亲自实验更新推荐；未动手机、未新增真机run、未改原`src`核心 | 用户要求“下一步 请将现在的结果打包成一个bat 我要亲自实验” |
| 2026-12-18 01:29 | 记入用户第18个run目录`20261218-012546`：首次用BAT的chapters2启动因ADB共享`%TEMP%\adb.log` Permission denied失败，无手机执行，覆盖了只作报告的最新task。修复BAT/启动器子进程`TEMP/TMP`到`work\adb-temp`，增加断言与指南§8排查；122项回归通过，等用户重试。未改`src`、未提权、未操作手机 | 用户贴出`[已安全停止] ... adb.log Permission denied`并问“是不是得管理员身份运行” |
| 2026-12-18 10:52 | 按用户要求将项目复制到 `C:\Users\NagasakiSoyo\Documents\agy\pjsk\pjsk-story-auto`（未改动原 `pjsk-deepseek`）。排查用户 10:46 在原目录运行 `20261218-104649` 停机原因：点进 `メイン／イベントストーリー` 时弹出追加数据下载确认框（`追加データ45.6MBをダウンロードします。よろしいですか？`），被判为 `unknown` 停机。在新目录 `story_runner.py` 新增 `download_dialog` / `downloading` 识别、精准按钮匹配 `find_download_confirm_button`（避开正文误点）、`_accept_download_dialog` 自动点下载并等待完成（覆盖导航、进活动、选章进剧情），以及回主页/主动停止清理时自动点 `キャンセル`。新增 3 项单测，全量 125 passed、`ruff` 全通过。 | 用户反馈“碰到了其他窗口 程序停机了 请修复”并要求后续全部在 `pjsk` 目录完成 |
| 2026-12-18 10:57 | 修复用户 10:54 运行 `20261218-105328` 选第 8 话时未弹出 `start_dialog` 超时问题：原代码点击浮在卡片右上角外沿的绿色 `SKIP` 徽章中心 `(1952, 198)` 点空。改为统一点击稳落卡片内部的「第N話」文字行本身，新增单测验证通过（`test_automation_helpers.py` + `test_task_flow.py` 34 passed，`ruff` 全通过）。 | 用户贴出 `20261218-105328` 报错日志并要求立刻修复 |
| 2026-12-18 11:11 | 记入用户 10:58 运行 `20261218-105833`（`chapters 2`）：第 8 话（434 拍）、第 9 话（261 拍）两章连读一次跑通且 0 误点，达成 `goal_reached`；但在最后回主页经过一格漫画加载页淡入主页瞬间，`_return_home_normally()` 仅凭单帧像素误判为 `return-home-blocked-by-story` 导致误报 `at_home=false`。已改为先 OCR 识别已知界面，仅在 OCR `unknown` 且像素连续 2 帧命中剧情时才中止回主页；新增单测验证通过（35 passed，`ruff` 全通过）。当前游戏已读第 1～9、20 话，最小剩余 `SKIP` 第 10 话。 | 用户反馈“刚才运行正常 但是退出的时候似乎出了问题 查一下怎么回事”并要求立即修复 |
| 2026-12-18 11:22 | 修复用户 11:20 主动停止实测 `20261218-111823` 中停在暂停菜单超时的 Bug：`_skip_from_pause_menu()` 原代码只写了日志 `user-stop-skip-button-tap`，漏写了 `self.client.tap(*STORY_SKIP_BUTTON)`。已补上点击指令并新增单测断言真实发出了点击（36 passed，`ruff` 全通过）。 | 用户实测剧情中主动停止卡在暂停菜单并要求修复 |
| 2026-12-18 11:28 | 修复用户 11:25 运行 `20261218-112358` 定位第 11 话时因该行贴近列表顶边导致 `SKIP` 徽章被顶部遮罩切掉半截而误判为 `read` 的问题：在 `_bring_chapter_into_view()` 中对 `cy < 270` 或 `cy > 920` 的边缘目标行增加一次 180px 轻滑将其带入视野中部后再核对状态。新增单测验证通过（37 passed，`ruff` 全通过）。 | 用户贴出 `20261218-112358` 日志并要求修复 |
| 2026-12-18 11:32 | **里程碑真机验收通过**：用户运行 `20261218-113011`（`chapters 1`），边缘轻滑把第 11 话拉至 `y=490` 一次选中；进剧情后 11:31:49 触发主动停止 → 自动三点菜单 → `スキップ` → 确认 → 章节列表 → 活动总览 → 故事菜单 → 游戏主页（11:32:38 确认 `home`），`completed_chapters=0`、`stop_reason=user_stopped`、`skipped_current_chapter=true`、`at_home=true`。 | 用户亲自实机验证通过并确认“这次没问题了 我们继续进行” |
| 2026-12-18 11:43 | **完成阶段 1：去掉 `2388×1080` 单机硬编码，实现任意横屏手机/平板自适应**。新增 `src/pjsk_story_auto/screen_layout.py`（基于 `height/1080` 缩放、OCR 优先找字、OCR 文字锚点偏移、圆形内接像素掩码搜索顶角亮白圆钮），改造 `story_runner.py` 全部点击/检测点并移除固定 `2388×1080` 尺寸限制；同时消除 Pillow `getdata` 弃用警告。新增 `tests/test_screen_layout.py`（覆盖 `1920×1080`/`2560×1600`/`1280×720`），并在本机实拍图上核对定位精准；全量 `135 passed, 0 warnings`、`ruff` 全通过。 | 用户指示“开始阶段1吧” |
| 2026-12-18 11:58 | **阶段 1 真机回归通过，完成阶段 2：全套错误处理与无人值守兜底**。1) `device_io.py` 新增指数退避断线重连（`2s→4s→8s→15s`）与只读启动体检（`is_package_installed` / `is_screen_awake`）；2) 新增跨平台 `instance_lock.py` 并在 `cli.py` 接入 `work/runner.lock` 防双开；3) `story_runner.py` 新增纯弹窗触发（不看系统时间）的 `daily_reset_dialog` / `title_screen` 自动重登回主页链路、`network_error_dialog` 最多 3 次自动重试、`maintenance_or_update` 立即安全止损。新增 `tests/test_resilience.py` 7 项故障注入测试，全量 `142 passed, 0 warnings`、`ruff` 全通过。 | 用户反馈阶段 1“测试完全正常”并指示开始阶段 2（明确要求跨天按弹窗判断、不按时间） |
| 2026-12-18 12:04 | **新增 Bark 异常推送通知功能**：新增纯标准库 `src/pjsk_story_auto/notify.py`（支持 `work/notify.json` / 环境变量 / `--bark-key`，HTTPS POST JSON 推送，断网失败不掩盖主程序退出码）；接入 `cli.py` 所有异常停机与非正常结束路径，并新增 `notify-test` 测试命令；用户个人 Bark Key 仅保存在本机 `.gitignore` 排除的 `work/notify.json`（绝不入库/不写进源码文档）。新增 `tests/test_notify.py` 4 项单测，全量 `146 passed, 0 warnings`、`ruff` 全通过。 | 用户要求加入 Bark 异常通知功能 |
| 2026-12-18 12:25 | **完成阶段 3：傻瓜式一键全流程入口与开源卫生检查**。1) 新增 `src/pjsk_story_auto/launcher.py`（`python -m pjsk_story_auto app`）：整合一键刷剧情、多设备注册/切换（USB/无线自动发现/固定 IP，`work/devices.json`）、Bark 通知设置与测试、环境体检/自检、自动补全工具；2) 新增根目录一键双击总入口 `启动PJSK自动阅读.bat`（UTF-8 无 BOM + CRLF，自动隔离 `work\adb-temp`，缺 ADB/OCR 时自动补全）；3) 新增 `scripts/check_repo_hygiene.py` 开源卫生自检脚本（验证 0 游戏素材、0 模型二进制、0 本机密钥泄露）；4) 新增 `tests/test_launcher_and_hygiene.py` 5 项单测，BAT 真实 `cmd.exe` 冒烟退出 0，全部 151 项测试通过、`ruff` 全通过。 | 用户确认 Bark 测试成功并指示“继续打包傻瓜式全流程入口” |
| 2026-12-18 12:30 | 按用户反馈调整 `launcher.py` 启动流程：打开 `启动PJSK自动阅读.bat` 后先进入「第一步：选择或注册设备」（首次引导注册，后续直接列设备选序号/回车默认/`N` 注册新设备），选定设备后再进入主菜单。更新单测与 BAT 冒烟验证全部通过（`ruff` 全通过）。 | 用户指出“启动脚本之后应该先注册/选择设备” |
| 2026-12-18 12:36 | 按用户要求升级设备注册逻辑（`launcher.py`）：1) 启动首屏始终列出已注册设备列表并移除「暂不注册」分支；2) 将无线自动发现移入「注册新设备」流程；3) 注册时只读获取设备 `android_id`（兜底 `ro.serialno`）绑定 `device_id` 并读取手机型号名作为默认名称（直接回车即采用）；4) 同一 `device_id` 重复注册时拒绝并弹出中文提示。更新单测与 BAT 冒烟全通过（`ruff` 全通过）。 | 用户细化设备注册与防重复绑定要求 |
| 2026-12-18 12:59 | 1) 修复 `screen_layout.py` 故事菜单 OCR 误点右侧 RECOMMEND 栏的问题（限定左上象限匹配并兼容 `メインノイベント`）；2) 修复 `launcher.py` 选好设备后不再多余询问 IP:端口，仅在启动失败时才提示输入新地址重试；3) 完善全套 Bark 通知播报（`notify.py` + `story_runner.py` + `cli.py`）：每读完一整场活动播报刚读完活动、下一个预计读取活动与当前完成进度（`all` 无限循环模式不播报目标进度），自动完成/手动退出时播报本次成果与进度，异常停机时播报原因；4) 强化 `chapters` 模式读完一场活动未满给定章数时自动跳转下一场活动并触发 Bark 播报。新增单测验证全通过（`test_notify.py` + `test_task_flow.py` 19 passed，`ruff` 全通过）。 | 用户要求新增活动/退场 Bark 播报并强化跨活动补足章数逻辑 |
| 2026-12-18 13:05 | 1) 按用户澄清补充 `all` 无限循环模式在每读完一场活动时也通过 Bark 播报「累计已完读：N 个活动」；2) 全面同步更新项目全部描述文档与交接文档（`README_项目自述.md`、`pjsk-story-auto/README.md`、`AI交接文档.md`、`项目进展与下一步规划.md`、`亲自实验指南.md`、`全过程操作记录.md`）。 | 用户补充 `all` 模式活动数播报并要求全面更新所有文档 |
| 2026-12-18 13:12 | 强化弱网进剧情等待逻辑（`story_runner.py` `_start_and_read`）：等待进入剧情超时从 25 秒放宽到 **60 秒（1 分钟）**，期间每 **10 秒**做一次完整 OCR 读屏检查（自动处理网络通信错误重试、追加下载弹窗、下载进度、跨天弹窗、维护止损，或未点开时重按无语音），同时保持每秒轻量像素检测以便加载完立刻开读。新增 40 秒慢加载单测验证通过（`test_resilience.py` 8 passed，`ruff` 全通过）。 | 用户实测第 19 话因弱网加载约 40 秒触发 25 秒超时（且首次实机验证 Bark 异常推送成功触发） |

（后续每次更新在这里续行。）

## 9. 文档导航

- [README](../README.md)：项目入口与最新状态、命令。
- [亲自实验指南](亲自实验指南.md)：双击根目录 [亲自实验.bat](../亲自实验.bat)，如何选目标/确认、按 `S` 或 `Enter` 主动停止、如何读结果、哪些只是待验收预期。
- [阅读模式流程图_分析与实现方案](阅读模式流程图_分析与实现方案.md)：用户三分支流程图、规则讨论、修正经过；**以 §9～§10 与本文最新摘要为准**，§8是旧草稿。
- [全过程操作记录](全过程操作记录.md)：从零到 2026-12-17 23:10 的详细流水账，以及2026-12-18 新追加的试验账本；历史时点的“现在”说法不是当前事实。
- [项目进展说明与下一步规划](项目进展与下一步规划.md)、[自动程序设计](自动程序设计.md)、[给非技术用户的下一步](给非技术用户的下一步.md)：保留历史细节；顶部有最新状态提示。与本文冲突时以本文和当前代码/最新日志为准。
- [Clean Room 来源](CLEAN_ROOM_PROVENANCE.md)、[上游研究](UPSTREAM_RESEARCH.md)、[实施规划](IMPLEMENTATION_PLAN.md)为历史/背景；其中未实现的设计不算现状。
- 流程图用户原件副本：[references/阅读模式流程图.drawio](references/阅读模式流程图.drawio)（纯图，不含游戏素材）。
