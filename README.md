# ShizukuWizard

> 面向安卓端日服《世界计划 彩色舞台 feat. 初音未来》（Project SEKAI / PJSK）活动剧情的开源自动阅读向导。

**ShizukuWizard** 是一个桌面端辅助阅读工具：在电脑上通过标准 ADB 截屏 + 本地离线 OCR（MaaFramework + PP-OCRv6 small）+ 像素色彩启发式识别日服 PJSK 剧情界面状态，模拟普通人工点击逐句推进活动剧情。

> **使用反馈说明**：由于测试条件所限，无法完全消除所有潜在的问题，恳请使用者发现问题后及时提出反馈（欢迎在 [Issues](../../issues) 中提交，并尽量附上 `work/runs/` 中对应的日志或报错信息以便定位）。

![ShizukuWizard 主控制台界面预览](docs/images/dashboard-preview.png)

---

## 核心特性

- **纯原生 Material You 桌面端（零网页 / 零浏览器内核）**：基于 `PySide6-Essentials`（Qt 6 原生渲染 + `QPainter` 矢量控件 + Google 官方 `Material Symbols Rounded` 离线 SVG 图标 + **内置打包更纱黑体 SC `Sarasa Gothic SC` 与更纱等宽黑体 `Sarasa Mono SC` Regular/Bold 字体，无需用户系统安装**），**绝不嵌入任何 Chromium / WebView2 浏览器内核**。采用 Windows 11 DWM 原生圆角阴影 + 无边框单层沉浸式顶栏（支持原生拖动、边缘分屏吸附、双击最大化与四边缩放），支持 3 步引导向导（顶部胶囊绝对居中 + 右上角语言切换）、主控制台实时显示**当前活动**与**当前章节**（退出回到活动列表自动复位隐藏）、**本次任务完成活动数**与活动列表实时 **剧情完读率**（支持整数与小数如 `47.9%`）、主要日志自动强制贴底滚动、按真机分辨率比例显示的黑框横屏实时画面预览（全程跟随阅读进度实时刷新，加载页/转场防闪烁防抖，竖屏与未识别界面自动高斯模糊提示）、电量圆环/温度实时刷新（3 秒轮询）、右上角悬浮高温/报错动画告警卡、独立 Bark 开关与点击明文输入框，以及全套安全退出与再见成果页。
- **全程序多语言本地化（内置中/日/英三语 + 自动跟随系统语言）**：不仅桌面端界面，连主要日志摘要、任务结束报告、Bark 推送文案、息屏保护与所有运行错误提示都已 100% 外置在 `src/shizuku_wizard/locales/`（内置 **`zh_CN.json` 简体中文（中国）**、**`ja_JP.json` 日本語（日本）**、**`en_US.json` English (US)**）。首次启动自动读取电脑系统语言并匹配（无对应语言包时默认显示简体中文），也可在启动向导右上角随时通过「选择语言（Language）」弹窗切换并持久化至 `work/preferences.json`，放入新语言 JSON 即可零代码扩展更多语言。
- **基于序列号的在线设备扫描 & 多实例并发占用锁**：进入向导第 3 步自动并行扫描有线 USB 与无线调试设备，严格按真实设备序列号匹配：无在线设备、仅未注册设备、单台在线（锁定单选）、多台在线（仅展示在线设备供选择）与已被其他实例占用设备全部自动分流处理；选定设备后至安全退出前写入跨进程占用锁（含死进程 PID 自动清理与按设备隔离的 `runner` 运行锁），支持同时打开多个程序实例并发刷多台手机，且主界面「设备管理」仅允许编辑策略配置、禁止中途误切设备。
- **日服活动目录校准 & World Link / 连续阅读台词 OCR 追踪**：运行时按需拉取并本地缓存（`work/`，绝不随仓库分发）Moesekai / Sekai-World 日服公开活动目录与剧情台词；同时完整兼容常规 8 话活动、**World Link（1st/2nd/3rd/Finale，无「第N話」的角色章节卡片与 2 字短副标题）** 及 20 话 Memories 活动；进入每章前即刻校准活动名/章节名；开启连续阅读后由后台线程仅裁剪底部对话框做轻量 OCR，采用**连续 3 句不同台词唯一锁定**（歧义自动续读，彻底免疫纯白/纯黑转场误判）与**自适应扫频**（常规 `6.0s` 巡航 → 章末及换章确认期自动提速至 `1.5s` → 新章连续稳态 3 句后平滑降回 `6.0s`），读完准确汇报连续范围（如「第 6～8 话」）。
- **零图片素材 & 全机型横屏自适应**：不内置任何第三方应用图片或 UI 模板，不修改手机分辨率/DPI，原生支持任意常见横屏安卓手机、折叠屏与平板。
- **真正开箱即用的单文件绿色 `.exe`**：前往 [GitHub Releases](../../releases) 下载单个 **`ShizukuWizard-v*.exe`**（已全内置 Python 运行时、`PySide6`、`MaaFramework`、Google ADB、PP-OCRv6 small 离线模型、更纱黑体 SC / 更纱等宽黑体 SC 字体与中/日/英三语语言包），**无需安装 Python、无需解压、无需任何 `.bat` 脚本**，双击直接启动！开发者也可通过 `python scripts/build_release.py` 一键从源码复现构建。
- **随时优雅停止**：桌面端点击「停止任务」即触发优雅收尾——若正在剧情中会自动使用内置跳过菜单安全结束当前章并回到主页（不虚报已完成）；正常阅读与自动停机绝不擅自跳过。
- **任意已知界面无缝开刷 & 真实场景全覆盖容错**：
  - 停在游戏主页、**登录标题页（`TAP TO START`）**、**跨天回标题弹窗（`日付が変更されました`）**、剧情菜单、活动选择列表、**活动章节列表（含 World Link）**、**开始阅读弹窗**、**剧情播放中**、**「お知らせ」公告弹窗**等任意位置均可直接点「开始任务」：
    - 在登录页或跨天弹窗时，自动确认并点击登录、清理登录后签到/奖励/公告弹窗直达主页；**阅读中途触发跨天重登后自动无缝继续剩余目标**，不再中断报错；若长时间挂机触发客户端「セッションの有効期限が切れています」点 `OK` 陷入死循环，连续 4 次后**自动冷重启游戏（`am force-stop` + 重启）并动态续期恢复窗口**，等待横屏恢复后自动重登回主页续刷；
    - 在活动章节列表时，自动退回活动选择列表重新筛选未读后再开始（筛选按钮优先使用 `開催順` OCR 锚点定位 + 自动重按容错）；
    - 在开始阅读弹窗时，自动点击「キャンセル」取消并退回活动选择列表筛选；
    - 正在阅读剧情中时，自动用游戏内 SKIP 退出当前章（不计完成）并退回活动选择列表筛选；
    - 自动关闭「お知らせ」公告弹窗、自动将左侧分组筛选复位为 `すべて` 并拉回列表顶部首个活动；**遇到带 `開催中` 标签的正在进行活动时自动跳过并点选下一场活动**（避免未解锁章节导致反复进出循环；若列表仅剩 `開催中` 活动则按无未读内容优雅结束）；
    - 自动兼容活动最后一章无「连续阅读」复选框的弹窗、开启连续阅读后停止时的 3 按钮确认框（「一覧に戻る」），以及 **Memories 黑幕开场 / 团体 Logo 演出等超长过场动画自动等待（35 秒）与无缝续读**；阅读盯屏内置**连续 2 帧 `other_button` 防抖 + 误离场安全续读兜底**，免疫舞台闪光/渐变单帧掠过右上角按钮引起的误停机。
- **挂机过夜全套保护**：
  - **自动防息屏 + 安全退出自动恢复**：选定设备进入主界面后自动在后台线程锁定息屏时间为 30 分钟（不卡死界面），点击左下角「安全退出」或窗口右上角 `×` 均走安全退出弹窗恢复原始息屏时间并展示本次成果再见页；旧设备缺失原息屏/原亮度基准时自动从真机回填保存。
  - **防 OLED 烧屏最低亮度（按设备可选）**：开始阅读时自动关闭自动亮度并调至最低安全亮度，无论正常完成、手动停止还是异常退出均必定恢复原亮度与亮度模式。
  - **睡前刷完自动息屏（按设备可选）**：任务全部完成后自动返回手机桌面并息屏锁屏，避免前台应用常亮一整晚。
  - **电量保护与高温告警**：实时监控手机电量、充电状态与温度；未充电且电量低于阈值（默认 15%）时自动安全回主页停机；电池温度 ≥ 42°C 时**仅弹出一次高温告警与发一次 Bark 提醒**（点掉「知道了」后本次会话不再打扰），且**不中断运行中的任务**。
- **无人值守容错 & Bark 全生命周期推送**：
  - 自动处理「お知らせ」公告弹窗、追加数据下载、跨天退回标题重登、弱网 60 秒重试、网络错误弹窗重试、维护/更新安全止损、无线 ADB 断线指数退避重连及单实例防双开锁；
  - 新增**连续 2 分钟画面静止卡死检测**（`64×36` 灰度指纹平均像素差过滤微小粒子/音符动画；静止达 25 秒时提前执行一次全屏 OCR 探针，若系跨天/网络/下载弹窗则立即自动恢复而非干等报错），所有异常报错停机坚持**原地停手、绝不误点或退回主页**，完整保留手机现场方便排查；
  - **长期挂机磁盘自动管理**：自动轮转保留 `work/runs/` 最近 **20 次**完整运行目录（最近 20 次内的全部截图与日志 100% 原样保留、不删任何内部文件），超过 20 次自动清理最旧目录，避免长时间挂机撑爆硬盘；
  - **真正零串台多开隔离**：多实例并发操作多台手机时，实时预览图、控制台日志、任务进度、息屏恢复状态与运行锁均按设备 ID 独立隔离，无线调试端口动态变动时自动同步更新；
  - 支持可选 Bark 推送及一键暂停开关（密钥仅保存在本机 `.gitignore` 排除的 `work/notify.json`）：全覆盖活动完读切换、任务总结/手动停止（均附带**本次任务完成活动数**与最新**当前剧情完读率**）、跨天自动恢复（低打扰）、启动等待超时 1 分钟提醒、电池高温提醒、低电量停机、画面卡死与所有异常/崩溃告警；未启用 Bark 时界面自动隐藏 Bark 相关提示。
- **前后端解耦架构**：所有业务逻辑独立封装在无 UI 依赖的 `shizuku_wizard.backend`（`AppBackend`），桌面端通过后台线程直连，同时保留仅绑定 `127.0.0.1` 的 JSON + SSE 接口（`shizuku_wizard.web_api`）。

---

## 快速开始（Windows）

### 方式一：下载开箱即用单文件版（推荐，无需装 Python）
1. 前往本仓库右侧 **[Releases](../../releases)** 页面，下载最新的单文件 **`ShizukuWizard.exe`**（已内置 ADB、离线 OCR 模型、字体与三语语言包，无需解压）。
2. 手机开启「开发者选项 → USB 调试 / 无线调试」（如需自动调整息屏/亮度，部分机型请同时开启「USB 调试（安全设置）」）。
3. **直接双击 `ShizukuWizard.exe`**，跟随 3 步引导向导完成环境检测与设备选择/注册后进入主控制台，选择目标（无限循环 / 指定活动数 / 指定章节数）点「开始任务」即可。运行配置与日志会自动保存在 `ShizukuWizard.exe` 同级的 `work/` 和 `profiles/` 目录中。

### 方式二：从源码运行与自行打包（开发者）
1. 安装 Python 3.12+，创建虚拟环境并安装依赖：`pip install -e ".[dev]"`。
2. 运行 `powershell -ExecutionPolicy Bypass -File scripts/setup_tools.ps1` 下载本地 ADB 与 PP-OCRv6 small 模型（也可直接启动桌面端后在引导向导第 2 步一键自动补全）。
3. 启动桌面端：`python -m shizuku_wizard gui`；如需自行打包全内置单文件 Release 版：`pip install pyinstaller && python scripts/build_release.py`（输出 `dist/ShizukuWizard.exe`）。

---

## 命令行参考（开发者）

```text
python -m shizuku_wizard gui               # 启动纯原生 Material You 桌面端（零浏览器内核）
python -m shizuku_wizard api               # 启动仅本机 127.0.0.1 的 JSON/SSE 后端接口
python -m shizuku_wizard doctor            # 电脑环境体检（只读）
python -m shizuku_wizard self-test         # 合成图 OCR 自检（只读）
python -m shizuku_wizard device list       # 查看已连接的 ADB 设备（只读）
python -m shizuku_wizard notify-test       # 发送 Bark 测试推送
python -m shizuku_wizard run --mode chapters --count 1
python -m shizuku_wizard run --mode events --count 1
python -m shizuku_wizard run --mode all
python scripts/check_repo_hygiene.py       # 开源仓库卫生自检（0素材/0密钥）
```

---

## 项目结构

- `src/shizuku_wizard/`：核心源码
  - `gui/`：纯原生 PySide6 Material You 桌面端（向导、主控制台、设备管理、日志、设置、安全退出弹窗、再见页与自绘控件；零 WebView）
  - `i18n.py` & `locales/{zh_CN,ja_JP,en_US}.json`：全程序多语言文案加载器（自动跟随系统语言 + 动态发现 + 偏好持久化）与中/日/英三语全量文案表
  - `story_runner.py`：核心 OCR + 像素状态机与自动化引擎（含 World Link 与常规活动双支持、登录页/跨天弹窗自动重登续刷、实时预览帧写入、公告弹窗自动关闭、末章无复选框适配、连续阅读 3 按钮跳过、任意界面启动归位）
  - `screen_layout.py`：跨分辨率横屏手机/平板自适应定位
  - `display_guard.py`：30 分钟息屏托管、防 OLED 烧屏亮度控制与安全退出恢复
  - `device_io.py`：ADB 封装（全链路 `CREATE_NO_WINDOW` 无黑框）、指数退避重连、电量监控与安全息屏
  - `backend.py` / `web_api.py`：无 UI 依赖后端服务层（含实时遥测、实时预览读取、原息屏/亮度自动回填、高温告警）与仅本机 JSON/SSE 接口
  - `event_catalog.py`：日服活动目录与连续阅读剧情台词在线校准模块（本地缓存于 `work/`）
  - `notify.py`：可选 Bark 推送模块（12 秒超时 + 2 次重试）
- `tests/`：201 项离线自动化单元测试（`pytest -q`）
- `scripts/`：全内置单文件打包脚本（`build_release.py`）、工具下载脚本（`setup_tools.ps1` / `download_tools.py`）与开源仓库卫生检查脚本（`check_repo_hygiene.py`）

---

## 致谢

- 特别感谢 **Google Gemini**（与 Antigravity）在本项目从零架构设计、纯原生 Material You 桌面端实现、真机联调排障到测试与文档整理全过程中的深度协作与支持。
- 感谢 **[Moesekai](https://pjsk.moe)**（[StarMoe-org/Moesekai](https://github.com/StarMoe-org/Moesekai)）与 **[Sekai-World](https://github.com/Sekai-World/sekai-master-db-diff)** 公开的日服活动目录与剧情台词元数据接口，用于本程序离线缓存后的活动名/章节名精确校准与连续阅读台词识别。
- 感谢 [MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)、[Qt / PySide6](https://www.qt.io/qt-for-python)、[Google Material Symbols](https://github.com/google/material-design-icons) 以及 [更纱黑体（Sarasa Gothic）](https://github.com/be5invis/Sarasa-Gothic) 等优秀开源项目与社区。

---

## 开源协议与免责声明

- 本项目采用 **GNU AGPL v3.0 (`AGPL-3.0-only`)** 开源，完整协议见 [LICENSE](LICENSE)。
- 第三方开源组件清单与协议见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **非官方声明**：本项目为独立开发的第三方开源工具，与 SEGA / Colorful Palette / Crypton Future Media 无任何隶属、授权或合作关系。仓库内不包含任何游戏美术素材、截图、音频或受版权保护的资源；运行产生的日志、截图与本机配置仅保存在被 `.gitignore` 忽略的 `work/` 目录中，绝不随仓库分发。
