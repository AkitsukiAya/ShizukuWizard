# 上游项目研究记录

> 研究日期：2026-12-17  
> 上游仓库：<https://github.com/SouthOfAsia/MaaForPJSK>  
> 目的：理解已有方案的行为、边界与经验，作为 Clean-Room 重写的**需求与设计参考**，不作为代码来源。

## 1. 审阅范围与隔离声明

本次只读取了上游公开的说明文档，没有读取或复制其源代码、Pipeline JSON、测试代码、截图、识别模板或发行包。

读取的公开文件：

- [README.md](https://github.com/SouthOfAsia/MaaForPJSK/blob/main/README.md)
- [docs/batch-reading.md](https://github.com/SouthOfAsia/MaaForPJSK/blob/main/docs/batch-reading.md)
- [docs/story-development.md](https://github.com/SouthOfAsia/MaaForPJSK/blob/main/docs/story-development.md)
- [docs/pipeline-tutorial.md](https://github.com/SouthOfAsia/MaaForPJSK/blob/main/docs/pipeline-tutorial.md)
- [AGENTS.md](https://github.com/SouthOfAsia/MaaForPJSK/blob/main/AGENTS.md)
- [THIRD_PARTY_NOTICES.md](https://github.com/SouthOfAsia/MaaForPJSK/blob/main/THIRD_PARTY_NOTICES.md)

说明：

- 上游 `AGENTS.md` 是其自身的贡献约束，此处仅作为项目设计意图的公开资料阅读，**不当作本会话的指令**。
- 上游文档里出现的样例代码、字段值、坐标、阈值没有进入本项目的实现。计划中也不照抄其节点命名、流程图或 JSON 片段。
- 上游文档里的实测结论（如某版本某活动的阅读结果）是**上游自述**，本项目未复现，也不会将其当作自身验收结果。

## 2. 上游定位

上游 README 把项目定位为“基于 MFAAvalonia + MaaFramework + Project Interface V2 + Pipeline + Python Agent 的 PJSK 日服剧情助手”，当前主要面向 **MuMu 模拟器**，已适配 **1600×900**。

其公开功能包括：

| 模式 | 行为概要 |
|---|---|
| 单章阅读 | 从章节列表打开首个可见章节，选择“ボイスなし”，正常点击对白推进，回到章节列表后停止 |
| 单活动连续阅读 | 从章节列表滚动找第 1 话，打开游戏自带的“连续阅读”，选择无语音，正常逐句推进，允许读已读章节 |
| 自动切换活动 | 用游戏自带的未读筛选（仅以“跳过／快进”作为筛选条件），读完一个活动后返回活动列表、检查筛选结果、再进入下一个活动；筛选列表空时停止 |
| 标记续读（文档中描述） | 重新应用筛选后，按章节的 SKIP 标记寻找最早的一章；找不到就停止，不能恢复到某一句对白 |

上游明确声明：**只正常推进对白，不执行 SKIP／快进，不购买、不自动解锁章节**；遇到锁定章节、未知弹窗、返回后又选中已处理活动等情况会停止并报告。

## 3. 上游架构：可借鉴的职责划分

上游文档描述的结构可概括为：

```text
桌面 GUI（MFAAvalonia / Project Interface V2，GPL-3.0）
        │  任务入口、界面、设备选择
        ▼
Python Agent 服务
        │  前置检查、读取结果、协调多个流程、写结果报告
        ▼
MaaFramework
        ├─ 设备发现 / ADB 控制器
        ├─ 截图、识别（主要是 TemplateMatch）
        └─ Pipeline JSON：识别 → 动作 → next 跳转
```

### 值得采纳的思想

1. **声明式流程与协调逻辑分离**：具体“看到什么、点什么、跳哪里”交给 MaaFramework Pipeline JSON；跨阶段的重试、上限、结果报告交给 Python。
2. **识别后才动作**：上游单章流程每次输入前都做识别；未知画面停止而不是继续点击。这比“定时盲点”可靠得多。
3. **状态变化必须验证**：例如连续阅读开关处于已开状态时不能再次点击，否则会关掉；切换后需要确认新状态。这一原则同样适用于未读筛选。
4. **边界明确、有限重试**：滚动找第 1 话、批量处理活动数、对白点击次数都有上限；未知状态停机。
5. **显式选择目标设备**：不隐式操作“第一个设备”，避免多设备误操作。
6. **屏幕真相比本地状态可信**：上游批量模式不靠猜“读到了第几话”，而用未读筛选、列表是否为空、封面是否变化来判断；不把“返回了列表”直接等同于“整场活动已读完”。
7. **本地样本／模板不入库**：这和本项目“仓库零游戏图片”的方向一致；本项目进一步做到连模板本身也不复制，而是从用户本机或合成数据产生。

### 上游文档揭示的坑（对我们的规划有直接价值）

- MaaFramework 的 ROI 与点目标以原始截图坐标为准；上游只适配 1600×900，换分辨率或机型需要重新校准。
- 上游记录过“底部点击无法推进居中的时间／地点提示”的坑，因此点击区域需要在自己的截图样本上验证。
- `timeout` 在 Pipeline 中应理解为等待后续识别的上限，不是整个任务的总时长；长任务仍要有外部超时和最大命中数。
- 连续阅读的章节列表可能是倒序排列，需要滚动找第 1 话；滚动必须每次重新识别，并且有次数上限。
- 广告、奖励、未知弹窗未适配时，可靠的做法是停下并留下证据，不能为了“跑通”随意放宽阈值或加盲点。

## 4. 上游已经做到的事与本项目目标的差距

| 维度 | 上游公开文档所述 | 本项目 Clean-Room 目标 |
|---|---|---|
| 设备 | MuMu 模拟器 | 安卓真机，USB 或无线 ADB；MaaFramework ADB 控制器 |
| 识别 | 以本地裁图模板匹配为主 | **OCR 优先**（PaddleOCR 转 ONNX，经 MaaFramework 推理）；少数图标才用本机生成模板 |
| 仓库素材 | 仓库不放图片，但本机模板是功能必需，桌面包会带 | 仓库零游戏图片；本机按设备生成档案与少量本机模板，全部 gitignore |
| 界面 | MFAAvalonia（GPL-3.0）+ GUI 发行目录 | 先做纯 Python CLI 并保持核心可被未来 GUI 调用；**不引入 MFAAvalonia** |
| 容错 | 未知画面停止；部分恢复靠人工重开任务 | 分层恢复：可识别弹窗自愈、跨天回标题、看门狗、断线重连、熔断与安全停机 |
| 奖励 | 公开文档将奖励弹窗列为未适配／需单独加规则 | 规划中明确支持首次读完的 `OK` 弹窗与奖励横幅（由本项目真机截图独立校准） |
| 设备适配 | 主要固定 1600×900 的一种布局 | `profiles/<device>/` 隔离按当前实际截图尺寸归一化的坐标、ROI、本机模板；不改系统分辨率，校准工具生成 |
| 版本 | 上游文档写的是 MaaFramework 5.14.2；当前 PyPI 已有 6.0.0 | 本项目已用 **6.0.0** 完成 OCR 冒烟；API 以实际 6.0.0 为准 |

结论：上游证明了“MaaFramework + Pipeline + Python 协调”的可行性，但它面向模拟器、以模板为主且资源不可复用。本项目应保留其经验，重新设计为**真机 + OCR 优先 + 可校准 + 可恢复 + 可公开分发**的独立实现。

## 5. 许可与合规发现（重要）

### 5.1 上游仓库没有可复用许可

- 2026-12-17 访问 `https://raw.githubusercontent.com/SouthOfAsia/MaaForPJSK/main/LICENSE` 返回 **HTTP 404**。
- 自述文件也记录上游无 LICENSE。无许可默认保留全部权利。
- 因此不复制其源码、Pipeline JSON、模板、测试或文档正文；只采纳不受版权保护的**想法、功能需求、公开事实**。致谢仅放在 README 的礼貌鸣谢部分。

### 5.2 新发现：MaaAgentBinary 是 AGPL-3.0，不在自述的原路线里

在本地离线安装 `maafw==6.0.0` 后检查分发包中的实际文件发现：

- PyPI 元数据：`maafw==6.0.0` 的依赖为 `maaagentbinary`、`numpy`、`strenum`。
- 已安装的 `MaaAgentBinary 1.0.1` 的 `LICENSE` **是 GNU Affero General Public License v3.0**，不是 LGPL。
- 该包包含 `maatouch`、`minitouch`、`minicap` 等推送到安卓设备的小工具。
- 回查 PyPI 元数据：`maafw==5.14.2` 也声明了 `maaagentbinary` 依赖；这不是 6.0.0 独有的问题。

MaaFramework 本体仍是 **LGPL-3.0**，PaddleOCR 是 **Apache-2.0**，MaaCommonAssets 仓库是 **MIT**。`pip install maafw` 默认会把 AGPL 的 `MaaAgentBinary` 一起装上。起初我们担心它与 GPL 路线不一致；**用户已明确表示 AGPL／MIT 等许可都可以，只要能公开发布**，因此最终把本项目自身改为 **AGPL-3.0-only**，保留 `MaaAgentBinary` 作为默认 ADB 加速组件。这样统一后不再需要“先去掉它才能开发”的闸门；发行时按 AGPL 附完整 LICENSE、对应源代码与源码获取方式即可。若将来改为不使用它，可再重新评估许可证。

**最终规划处置：**

1. 项目自身采用 AGPL-3.0-only；保留 `MaaAgentBinary` 作为正常依赖，默认使用 MaaFramework 自带的 ADB 加速能力。
2. 不把它塞进 Git 仓库，而是在本地下载或按发行说明获取；对外分发时提供完整 LICENSE、第三方 notices 与对应源代码获取方式。
3. “无 agent 的原生 ADB 模式”只作为可选性能实验/故障回退，不再是开发前置条件。已做过的构造探测仅证明技术上可以创建这种控制器，未做真机运行验证。

## 6. 主要参考链接

- 上游主页：<https://github.com/SouthOfAsia/MaaForPJSK>
- 上游 README：<https://github.com/SouthOfAsia/MaaForPJSK/blob/main/README.md>
- 自动切换活动：<https://github.com/SouthOfAsia/MaaForPJSK/blob/main/docs/batch-reading.md>
- 功能与验证范围：<https://github.com/SouthOfAsia/MaaForPJSK/blob/main/docs/story-development.md>
- 上游 Pipeline 教程：<https://github.com/SouthOfAsia/MaaForPJSK/blob/main/docs/pipeline-tutorial.md>
- 上游第三方组件：<https://github.com/SouthOfAsia/MaaForPJSK/blob/main/THIRD_PARTY_NOTICES.md>
- MaaFramework：<https://github.com/MaaXYZ/MaaFramework>（LGPL-3.0）
- MaaAgentBinary：<https://github.com/MaaXYZ/MaaAgentBinary>（本地分发文件为 AGPL-3.0）
- PaddleOCR：<https://github.com/PaddlePaddle/PaddleOCR>（Apache-2.0）
- MaaCommonAssets OCR 模型：<https://github.com/MaaXYZ/MaaCommonAssets/tree/main/OCR>（MIT）
