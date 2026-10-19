# pmx-workbench · 定量药理学 AI 工作台

> **截至 2026-10-19**：仓库现状（路由数、用例数、代码行数）一律以 [`docs/STATS.md`](docs/STATS.md) 为准。
> 那份文件由 `PYTHONPATH=src python scripts/stats.py` 生成，CI 会校验它与代码一致；
> 本文不再手抄这些数字（手抄的数字一定会过期，见清单 P0-8）。

定量药理学（PMx, pharmacometrics）AI 工作台的设计与实施基线库。当前版本存放《定量药理学工作台设计方案（全部自研技术方案）》V1.0/V2.0 全套交付物，以及 P1–P4 波次实施工作计划（含 AI 能力融合规划）。

## 这是什么

一套面向新药研发的定量药理学计算平台的**技术设计基线**，核心约束是**全部自研**：NCA、NLME（FOCE-I / SAEM）、PBPK、PBBM、贝叶斯 MCMC、QSP、ODE/DAE 求解与参数估计优化引擎全部自主实现，开源组件仅用于基础设施（操作系统、PostgreSQL、MinIO、Redis、K8s、FastAPI、React、BLAS/LAPACK 等）。

- 建设节奏：24 个月，P1–P4 四个波次，团队 41 人
- 架构：五层分层微服务（接入层 / 应用服务层 / 计算引擎层 / 数据层 / 基础设施层）；引擎为 C++20 数值内核 + Python(pybind11) 封装；应用栈 Python 3.13 + FastAPI + SQLAlchemy
- 合规基线：21 CFR Part 11、EU GMP Annex 11、ICH Q9/Q10、GAMP 5、NMPA《药品数据管理规范》
- 数据标准：CDISC SDTM v2.1、ADaM v2.2、SEND、Define-XML 2.1、SAS Transport v5 (XPT)

## 主要交付物

| 交付物 | 位置 | 说明 |
| --- | --- | --- |
| 设计方案 V2.0（深化版，权威版本） | `stage1/final_draft_v2.md` | 10 章、48 个 H3、239 个 H4，含 10.3 待完善事项与 10.4 免责声明 |
| 设计方案 V1.0 | `stage1/final_draft.md` | 首版总体设计（21,366 字，10 章 46 个 H3） |
| 分章深化稿 | `stage1/deepened/chapter_*.md` | 11 个任务单元并行深化的分章产出，供逐章追溯 |
| 排版稿（网页） | `stage2/formatted-business-modern-v2.html` | 商务现代风模板排版，V2.0 对应版本 |
| 排版稿（网页，V1.0） | `stage2/formatted-business-modern.html` | V1.0 对应版本 |
| 设计取值表 | `stage2/design_tokens.json` | 颜色、字体、字号、间距、圆角等界面最小取值单位 |
| Word 交付稿 | `stage3/定量药理学工作台技术方案（总体设计·功能级细化）.docx`、`stage3/...V2.0.docx`、`stage3/...docx` | 提交/评审用正式文档；技术方案 Word 稿 59 页，由 `scripts/techdoc/md2docx.py` 从 Markdown 生成 |
| 实施工作计划（Excel） | `定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx` | 11 张表：WBS 任务总表（101 任务 / 42 列含 M1–M24 甘特）、AI 能力规划、里程碑与验收、波次交付物、团队分工矩阵（41 人）、风险与应对、AI-引擎融合、资源需求、数据来源等 |
| 开发计划（执行视图） | `notes/定量药理学工作台-开发计划.md` | 由 `scripts/gen_devplan.py` 从 Excel 生成：**多智能体组织（8 个引擎 + 7 个支撑智能体，每个引擎一个智能体）**、智能体之间的硬前置与联合规则、关键链与并行块、101 项任务按执行顺序重排（30 个工作包）、质量门与里程碑、开工清单、TODO 板（计划树）映射 |
| 技术方案（总体设计 · 功能级细化） | `notes/定量药理学工作台技术方案.md` | 95 个功能点逐条卡片化（做什么／输入→处理→输出／数据与接口／异常与边界／留痕与合规／落点），含 8 个引擎技术设计与验证指标、AI 能力、接口与平台底座、实施映射与风险；由 `scripts/techdoc/assemble.py` 从 `scripts/techdoc/` 片段拼装 |
| 技术方案实施工作计划 | `notes/定量药理学工作台技术方案实施工作计划.md`、`定量药理学工作台技术方案实施工作计划.xlsx` | 按技术方案 V2.0 拆出的派工计划：111 项任务（95 功能点 + 10 引擎 + 6 验证）＋ 323 条执行级子步骤；任务带主责/协作智能体、波次、前置、交付物、验收判据、质量门、可回溯到《开发计划》的设计任务号；由 `scripts/techdoc/gen_workplan.py` 从 V2.0 docx 生成 |
| 应用服务层代码（S1 场景链首段已通） | `src/pmx/`、`tests/`、`infra/ci/` | 治理域（GOV-01/02/06）＋ 项目域（PRJ-01/02/03）＋ 接口层（API-01/03）＋ **数据抽取域（EXT-01/02/03/05：XPT/CSV/Excel 导入、分片断点续传、质量校验规则集）** ＋ **数据集域（DAT-01/03：版本只增不改、跨项目拦截、QG2 双签锁库）**；**逐条断言技术方案验收标准**（用例数、路由数见 `docs/STATS.md`）；本地门禁 `infra/ci/check.ps1`（测试＋许可证白名单＋装配冒烟） |
| 第三方组件清单（逐个归集） | `notes/定量药理学工作台-第三方组件清单.md`、`定量药理学工作台-第三方组件清单.csv`、`infra/ci/components.json` | 把 V2.1 里出现的第三方组件逐个归集为 28 项：允许的基础设施 17、仅作对标基准 4（NONMEM/nlmixr/SciPy/SUNDIALS，只用来对答案）、禁止 2（商业数值库、外部 AI API）、对外接口支持 1（R 是客户端语言不是依赖）、文档未点名的缺口 4；「出处」列由脚本扫描文档自动带出；由 `scripts/techdoc/gen_components.py` 生成，门禁 `license_gate.py` 据此拦截未登记依赖 |
| 算法出处与参考实现依赖 | `notes/定量药理学工作台-算法出处与参考实现依赖.md`、`定量药理学工作台-算法出处与参考实现依赖.csv` | 逐引擎（NCA/NLME/共享内核/优化/PBPK/PBBM/贝叶斯/QSP及三个组合覆盖域）列出 23 条算法的原始文献、公开参考实现及其依赖、自研判定；每条标「已核对（附链接）」或「通行认知（待核对原文）」，前者 8 条；由 `scripts/techdoc/gen_algorithm_sources.py` 生成 |
| AI 网关（口径变更后新增） | `src/pmx/ai/gateway.py`、`tests/test_ai_gateway.py` | 外部通用大模型 API 的唯一出入口：数据出站分级（受控/患者数据禁出站）、调用留痕（模型标识+提示词哈希+响应哈希+用量）、输出一律标 AI 初稿；10 个用例。OCR 走 PaddleOCR（Apache-2.0，本地推理、数据不出站），识别结果须四眼复核后才进标准层 |
| 前端设计说明 | `docs/前端设计说明.md` | 写界面前的**设计判断与取值表**：技能适配声明（仪表盘不在 design-taste-frontend 适用范围内，改用 IBM Carbon 企业系统）、三个旋钮取值（2/2/8）、Carbon token 取值表、首批一屏的信息架构、禁单与验收方式（Playwright 截图两轮） |
| 开发说明 | `docs/开发说明.md` | 五分钟跑起来、已实现清单（对任务编号）、本地与生产的差异、卡在环境上的任务、按 V2.1 §7.7/S1 排的下一批 |

## 目录结构

```
pmx-workbench/
├── params/                     # 项目参数卡与检索参数（跨章一致性的唯一事实源）
│   ├── project-card-v2.md      # 参数卡 V2.0：约束、指标、验收基线、章节索引
│   ├── topic.yaml              # 主题理解：文档类型、读者、核心论点、约束
│   └── deep-research.yaml      # 前期调研参数
├── research/                   # 前期调研笔记
├── stage1/                     # 第一阶段：Markdown 正文
│   ├── final_draft.md          #   V1.0 终稿
│   ├── final_draft_v2.md       #   V2.0 深化终稿（权威版本）
│   └── deepened/               #   分章深化稿 + 版本头
├── stage2/                     # 第二阶段：网页排版稿与设计取值表
│   └── intermediate/           #   中间产物
├── stage3/                     # 第三阶段：Word 交付稿
├── notes/                      # 开发计划与项目笔记
│   └── 定量药理学工作台-开发计划.md   # 执行视图（由 scripts/gen_devplan.py 生成）
├── scripts/gen_html_v2.py      # 由 Markdown 生成 V2.0 网页稿（CSS 复用模板，零漂移）
├── scripts/gen_devplan.py      # 由 Excel 生成《开发计划》（唯一事实源仍是 Excel）
├── .定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.ref/
│                               # Excel 工作计划的构建与校验脚本：
│                               #   build.py / wbs_data_p1-p3.py（数据源）
│                               #   append_sheets.py（增量追加 3 张表）
│                               #   verify_build.py / verify_append.py（结构校验）
├── pipeline-state.yaml         # 流水线状态台账：各阶段状态、产出路径、校验结论
└── 定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx
```

## 文档状态

- V2.0 设计方案经两轮审核：第 1 轮 **REVISE**（5 项必须修改），修订后第 2 轮 **PASS**（8 项修订全部落实、无新问题，24 处交叉引用无断链、数值一致性全过）。
- V1.0 的事实、数据与表格在 V2.0 中逐字保留（207→208 行表格比对仅差域计数修正与版本元信息）。
- Excel 工作计划：131 个公式经第二层引擎注入缓存值，**0 错误**；结构校验 8 项全过。
- 全稿共 12 处 `[待填写]` 占位，均为部署期标定值（留存年限、告警阈值、算力规格、人月分配等），非事实缺口，位置见 10.3.1 附表。

## 阅读顺序

1. `stage1/final_draft_v2.md` — 先读第 1 章（背景、目标、原则、术语）与第 2 章（总体架构）
2. `params/project-card-v2.md` — 掌握硬约束与验收基线，再读具体章节
3. `定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx` — 看排期、人力与交付物
4. `stage3/` 下的 Word 稿 — 评审、签字、归档场景

## 本地环境

- Git 仓库以 `main` 为默认分支
- `scripts/` 与 `.ref/` 下的脚本为 Python 3；Excel 构建依赖 openpyxl / XlsxWriter
- 网页稿为单文件 HTML，双击即可在浏览器打开

## 许可与保密

本仓库为私有仓库，内容属于内部技术方案，未经授权不得外传或公开。
