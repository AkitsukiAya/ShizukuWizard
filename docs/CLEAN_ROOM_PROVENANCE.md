# Clean-Room 来源与隔离记录

> 更新：2026-12-18 01:00（用户补充：颜色与 OCR 都可用；自动程序运行时截图/日志只可在被版本管理忽略的本机 `work/`，**绝不把任何游戏内容上传到 GitHub 或作为源码/测试素材**。当前状态见 [AI滚动交接](AI交接文档.md)）  
> 适用范围：`pjsk-story-auto` 新项目的全部代码、Pipeline JSON、文档、测试与发布物。
>
> 项目自身许可证：GNU AGPL v3.0（AGPL-3.0-only，全文见根目录 `LICENSE`）。用户明确表示接受任何开源许可证；采用 AGPL 是为了与依赖中的 `MaaAgentBinary`（AGPL-3.0）保持一致，避免许可证成为开发阻塞。第三方组件仍各自适用其原许可证。

## 1. 隔离目标

本项目公开版本的唯一路线是：在全新目录中，仅基于公开许可的第三方组件与公开文档，从零编写代码、Pipeline JSON、测试与文档。

**禁止作为实现来源的内容：**

- 本地旧项目 `Documents/agy/pjsk/MaaForPJSK/` 及其任何修改版的源码、JSON、配置、截图、模板、日志、发行包；
- 上游 `SouthOfAsia/MaaForPJSK` 的源码、Pipeline JSON、测试、截图、模板、提交差异。

此前只读取过用户的 `README_项目自述.md`（需求与历史记录）和本项目的文件。本次上游研究仅读取公开说明文档，未读取上述禁止内容。

## 2. 允许来源

| 来源 | 用途 | 许可／性质 |
|---|---|---|
| 用户提供的 `README_项目自述.md` | 产品目标、历史坑、恢复与安全要求、工具约束 | 需求说明；不复制其中的旧代码／JSON |
| 上游公开 README 与 docs（见 `UPSTREAM_RESEARCH.md`） | 行为边界、设计经验、已知限制 | 无 LICENSE；只采纳想法与公开事实 |
| [MaaFramework 官方文档](https://maafw.com/docs/) 与本地安装的 `maa` 6.0.0 Python 包 | 实际 API、Pipeline 协议、行为验证 | LGPL-3.0 |
| PaddleOCR / MaaCommonAssets 文档与模型 | OCR 模型、目录规范、许可信息 | Apache-2.0 / MIT |
| Google platform-tools 下载页 | ADB 官方工具 | Android SDK 条款，仅下载不入库 |
| 本项目自行生成的合成图、真机截图与本机档案 | 测试、校准 | 不入库；本机数据 |

## 3. 本次研究工作记录

1. 通过网页读取上游公开文档，详见 `UPSTREAM_RESEARCH.md` 的链接清单。
2. 本地检查 PyPI 元数据、已安装分发包的 `METADATA`、`LICENSE` 和文件列表，发现并记录 `MaaAgentBinary` 为 AGPL-3.0。
3. 在 `.tools/ocr-smoke/`（被 `.gitignore` 排除）使用 Pillow 合成一张 1600×900 的日语文字图，用 MaaFramework `Resource` + `Tasker` + 自写的离线 `CustomController` 验证 OCR 模型加载与识别。
4. 没有从上游或旧仓库复制代码、JSON、坐标阈值、截图或模板。

## 4. 编写规则

后续实现必须遵守：

1. **实现阶段不打开旧目录源码／JSON**。若需要知道某行为，只依据本项目的需求文档、官方 MaaFramework 文档、自己的真机观测和实验。
2. **全部节点名、文件名、模块划分、函数与测试自行命名**；不沿用上游文档中的 JSON 结构片段、节点名或阈值。
3. **不复制任何游戏美术资源**。仓库只保留纯代码、文档、自写 Pipeline JSON 与规则。截图、裁剪模板、OCR 调试图、结果 JSON 一律进入被忽略的本地目录。
4. **依赖清单**：提交的源码发行不包含第三方二进制。运行时由用户在本地通过官方来源获得；AGPL 组件 `MaaAgentBinary` 已纳入可接受范围，发行时按 AGPL 要求提供对应源代码与 LICENSE。
5. **不引入 MFAAvalonia（GPL-3.0）**。本项目自带 CLI 与后续可选界面独立实现。
6. **文档引用上游时仅作礼貌致谢与需求来源说明**，不摘录大段文字。
7. **每次新增依赖或素材时**：更新 `THIRD_PARTY_NOTICES.md`，记录来源、版本、许可证与获取方式，并运行仓库卫生检查。

## 5. 待建立的自动防线（M1/M5）

- `.gitignore` 已排除 `.tools/`、`.venv/`、`work/`、`outputs/`、`profiles/`、`resource/base/model/ocr/`、`resource/base/image/`、`*.onnx`。
- 提交前测试：扫描 `*.png`/`*.jpg`/`*.onnx`/`*.exe`/`*.dll` 等入库文件；截图类只允许存在仓库外；检查是否出现个人 IP、设备序列号、账号 Token。
- CI 使用合成图或假控制器做测试，不依赖游戏截图。
- 发布前独立检查 LICENSE、THIRD_PARTY_NOTICES 与下载脚本，确认没有带入 `MaaAgentBinary` 或其它未声明许可的二进制。

## 6. 声明

本文件是工程溯源记录，不是法律意见。尤其 AGPL／LGPL 义务、PaddleOCR 模型许可与游戏 ToS 风险，如要公开分发请按需咨询专业法律意见。
