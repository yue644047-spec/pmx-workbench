# -*- coding: utf-8 -*-
"""从 Excel 工作计划生成《开发计划》Markdown。

唯一事实源：`定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx`
（WBS 任务总表 / 里程碑与验收 / 波次交付物 / 风险与应对），
质量门定义取自 `stage1/final_draft_v2.md` 5.4 节。

改了 Excel 后重跑本脚本即可刷新计划；不要手改生成的 Markdown 里的表格。

用法：
    python scripts/gen_devplan.py
"""

from __future__ import annotations

import re
from collections import OrderedDict, defaultdict
from datetime import date
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
XLSX = ROOT / "定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx"
OUT = ROOT / "notes" / "定量药理学工作台-开发计划.md"

# 工作包的人工执行顺序（同一波次内从上到下就是建议的开工顺序）。
# 排序依据：依赖就绪时间 + 交付物收口时间。跟 Excel 的行顺序不同，Excel 是按 WBS 编号排的。
PACKAGE_ORDER = OrderedDict([
    ("P1", ["基础设施与CI/CD", "数据平台", "治理底座", "NCA 引擎",
            "数据导入与标准层", "AI基础设施与数据准备", "P1支撑与验证"]),
    ("P2", ["求解器共享内核", "NLME 引擎", "PBPK 基础版", "SDK",
            "报告引擎", "质量门贯通", "智能文档处理(IDP)", "AI 辅助建模"]),
    ("P3", ["PBPK 完善版", "PBBM 引擎", "贝叶斯引擎", "QSP 基础版",
            "LLM 与知识平台", "AI 辅助分析与报告"]),
    ("P4", ["优化算法库", "注册申报服务", "QSP 完善版", "SDK 生态",
            "平台运营化", "AI 能力运营化", "整体验证"]),
    ("跨波次", ["项目管理", "组织保障"]),
])

# 多智能体组织：8 个引擎智能体 + 7 个支撑智能体，把 101 项任务一项不重不漏地分完。
# items = 该智能体在 TODO 板上的条目（队列内从上到下就是执行顺序），一条 = 一段可独立验收的活。
AGENTS = [
    dict(key="core", short="core", name="引擎平台与共享内核", chapter="4.1 / 4.8",
         owns="引擎注册与调度、版本化与复现三要素、ODE/DAE 共享内核（RK4/DOP853、BDF/Radau IIA、事件处理、自动微分）、求解器基准套件",
         handoff="引擎注册机制与统一任务模型；共享数值内核；纳入 CI 的求解器基准回归",
         codes=["1.5.1", "2.1.1", "2.1.2", "2.1.3", "2.1.4", "2.1.5", "2.6.2"],
         items=[("P1 引擎框架与注册机制", ["1.5.1"]),
                ("P2 共享内核与求解器基准套件", ["2.1.1", "2.1.2", "2.1.3", "2.1.4", "2.1.5", "2.6.2"])]),
    dict(key="nca", short="NCA", name="NCA 引擎", chapter="4.2",
         owns="非房室分析：Cmax/Tmax/AUC/λz/CL/Vss 等分析项、稀疏采样与分组统计、质量校验",
         handoff="NCA 数值内核（C++20）+ pybind11 封装 + 基准验证报告（参数偏差 ≤1%）",
         codes=["1.5.2", "1.5.3", "1.5.4"],
         items=[("P1 NCA 引擎与基准验证", ["1.5.2", "1.5.3", "1.5.4"])]),
    dict(key="nlme", short="NLME", name="NLME 引擎", chapter="4.3",
         owns="群体药动学：数据集与结构模型、FO/FOCE/FOCE-I/SAEM、协变量自动筛选、诊断体系（CWRES/NPDE/VPC）、剖面与 bootstrap 置信区间",
         handoff="NLME 全栈引擎 + 基准验证报告（参数 ≤5%、OFV ≤1 单位；1000 个体/5000 观测 ≤5 分钟）",
         codes=["2.2.1", "2.2.2", "2.2.3", "2.2.4", "2.2.5", "2.2.6", "2.2.7"],
         items=[("P2 NLME 数据模型与估计方法", ["2.2.1", "2.2.2"]),
                ("P2 NLME 鲁棒通道、诊断与基准验证", ["2.2.3", "2.2.4", "2.2.5", "2.2.6", "2.2.7"])]),
    dict(key="pbpk", short="PBPK", name="PBPK 引擎", chapter="4.4",
         owns="生理药代动力学：生理参数库（五物种）、Rodgers-Rowland 分配与 well-stirred 代谢、Pb 分配、酶动力学、种属外推与虚拟人群",
         handoff="PBPK 基础版与完善版引擎 + 两份基准验证报告（AUC ≤15%；24 小时模拟 ≤30 秒）",
         codes=["2.3.1", "2.3.2", "2.3.3", "2.3.4", "3.1.1", "3.1.2", "3.1.3", "3.1.4"],
         items=[("P2 PBPK 基础版与基准验证", ["2.3.1", "2.3.2", "2.3.3", "2.3.4"]),
                ("P3 PBPK 完善版与基准验证", ["3.1.1", "3.1.2", "3.1.3", "3.1.4"])]),
    dict(key="pbbm", short="PBBM", name="PBBM 引擎", chapter="4.5",
         owns="生理生物药剂学模型：ACAT 吸收、溶出动力学与粒径参数化、IVIVC/IVIVR",
         handoff="PBBM 引擎 + 基准验证报告（ACAT/溶出/IVIVC 全链路复现）",
         codes=["3.2.1", "3.2.2", "3.2.3", "3.2.4"],
         items=[("P3 PBBM 引擎与基准验证", ["3.2.1", "3.2.2", "3.2.3", "3.2.4"])]),
    dict(key="bayes", short="贝叶斯", name="贝叶斯统计引擎", chapter="4.6",
         owns="经验贝叶斯先验（MAP）、MCMC 采样（MH/Gibbs/HMC-NUTS）、收敛诊断、TDM 个体化与贝叶斯自适应给药",
         handoff="贝叶斯引擎 + 基准验证报告（TDM 案例对标文献）",
         codes=["3.3.1", "3.3.2", "3.3.3", "3.3.4"],
         items=[("P3 贝叶斯引擎与基准验证", ["3.3.1", "3.3.2", "3.3.3", "3.3.4"])]),
    dict(key="qsp", short="QSP", name="QSP 引擎", chapter="4.7",
         owns="定量系统药理学：ODE 机制网络、离散事件注入、模型库、与 PopPK 级联模拟、灵敏度分析、免疫-肿瘤互作与通路模板库",
         handoff="QSP 基础版与完善版 + 上线验收（1000 次个体模拟并行 ≤30 分钟）",
         codes=["3.4.1", "3.4.2", "3.4.3", "3.4.4", "4.1.1", "4.1.2"],
         items=[("P3 QSP 基础版与上线验收", ["3.4.1", "3.4.2", "3.4.3", "3.4.4"]),
                ("P4 QSP 完善版", ["4.1.1", "4.1.2"])]),
    dict(key="optim", short="优化", name="参数估计与优化算法库", chapter="4.9",
         owns="统一算法抽象接口、局部/全局优化、多起点策略、贝叶斯优化与 DoE、不确定度量化（UQ）",
         handoff="优化算法库 + 基准对标报告（公开基准问题集）",
         codes=["4.2.1", "4.2.2", "4.2.3"],
         items=[("P4 参数估计与优化算法库", ["4.2.1", "4.2.2", "4.2.3"])]),
    dict(key="platform", short="平台", name="平台与基础设施（支撑）", chapter="2.5 / 3.3 / 7.x",
         owns="Kubernetes 四环境、CI/CD 与制品库、可观测性、密钥与安全基线、PostgreSQL/MinIO 数据平台与备份、前端控制台骨架、P4 运营化（SLO、备份演练）",
         handoff="DEV/TEST/VAL/PROD 四环境与流水线；数据平台与备份恢复能力；前端控制台骨架",
         codes=["1.1.1", "1.1.2", "1.1.3", "1.1.4", "1.2.1", "1.2.2", "1.2.3", "1.6.3", "4.5.1", "4.5.2"],
         items=[("P1 基础设施与 CI/CD", ["1.1.1", "1.1.2", "1.1.3", "1.1.4"]),
                ("P1 数据平台与前端控制台骨架", ["1.2.1", "1.2.2", "1.2.3", "1.6.3"]),
                ("P4 SLO 监控与备份恢复例行化", ["4.5.1", "4.5.2"])]),
    dict(key="data", short="数据", name="数据与 CDISC 标准（支撑）", chapter="3.4 / 6.4",
         owns="XPT/CSV/Excel 导入服务、SDTM v2.1 标准层与映射向导、数据质量校验规则集、P4 注册申报（Define-XML 2.1、XSD 校验、申报包组装）",
         handoff="导入与标准化链路 + 校验报告；Define-XML 生成与申报包递交记录",
         codes=["1.3.1", "1.3.2", "1.3.3", "4.3.1", "4.3.2", "4.3.3"],
         items=[("P1 数据导入与 CDISC 标准层", ["1.3.1", "1.3.2", "1.3.3"]),
                ("P4 注册申报服务", ["4.3.1", "4.3.2", "4.3.3"])]),
    dict(key="gov", short="治理", name="治理与合规底座（支撑）", chapter="5.1–5.4",
         owns="RBAC/ABAC、四眼原则工作流、电子签名（Part 11 四要素）、审计追踪（哈希链）、QG0–QG2、QG3–QG6 贯通、P4 审计例行审查与年度合规自查",
         handoff="治理底座 + 质量门状态机（未放行不可流转）；审计与自查机制",
         codes=["1.4.1", "1.4.2", "1.4.3", "1.4.4", "1.4.5", "1.4.6", "2.6.1", "4.5.3", "4.5.4"],
         items=[("P1 治理底座与 QG0–QG2", ["1.4.1", "1.4.2", "1.4.3", "1.4.4", "1.4.5", "1.4.6"]),
                ("P2 质量门 QG3–QG6 贯通", ["2.6.1"]),
                ("P4 审计例行审查与年度合规自查", ["4.5.3", "4.5.4"])]),
    dict(key="ai", short="AI", name="AI 能力（支撑）", chapter="4.10 / 智能文档与 LLM 规划",
         owns="GPU 节点池与 MLOps、AI 数据集与模型治理、IDP（OCR+NER+人工复核）、AI 辅助建模（初值估计/异常检测/结构推荐）、LLM 知识平台与 RAG、报告智能起草与申报校验、P4 AI 能力运营化",
         handoff="自部署 AI 能力栈（不调外部 API）+ 数据合规与四眼复核接入",
         codes=["1.7.1", "1.7.2", "1.7.3", "1.7.4", "2.7.1", "2.7.2", "2.7.3", "2.8.1", "2.8.2", "2.8.3",
                "3.5.1", "3.5.2", "3.5.3", "3.6.1", "3.6.2", "4.7.1", "4.7.2", "4.7.3", "4.7.4"],
         items=[("P1 AI 基础设施与数据集", ["1.7.1", "1.7.2", "1.7.3", "1.7.4"]),
                ("P2 IDP 与 AI 辅助建模", ["2.7.1", "2.7.2", "2.7.3", "2.8.1", "2.8.2", "2.8.3"]),
                ("P3 LLM 知识平台与 AI 辅助报告", ["3.5.1", "3.5.2", "3.5.3", "3.6.1", "3.6.2"]),
                ("P4 AI 能力运营化", ["4.7.1", "4.7.2", "4.7.3", "4.7.4"])]),
    dict(key="report-sdk", short="报告SDK", name="报告引擎与 SDK（支撑）", chapter="5.4 / 6.2 / 6.3",
         owns="报告模板引擎与 PDF 导出（QG6）、Python/R SDK、P4 SDK 能力对齐与开发者门户",
         handoff="报告引擎与归档格式；Python/R SDK 与统一公共测试套件",
         codes=["2.4.1", "2.4.2", "2.5.1", "2.5.2", "4.4.1", "4.4.2"],
         items=[("P2 报告引擎", ["2.4.1", "2.4.2"]),
                ("P2 Python/R SDK", ["2.5.1", "2.5.2"]),
                ("P4 SDK 生态与开发者门户", ["4.4.1", "4.4.2"])]),
    dict(key="qa", short="QA", name="验证与基准（支撑）", chapter="4.10 / 9.2",
         owns="基准数据集库（来源文献+预期结果+容差元数据）、CSV 验证计划与 VAL 环境 IQ、平台整体验证 PQ 与上线评审",
         handoff="全平台共享的基准数据集库与容差口径；IQ/PQ 验证证据；独立复核各引擎的验证报告",
         codes=["1.6.1", "1.6.2", "4.6.1", "4.6.2"],
         items=[("P1 基准数据集库首批入库", ["1.6.1"]),
                ("P1 CSV 验证计划与 VAL 环境 IQ", ["1.6.2"]),
                ("P4 平台整体验证 PQ 与上线评审", ["4.6.1", "4.6.2"])]),
    dict(key="pm", short="PM", name="项目管理与组织（支撑）", chapter="8.3 / 8.4",
         owns="波次推进与里程碑评审组织、需求与变更控制、交叉培养与 AB 角、外部合作、团队结对实训",
         handoff="里程碑评审记录与变更控制流程；关键岗位 AB 角覆盖",
         codes=["0.1.1", "0.1.2", "0.2.1", "0.2.2", "1.6.4"],
         items=[("贯穿全程：波次推进、变更控制与结对实训", ["0.1.1", "0.1.2", "0.2.1", "0.2.2", "1.6.4"])]),
]

WAVE_TITLE = {
    "P1": "P1 底座期", "P2": "P2 核心建模期", "P3": "P3 高级模型期",
    "P4": "P4 生态与申报期", "跨波次": "跨波次",
}
WAVE_SPAN = {"P1": "第 1–6 月", "P2": "第 7–12 月", "P3": "第 13–18 月",
             "P4": "第 19–24 月", "跨波次": "贯穿第 1–24 月"}
WAVE_THEME = {"P1": "底座 + 数据平台 + NCA", "P2": "核心建模引擎",
              "P3": "高级模型", "P4": "生态与申报", "跨波次": "项目管理与组织保障"}

QG = [
    ("QG0", "立项审批", "项目立项材料齐备，项目负责人与合规责任人到位"),
    ("QG1", "分析计划审批", "分析计划（SAP）经四眼原则签署，统计方法预设声明完整"),
    ("QG2", "数据就绪（锁库）", "数据集通过全部数据质量校验规则，锁库申请经数据管理员与项目负责人双签"),
    ("QG3", "模型构建评审", "模型定义文件齐备，结构模型与协变量假设有据，复现三要素登记完整"),
    ("QG4", "模型验证评审", "引擎基准验证报告 + 模型诊断（VPC/NPDE/参数合理性）全部通过，参数置信区间已评估"),
    ("QG5", "分析结果评审", "分析结果与预设分析计划一致，偏离均有说明并经复核"),
    ("QG6", "报告审批", "报告经复核人复核 + 批准人电子签名，报告数据与 L3 分析层一致"),
    ("QG7", "归档与受控发布", "全部产物（数据/模型/运行/报告）归档锁定，发布范围经审批"),
]

DASH = "—"


def cell(v) -> str:
    if v is None:
        return ""
    return str(v).replace("\n", " ").strip()


def load():
    wb = openpyxl.load_workbook(XLSX)
    ws = wb["WBS任务总表"]
    hdr = [cell(c.value) for c in ws[2]]
    ix = {h: i for i, h in enumerate(hdr)}
    tasks = OrderedDict()
    for row in ws.iter_rows(min_row=3, values_only=True):
        if row[0] is None:
            continue
        raw = cell(row[ix["前置任务"]])
        deps = [] if raw in ("", DASH) else [d.strip() for d in re.split(r"[,，/]", raw) if d.strip()]
        code = cell(row[ix["WBS编号"]])
        tasks[code] = dict(
            code=code,
            wave=cell(row[ix["波次"]]),
            pkg=cell(row[ix["工作包"]]),
            name=cell(row[ix["任务名称"]]),
            out=cell(row[ix["交付物/产出"]]),
            deps=deps,
            owner=cell(row[ix["负责人"]]),
            helpers=cell(row[ix["协作人"]]),
            start=int(row[ix["开始月"]]),
            end=int(row[ix["结束月"]]),
            acc=cell(row[ix["验收标准"]]),
            qg=cell(row[ix["质量门"]]),
            pri=cell(row[ix["优先级"]]),
            ai=cell(row[ix["AI融入"]]),
            note=cell(row[ix["备注"]]),
        )

    milestones = []
    for row in wb["里程碑与验收"].iter_rows(min_row=3, values_only=True):
        if row[0] is None:
            continue
        milestones.append([cell(c) for c in row])

    deliverables = []
    for row in wb["波次交付物"].iter_rows(min_row=3, values_only=True):
        if row[0] is None:
            continue
        deliverables.append([cell(c) for c in row])

    risks = []
    for row in wb["风险与应对"].iter_rows(min_row=3, values_only=True):
        if row[0] is None:
            continue
        risks.append([cell(c) for c in row])
    return tasks, milestones, deliverables, risks


def dur(t) -> int:
    return t["end"] - t["start"] + 1


def span(t) -> str:
    return f"第 {t['start']} 月" if t["start"] == t["end"] else f"第 {t['start']}–{t['end']} 月"


def compact(codes) -> str:
    """['2.1.1','2.1.2','3.1.1'] → '2.1.1–2.1.2、3.1.1'。"""
    groups = []
    for c in sorted(codes, key=key):
        head = ".".join(c.split(".")[:2])
        if groups and groups[-1][0] == head:
            groups[-1][1].append(c)
        else:
            groups.append((head, [c]))
    out = []
    for _, cs in groups:
        out.append(cs[0] if len(cs) == 1 else f"{cs[0]}–{cs[-1]}")
    return "、".join(out)


def gate_label(tasks, codes) -> str:
    """把一批任务的「质量门」列合成一个标签，去掉被区间覆盖的单点（QG0/QG1/QG2 → QG0–QG2）。"""
    gs = []
    for c in codes:
        for g in re.split(r"[/、]", tasks[c]["qg"]):
            g = g.strip()
            if g and g != DASH and g not in gs:
                gs.append(g)
    rngs = [g for g in gs if "–" in g]

    def covered(g: str) -> bool:
        for r in rngs:
            a, b = r.split("–")
            if len(a) == len(g) == 3 and a[:2] == g[:2] == b[:2] and a <= g <= b:
                return True
        return False

    gs = [g for g in gs if "–" in g or not covered(g)]
    gs.sort()
    return "、".join(gs) or DASH


def expand_range(spec: str) -> list[str]:
    """把 '1.1.1–1.1.4' / '2.6.1' 这类口径展开成 WBS 编号列表。"""
    out = []
    for part in re.split(r"[、,，;；/]", spec):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\d+\.\d+\.\d+)\s*[–\-~至]\s*(\d+\.\d+\.\d+)$", part)
        if m:
            a, b = m.group(1), m.group(2)
            head = ".".join(a.split(".")[:2])
            for i in range(int(a.split(".")[2]), int(b.split(".")[2]) + 1):
                out.append(f"{head}.{i}")
        else:
            out.append(part)
    return out


def key(code: str):
    return tuple(int(x) for x in code.split("."))


def longest_chain(tasks) -> list[str]:
    """依赖驱动的最长链（不依赖 Excel 的月份列，只看前置关系与工期）。

    longest[c] = 工期(c) + max(longest[后继])，取最大的一条。
    """
    pool = {c: t for c, t in tasks.items() if t["wave"] != "跨波次"}
    succ = defaultdict(list)
    for c, t in pool.items():
        for d in t["deps"]:
            if d in pool:
                succ[d].append(c)

    memo: dict[str, tuple[int, list[str]]] = {}

    def walk(code: str) -> tuple[int, list[str]]:
        if code in memo:
            return memo[code]
        best, path = dur(pool[code]), [code]
        memo[code] = (best, path)  # 防环占位；本图无环
        for nxt in succ[code]:
            sub, sub_path = walk(nxt)
            if dur(pool[code]) + sub > best:
                best, path = dur(pool[code]) + sub, [code] + sub_path
        memo[code] = (best, path)
        return memo[code]

    return max((walk(c)[1] for c in pool), key=lambda p: sum(dur(pool[c]) for c in p))


def build() -> str:
    tasks, milestones, deliverables, risks = load()
    all_codes = list(tasks)
    by_pkg = defaultdict(list)
    for c in all_codes:
        by_pkg[(tasks[c]["wave"], tasks[c]["pkg"])].append(c)

    deliv_of = {}
    for code, wave, cat, name, content, linked, qg, status in [d for d in deliverables]:
        for c in expand_range(linked):
            if c in tasks:
                deliv_of.setdefault(c, []).append(code)

    chain = longest_chain(tasks)
    L = []
    add = L.append

    # ---------- 文档头 ----------
    add("---")
    add("project: 定量药理学工作台")
    add("workspace: D:\\app\\pmx-workbench")
    add("doc: 开发计划")
    add("version: v1.0")
    add(f"generated_at: {date.today().isoformat()}")
    add("generator: scripts/gen_devplan.py")
    add("source: 定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx（101 项任务）+ stage1/final_draft_v2.md（质量门 5.4）")
    add("status: 待开工")
    add("---")
    add("")
    add("# 定量药理学 AI 工作台 · 开发计划")
    add("")
    add("> 本文件的表格由 `scripts/gen_devplan.py` 从 Excel 工作计划生成。"
        "任务口径、工期、验收标准以 Excel 为准；改了 Excel 后重跑脚本，不要手改下表。")
    add("")

    # ---------- 0. 一页读懂 ----------
    wave_count = {w: len([c for c in all_codes if tasks[c]["wave"] == w]) for w in PACKAGE_ORDER}
    n_pkg = sum(len(v) for v in PACKAGE_ORDER.values())
    add("## 0. 一页读懂")
    add("")
    add(f"**→ 规模。** 24 个月，4 个波次（P1 底座 → P2 核心引擎 → P3 高级模型 → P4 生态），"
        f"{len(all_codes)} 项任务，{n_pkg} 个工作包，41 人。")
    add("")
    add("**→ 现在的位置。** 设计方案 V2.0 已两轮审核通过，Excel 工作计划已建；"
        "**代码一行未写**，本仓库目前只有设计文档与计划文档。")
    add("")
    add("**→ 最紧的一条链。** " + " → ".join(f"`{c}`" for c in chain) +
        f"，合计 {sum(dur(tasks[c]) for c in chain)} 个月工期，扣住 "
        f"第 {tasks[chain[0]]['start']} 月到第 {tasks[chain[-1]]['end']} 月。"
        "这条链上任何一项滑期，它下游的里程碑直接推迟。明细见第 4.1 节。")
    add("")
    first_month = sorted([c for c in all_codes
                          if not [d for d in tasks[c]["deps"] if d in tasks] and tasks[c]["start"] == 1],
                         key=key)
    add(f"**→ 第 1 个月能动的。** {len(first_month)} 项任务没有前置，第 1 月即可开工；"
        "其中 `1.1.1`（Kubernetes 四套环境）与 `1.5.1`（引擎框架）是后面几乎所有任务的地基。")
    add("")
    add("**→ 待你拍板的三件事。** 第 1 月对应哪个日历月；12 处 `[待填写]` 标定值；"
        "P1 第 1 月人力是否到岗。见第 9 节。")
    add("")

    # ---------- 1. 组织方式：每个引擎一个智能体 ----------
    agent_of = {}
    for a in AGENTS:
        for c in a["codes"]:
            agent_of[c] = a["key"]
    name_of = {}
    for a in AGENTS:
        # short 已经是 name 前缀时不再重复（NCA·NCA 引擎 → NCA 引擎）
        name_of[a["key"]] = a["name"] if a["name"].startswith(a["short"]) else f"{a['short']}·{a['name']}"
    missing = [c for c in all_codes if c not in agent_of]
    dup = [c for c in all_codes if sum(c in a["codes"] for a in AGENTS) > 1]
    if missing or dup:
        raise SystemExit(f"智能体分派有误 —— 未认领 {missing}，重复认领 {dup}")
    engine_agents = [a for a in AGENTS if a["key"] not in
                     ("platform", "data", "gov", "ai", "report-sdk", "qa", "pm")]

    add("## 1. 组织方式：每个引擎一个智能体")
    add("")
    add(f"**→ 一句话。** {len(engine_agents)} 个自研引擎各配一个智能体，谁管哪个引擎、交什么、"
        "谁验收全部写死；再加 "
        f"{len(AGENTS) - len(engine_agents)} 个支撑智能体承接非引擎的能力域 —— "
        f"{len(all_codes)} 项任务一项不重不漏。")
    add("")
    add("**→ 智能体是施工队，不是替人。** 智能体干的是写代码、跑基准、出验证报告这类推进工作；"
        "接口变更、质量门放行、里程碑评审仍是 41 人团队与技术委员会的职责，QG0–QG7 的判据不变。")
    add("")
    add("**→ 分工表。**")
    add("")
    add("| # | 智能体 | 管什么 | 设计章 | 负责 WBS | 上游智能体 | 交接物 | 门 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for i, a in enumerate(AGENTS, 1):
        ups = []
        for c in a["codes"]:
            for d in tasks[c]["deps"]:
                if d in tasks and agent_of.get(d) != a["key"] and name_of[agent_of[d]] not in ups:
                    ups.append(name_of[agent_of[d]])
        gates = gate_label(tasks, a["codes"])
        add(f"| {i} | {name_of[a['key']]} | {a['owns']} | {a['chapter']} | {compact(a['codes'])} | "
            f"{'、'.join(ups) or '—'} | {a['handoff']} | {gates} |")
    add("")

    add("### 1.1 智能体之间的硬前置（谁必须等谁）")
    add("")
    add("下表由 Excel 的前置列直接算出，一行是一对「上游 → 下游」。"
        "同一对里最多列 4 条具体任务，其余同源。")
    add("")
    add("| 上游智能体 | 下游智能体 | 具体前置（上游任务 → 下游任务） |")
    add("| --- | --- | --- |")
    edges = defaultdict(list)
    for c in all_codes:
        for d in tasks[c]["deps"]:
            if d in tasks and agent_of.get(d) != agent_of.get(c):
                edges[(agent_of[d], agent_of[c])].append(
                    f"{d} {tasks[d]['name']} → {c} {tasks[c]['name']}")
    for (u, v), items in sorted(edges.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        shown = "；".join(items[:4]) + ("；…" if len(items) > 4 else "")
        add(f"| {name_of[u]} | {name_of[v]} | {shown} |")
    add("")

    add("### 1.2 联合的五条规则")
    add("")
    add("**→ 一、接口先冻结。** 引擎对外的注册接口、任务模型、复现三要素由 core 智能体在 "
        "`1.5.1`（引擎框架）与 `2.1.5`（求解器基准套件）里定死；"
        "NCA 之外的引擎一律走共享内核求解，禁止各引擎自建求解器（否则 5 个引擎重复造同一块内核）。")
    add("")
    add("**→ 二、基准与容差共享。** 所有引擎的 QG4 验证都从 qa 智能体的 `1.6.1` 数据集库取数，"
        "容差标准事先书面约定；引擎智能体不能自己定容差、自己宣布达标。")
    add("")
    add("**→ 三、交叉验证。** 引擎智能体出自验报告，qa 智能体独立复核，技术委员会放行。"
        "四眼原则在 AI 多智能体下同样成立：同一个智能体不能既写引擎又签自己的验证。")
    add("")
    add("**→ 四、冲突仲裁。** 接口争议由 core 智能体 + 平台架构师裁决；"
        "模型口径争议由对应引擎智能体 + 药理学建模专家裁决。仲裁结论写回设计文档，不留口头约定。")
    add("")
    add("**→ 五、复现三要素强制。** 引擎版本 + 数据哈希 + 环境快照，缺一不进 QG4。")
    add("")

    add("### 1.3 一个引擎的完成定义（DoD）")
    add("")
    add("引擎智能体交付时必须同时交出这六样，缺一项就不算完成：")
    add("")
    add("1. **引擎已注册**：语义化版本号、可被任务调度识别，未通过验证的版本禁止承接正式任务。")
    add("2. **任务模型已接入**：可登记、可优先级排序、可断点续跑。")
    add("3. **基准验证报告**：对标公开文献数据集，各项容差达标，报告归档。")
    add("4. **输出与诊断齐全**：符合设计文档对应章节（4.2–4.9）规定的分析项与诊断图。")
    add("5. **复现三要素登记**：引擎版本 + 数据哈希 + 环境快照随任务归档。")
    add("6. **QG4 放行**：qa 智能体独立复核通过，技术委员会签认。")
    add("")

    add("### 1.4 启动时序（智能体什么时候能动手）")
    add("")
    add("智能体之间可以并行，但受上表的硬前置约束。按 Excel 排期，各自最早能起步的时点：")
    add("")
    for a in sorted(AGENTS, key=lambda a: (min(tasks[c]["start"] for c in a["codes"]), a["key"])):
        first = min(tasks[c]["start"] for c in a["codes"])
        last = max(tasks[c]["end"] for c in a["codes"])
        ups = [name_of[agent_of[d]] for c in a["codes"] for d in tasks[c]["deps"]
               if d in tasks and agent_of.get(d) != a["key"]]
        ups = list(dict.fromkeys(ups))
        wait = f"等 {'、'.join(ups)} 的交接物" if ups else "无前置，可直接起步"
        add(f"- **{a['short']}·{a['name']}** —— 第 {first}–{last} 月；{wait}")
    add("")

    # ---------- 2. 怎么用 ----------
    add("## 2. 这份计划怎么用")
    add("")
    add("四个视图，同一个事实源：")
    add("")
    add("**→ 视图 A · 组织方式**（第 1 节）：8 个引擎智能体 + 7 个支撑智能体，"
        "谁管哪个引擎、谁等谁、交什么、怎么验收。")
    add("")
    add("**→ 视图 B · 时间轴**（第 3 节）：按波次看节奏和每个波次的退出条件"
        "（一个波次做完、达到什么标准才算过关）。")
    add("")
    add("**→ 视图 C · 依赖与关键链**（第 4 节）：哪些任务卡着别人，哪些可以同时干。")
    add("")
    add("**→ 视图 D · 执行看板**（第 10 节）："
        f"{sum(len(a['items']) for a in AGENTS)} 条待办已写进 TODO 板，"
        "按「智能体＝队列、一段活＝条目」的树状结构排好顺序。")
    add("")

    # ---------- 2. 波次 ----------
    add("## 3. 四个波次")
    add("")
    add("| 波次 | 时间 | 主题 | 任务数 | 退出评审 | 质量门 |")
    add("| --- | --- | --- | --- | --- | --- |")
    ms_by_wave = {}
    for m in milestones:
        ms_by_wave[m[3]] = m
    for w in PACKAGE_ORDER:
        m = None
        for cand in milestones:
            if cand[3] == w:
                m = cand
                break
        if w == "跨波次":
            add(f"| 跨波次 | {WAVE_SPAN[w]} | {WAVE_THEME[w]} | {wave_count[w]} | 贯穿全程 | — |")
        else:
            add(f"| {WAVE_TITLE[w]} | {WAVE_SPAN[w]} | {WAVE_THEME[w]} | {wave_count[w]} | "
                f"{m[0]}（{m[2]}） | {m[5]} |")
    add("")
    for w in PACKAGE_ORDER:
        if w == "跨波次":
            continue
        m = next((cand for cand in milestones if cand[3] == w), None)
        if not m:
            continue
        add(f"### 3.{w[1]} {WAVE_TITLE[w]}：{WAVE_THEME[w]}")
        add("")
        add(f"**→ 退出条件。** {m[4]}")
        add("")
        add(f"**→ 评审方式。** {m[0]} 由{m[6]}逐项核验，证据为{m[7]}。")
        add("")
        ds = [d for d in deliverables if d[1] == w]
        add(f"**→ 本波交付物（{len(ds)} 项）。**")
        add("")
        add("| 编号 | 类别 | 交付物 | 关联任务 | 质量门 |")
        add("| --- | --- | --- | --- | --- |")
        for d in ds:
            add(f"| {d[0]} | {d[2]} | {d[3]} | {d[5]} | {d[6]} |")
        add("")
    add("跨波次的两条线（项目管理、组织保障）没有独立里程碑，条件是"
        "「每波次里程碑评审按计划执行」「关键岗位 AB 角覆盖」。")
    add("")

    # ---------- 3. 关键链 ----------
    add("## 4. 关键链与并行")
    add("")
    add("### 4.1 关键链：最长的一条依赖链")
    add("")
    waves_on_chain = "、".join(OrderedDict.fromkeys(tasks[c]["wave"] for c in chain))
    add(f"只看前置关系与工期（不看 Excel 的月份列），最长的一条链是下面 {len(chain)} 项，"
        f"跨 {waves_on_chain} 波次，合计 {sum(dur(tasks[c]) for c in chain)} 个月工期：")
    add("")
    add("| # | WBS | 任务 | 前置 | 起止月 | 工期 | 验收标准 |")
    add("| --- | --- | --- | --- | --- | --- | --- |")
    for i, c in enumerate(chain, 1):
        t = tasks[c]
        add(f"| {i} | {c} | {t['name']} | {'、'.join(t['deps']) or DASH} | "
            f"{span(t)} | {dur(t)} 月 | {t['acc']} |")
    add("")
    gaps = []
    for a, b in zip(chain, chain[1:]):
        if tasks[b]["start"] > tasks[a]["end"] + 1:
            gaps.append(f"`{a}` 收在第 {tasks[a]['end']} 月，`{b}` 却排在第 {tasks[b]['start']} 月开工")
    if gaps:
        add("**→ 链上有一处空档。** " + "；".join(gaps) +
            f"。若这不是刻意等波次启动，把 `{chain[1]}` 提前到第 {tasks[chain[0]]['end'] + 1} 月"
            "可以整体前移后面的验证报告。")
        add("")
    add(f"**→ 怎么用这条链。** 这 {len(chain)} 项任务的负责人、验证人力、算力优先级要保；"
        "其余任务可以临时抽人，这些不要。")
    add("")

    add("### 4.2 每个波次的并行块")
    add("")
    add("同一个波次内部，没有互相依赖的任务可以同时开工：")
    add("")
    for w in PACKAGE_ORDER:
        pool = [c for c in all_codes if tasks[c]["wave"] == w]
        starters = sorted([c for c in pool if not [d for d in tasks[c]["deps"] if d in pool]], key=key)
        add(f"- **{WAVE_TITLE[w]}**（{len(pool)} 项任务）：可并行起步 {len(starters)} 条 —— "
            + "、".join(f"{c} {tasks[c]['name']}" for c in starters))
    add("")

    add("### 4.3 跨波次的前置（最容易漏）")
    add("")
    add("| 任务 | 波次 | 起止月 | 前置 | 前置所在波次 |")
    add("| --- | --- | --- | --- | --- |")
    cross = []
    for c in all_codes:
        t = tasks[c]
        for d in t["deps"]:
            if d in tasks and tasks[d]["wave"] != t["wave"]:
                cross.append((c, d))
    for c, d in sorted(cross, key=lambda p: key(p[0])):
        t, p = tasks[c], tasks[d]
        add(f"| {c} {t['name']} | {t['wave']} | {span(t)} | "
            f"{d} {p['name']}（{p['wave']}，{span(p)}） | {p['wave']} |")
    add("")
    add(f"共 {len(cross)} 处跨波次前置。其中 P4 的 `4.3.1`（Define-XML 生成）"
        "前置是 P1 的 `1.3.2`（SDTM 映射向导）—— 第 19 月开工的活，扣在第 5 月交付的东西上。")
    add("")

    add("### 4.4 三个挤压点")
    add("")
    m18 = sorted([c for c in all_codes
                  if tasks[c]["wave"] == "P3" and "里程碑 M18" in (tasks[c]["note"] + tasks[c]["qg"])], key=key)
    add(f"**→ M18 一个月内收 4 份验证报告。** "
        + "、".join(f"`{c}`" for c in m18)
        + "。四份都要走 QG4 评审，同一批 QA 与建模专家审，排期上要错峰。")
    add("")
    p2_direct = [c for c in all_codes if tasks[c]["wave"] == "P2"
                 and any(tasks[d]["wave"] == "P1" for d in tasks[c]["deps"] if d in tasks)]
    add(f"**→ P2 有 {len(p2_direct)} 项任务直接扣在 P1 的交付上**（"
        + "、".join(f"`{c}`" for c in sorted(p2_direct, key=key))
        + f"），其余任务从这 {len(p2_direct)} 项往下接。P1 滑一个月，P2 整体后移，没有可提前启动的活。"
        "P1 的 `1.6.2`（验证计划与 VAL 环境 IQ）和 `1.6.1`（基准数据集）是 P2 是否顺的关键。")
    add("")
    add("**→ 第 4 季度（第 22–24 月）四件事同时收口。** `4.6.1` 平台整体验证（PQ）、"
        "`4.7.4` AI 专项合规自查、`4.5.4` 年度合规自查、`4.6.2` 上线评审都压在最后三个月。")
    add("")

    # ---------- 4. 工作包 ----------
    add("## 5. 工作包与执行顺序")
    add("")
    add(f"{n_pkg} 个工作包 / {len(all_codes)} 项任务。同一波次内按建议开工顺序排列。")
    add("")
    for wi, (w, pkgs) in enumerate(PACKAGE_ORDER.items(), 1):
        add(f"### {WAVE_TITLE[w]}（{WAVE_SPAN[w]}，{wave_count[w]} 项任务）")
        add("")
        for pi, pkg in enumerate(pkgs, 1):
            codes = sorted(by_pkg[(w, pkg)], key=key)
            if not codes:
                continue
            owners = []
            for c in codes:
                if tasks[c]["owner"] and tasks[c]["owner"] not in owners:
                    owners.append(tasks[c]["owner"])
            qgs = gate_label(tasks, codes)
            delivs = []
            for c in codes:
                for d in deliv_of.get(c, []):
                    if d not in delivs:
                        delivs.append(d)
            ai = "是" if any(tasks[c]["ai"] == "是" for c in codes) else "否"
            pkg_span = f"第 {min(tasks[c]['start'] for c in codes)}–{max(tasks[c]['end'] for c in codes)} 月"
            ext = []
            for c in codes:
                for d in tasks[c]["deps"]:
                    if d not in tasks:
                        continue
                    if tasks[d]["pkg"] != pkg:
                        tag = f"{d} {tasks[d]['pkg']}"
                        if tag not in ext:
                            ext.append(tag)
            add(f"#### {w}-{pi} {pkg}（{codes[0]}–{codes[-1]}）")
            add("")
            add(f"- **工期**：{pkg_span}　**负责角色**：{'、'.join(owners) or DASH}　"
                f"**质量门**：{qgs}　**AI 融入**：{ai}")
            add(f"- **交付物**：{'、'.join(delivs) or '—（Excel 波次交付物表未登记）'}")
            add(f"- **包外前置**：{'、'.join(ext) or '无（波次内可起步）'}")
            add("")
            add("| WBS | 任务 | 前置 | 起止月 | 工期 | 验收标准 |")
            add("| --- | --- | --- | --- | --- | --- |")
            for c in codes:
                t = tasks[c]
                deps = "、".join(t["deps"]) or DASH
                add(f"| {c} | {t['name']} | {deps} | {span(t)} | {dur(t)} 月 | {t['acc']} |")
            add("")

    # ---------- 5. 质量门与里程碑 ----------
    add("## 6. 质量门与里程碑")
    add("")
    add("质量门（Gate：不放行就不许往下走）由系统实现，不是靠流程约定 —— "
        "未过 QG2 的数据集无法被运行服务引用，未过 QG6 的报告无法递交。")
    add("")
    add("| 门 | 名称 | 放行判据 |")
    add("| --- | --- | --- |")
    for g, name, crit in QG:
        add(f"| {g} | {name} | {crit} |")
    add("")
    add("| 里程碑 | 时点 | 波次 | 退出标准（最小可用能力集） | 质量门 | 评审方 |")
    add("| --- | --- | --- | --- | --- | --- |")
    for m in milestones:
        add(f"| {m[0]} {m[1]} | {m[2]} | {m[3]} | {m[4]} | {m[5]} | {m[6]} |")
    add("")

    # ---------- 6. 风险 ----------
    add(f"## 7. 风险与应对（{len(risks)} 项）")
    add("")
    add("| 编号 | 类别 | 风险 | 影响 | 缓解措施 | 关联任务 | 责任角色 |")
    add("| --- | --- | --- | --- | --- | --- | --- |")
    for r in risks:
        add(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]} |")
    add("")

    # ---------- 7. 开工清单 ----------
    reach = set()
    frontier = ["1.1.1"]
    while frontier:
        cur = frontier.pop()
        for c, t in tasks.items():
            if cur in t["deps"] and c not in reach:
                reach.add(c)
                frontier.append(c)
    dependents = len(reach)
    add("## 8. 开工清单（P1 第 1 个月）")
    add("")
    add("第 1 月没有前置、可以立刻铺开的任务：")
    add("")  
    add("| WBS | 波次 | 任务 | 负责人 | 起止月 | 验收标准 |")
    add("| --- | --- | --- | --- | --- | --- |")
    for c in first_month:
        t = tasks[c]
        add(f"| {c} | {t['wave']} | {t['name']} | {t['owner']} | {span(t)} | {t['acc']} |")
    add("")
    add("**第一周的三件事：**")
    add("")
    add("1. `1.1.1` Kubernetes 四套环境（DEV/TEST/VAL/PROD）开工 —— "
        f"Excel 前置列里直接或间接挂在它下面的有 {dependents} 项；"
        "环境不到位，IQ（安装确认）与四环境同构验证都无处落地。")
    add("2. `1.5.1` 引擎框架与注册机制开工 —— 全部自研引擎的骨架，决定 NCA 何时能开始。")
    add("3. `1.6.2` CSV 验证计划与 VAL 环境 IQ 的验证计划落到纸面 —— "
        "设计文档要求「验证计划与开发计划同步制定」，晚做就是补文档。")
    add("")

    # ---------- 8. 待定项 ----------
    add("## 9. 待定项与缺口")
    add("")
    add("**→ 起始日历月没有锚定。** Excel 与本文的月份都是「第 N 月」的相对数，"
        "没有写第 1 月对应哪个月。开工前需要定下来，否则里程碑 M6/M12/M18/M24 没有真实日期。")
    add("")
    add("**→ 12 处 `[待填写]`。** 都是部署期标定值（留存年限、告警阈值、算力规格、人月分配等），"
        "不是事实缺口，位置见设计方案 10.3.1 附表。")
    add("")
    # 自动检测月份与前置关系的冲突
    conflicts = []
    for c in all_codes:
        t = tasks[c]
        if t["wave"] == "跨波次":
            continue
        for d in t["deps"]:
            if d not in tasks or tasks[d]["wave"] == "跨波次":
                continue
            p = tasks[d]
            if t["start"] < p["start"]:
                conflicts.append((c, d, "开工早于前置开工"))
            elif t["end"] < p["end"]:
                conflicts.append((c, d, "收工早于前置收工"))
    if conflicts:
        add(f"**→ {len(conflicts)} 处月份与前置关系对不上。** "
            "排期按「可以搭接」理解，但下面这些是前置还没开始、后继就排上开工的，"
            "开工前要么改月份，要么确认是搭接：")
        add("")
        add("| 任务 | 起止月 | 前置 | 前置起止月 | 问题 |")
        add("| --- | --- | --- | --- | --- |")
        for c, d, why in conflicts:
            t, p = tasks[c], tasks[d]
            add(f"| {c} {t['name']} | {span(t)} | "
                f"{d} {p['name']} | {span(p)} | {why} |")
        add("")
    add("**→ 资源还没标定。** 算力规格、人月分配、「资源需求」表里的 17 条都还是建议值，"
        "落地前要按实际负载标定，见 Excel 的「资源需求」表。")
    add("")

    # ---------- 9. 计划树 ----------
    n_items = sum(len(a["items"]) for a in AGENTS)
    add("## 10. 计划树：TODO 板映射")
    add("")
    add(f"TODO 板按「智能体＝项目（一个队列，队列内从上到下串行）／一段活＝待办」"
        f"建成 {len(AGENTS)} 个队列、{n_items} 条待办。"
        "每条待办的说明里带：任务清单、跨智能体前置、交付物编号、验收标准。")
    add("")
    add("状态都是 `remind`（到点提醒，不自动开工）；想让 AI 直接动手，把某条改成自动执行模式即可。")
    add("")
    add("**→ 同一份计划在仓库里长成树。** 仓库根目录的 `开发计划.md` 是这 31 条待办的树状视图，"
        "由「开发计划控制器」（工作台「开发计划」页签背后的 `dsh-plan-keeper`）与看板两边自动对齐："
        "看板里有、文件里没有的待办下一轮会被收进文件，文件里勾了板子上也会勾。"
        "树的分支＝上面 15 个智能体，叶子＝该智能体的条目；"
        "分组行只用来分堆，自己不占看板。条目末尾的 `{#pl-…}` 是与看板对账用的坐标，别删。"
        "换组织方式时，旧分支整支勾成 `[x]` 留着，不要删行 —— 删了下一轮对表会从看板再收回来。")
    add("")
    for a in AGENTS:
        add(f"**{name_of[a['key']]}**（{compact(a['codes'])}）")
        add("")
        for i, (title, codes) in enumerate(a["items"], 1):
            add(f"{i}. {title}　—　{'、'.join(codes)}")
        add("")
    add("更换组织方式时（比如从波次切到智能体），旧队列要整体作废，"
        "否则同一条活会被两个队列各派一次。")
    add("")

    return "\n".join(L) + "\n"


def main() -> None:
    text = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"written: {OUT}")
    print(f"chars: {len(text)}  lines: {text.count(chr(10))}")


if __name__ == "__main__":
    main()
