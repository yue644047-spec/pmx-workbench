# pmx-workbench · 定量药理学 AI 工作台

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
| Word 交付稿 | `stage3/...V2.0.docx`、`stage3/...docx` | 提交/评审用正式文档 |
| 实施工作计划（Excel） | `定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx` | 11 张表：WBS 任务总表（101 任务 / 42 列含 M1–M24 甘特）、AI 能力规划、里程碑与验收、波次交付物、团队分工矩阵（41 人）、风险与应对、AI-引擎融合、资源需求、数据来源等 |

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
├── scripts/gen_html_v2.py      # 由 Markdown 生成 V2.0 网页稿（CSS 复用模板，零漂移）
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
