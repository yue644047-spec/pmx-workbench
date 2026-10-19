# -*- coding: utf-8 -*-
"""按《技术方案 V2.0》拆出实施工作计划（Markdown + Excel）。

拆解口径：
  派工级任务 = 95 个功能点各 1 条 + 第 4 章 10 节各 1–2 条引擎任务 + 5 条验证任务
  执行级子步骤 = 功能卡「输入 → 处理 → 输出」里的 ①②③ 步骤各 1 行
  前置 = 卡片互相引用（A 的正文提到 B 的功能编号）+ 第 4 章写明的引擎依赖 + 少量结构依赖
所有字段都从 V2.0 docx 抽取的 JSON 生成，不新增数值。

用法：python scripts/techdoc/gen_workplan.py
"""

from __future__ import annotations

import json
import re
from collections import OrderedDict, defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "working" / "_v21_extract.json"
MD_OUT = ROOT / "notes" / "定量药理学工作台技术方案实施工作计划.md"
XLSX_OUT = ROOT / "定量药理学工作台技术方案实施工作计划.xlsx"

WAVES = OrderedDict([
    ("P1", ("P1 底座期", "第 1–6 月")),
    ("P2", ("P2 核心建模期", "第 7–12 月")),
    ("P3", ("P3 高级模型期", "第 13–18 月")),
    ("P4", ("P4 生态与申报期", "第 19–24 月")),
])
WAVE_MONTHS = {"P1": (1, 6), "P2": (7, 12), "P3": (13, 18), "P4": (19, 24)}

# 部署的 15 个智能体；引擎节归属段的写法不统一，用名录扫比用句式抠更稳
KNOWN_AGENTS = ["core", "NCA", "NLME", "PBPK", "PBBM", "贝叶斯", "QSP", "优化",
                "平台", "数据", "治理", "AI", "报告SDK", "QA", "PM"]

# 第 4 章写明的引擎依赖 + 少量结构依赖（依据说明书文字，不臆造）
ENGINE_DEPS = {
    "4.3": ["4.4"],            # NLME 的 ODE 路径走共享内核
    "4.5": ["4.4"],            # PBPK 统一走共享内核
    "4.6": ["4.4", "4.5"],     # PBBM 复用 PBPK 处置结构 + 共享内核
    "4.7": ["4.3"],            # 贝叶斯以 NLME 群体模型为先验来源
    "4.8": ["4.4"],            # QSP 走共享内核
    "4.9": ["4.4"],            # 优化算法库的梯度由共享内核自动微分提供
}
STRUCT_DEPS = {
    "EXT-01": ["PLT-02"],
    "EXT-02": ["PLT-02"],
    "EXT-03": ["PLT-02", "PLT-03"],
    "EXT-04": ["EXT-01", "EXT-02"],
    "EXT-05": ["EXT-04"],
    "DAT-01": ["EXT-01", "EXT-02"],
    "DAT-02": ["DAT-01"],
    "DAT-03": ["DAT-01", "EXT-05"],
    "DAT-05": ["DAT-01", "REG-04"],
    "REG-01": ["EXT-04"],
    "REG-02": ["REG-01"],
    "REG-04": ["REG-01", "REG-02"],
    "REG-06": ["REG-04", "REG-05", "REP-04"],
    "MOD-01": ["DAT-03"],
    "MOD-03": ["MOD-01", "MOD-02"],
    "RUN-01": ["DAT-03", "MOD-03"],
    "RUN-04": ["RUN-01"],
    "ANA-02": ["DAT-03", "RUN-01"],
    "ANA-03": ["ANA-02", "MOD-03"],
    "ANA-05": ["ANA-03"],
    "ANA-06": ["ANA-03"],
    "ANA-07": ["ANA-03"],
    "ANA-08": ["ANA-07"],
    "ANA-09": ["ANA-03"],
    "ANA-10": ["ANA-09"],
    "ANA-11": ["ANA-07"],
    "ANA-13": ["ANA-03"],
    "ANA-14": ["ANA-03"],
    "REP-02": ["REP-01", "ANA-14"],
    "REP-04": ["REP-02"],
    "AI-05": ["ANA-03"],
    "AI-06": ["DAT-01"],
    "AI-08": ["AI-02"],
    "AI-09": ["AI-08"],
    "AI-10": ["AI-09"],
    "AI-11": ["REP-01"],
    "AI-12": ["REG-05"],
    "AI-13": ["AI-08"],
    "SDK-01": ["API-02"],
    "SDK-02": ["SDK-01"],
    "API-02": ["API-01"],
    "API-03": ["GOV-02", "GOV-03"],
    "GOV-04": ["GOV-02"],
    "GOV-05": ["GOV-04"],
    "GOV-06": ["GOV-02"],
    "GOV-07": ["GOV-05", "GOV-06"],
    "PLT-04": ["PLT-01"],
    "PLT-06": ["PLT-01"],
    "PLT-07": ["PLT-01", "PLT-02"],
    "PLT-08": ["PLT-04"],
}

CARD_REF = re.compile(r"\b([A-Z]{2,3})-(\d{2})\b")
WAVE_PAT = re.compile(r"波次\s*(P[1-4](?:\s*[–\-]\s*P[1-4])?)")
GATE_PAT = re.compile(r"(QG[0-7](?:\s*[–\-]\s*QG[0-7])?(?:、QG[0-7])*)")
AGENT_PAT = re.compile(r"负责智能体\s*([^。；]+)")
LEGACY_PAT = re.compile(r"（(\d+\.\d+\.\d+(?:[–\-]\d+)?(?:、\d+\.\d+\.\d+(?:[–\-]\d+)?)*)）")


def load() -> dict:
    return json.loads(SRC.read_text(encoding="utf-8"))


def steps_of(text: str) -> list[str]:
    """把「处理：① …；② …；③ …」切成步骤列表。"""
    part = text.split("处理", 1)[1] if "处理" in text else text
    part = part.split("输出为", 1)[0]
    bits = re.split(r"[①②③④⑤⑥⑦⑧⑨]", part)
    out = []
    for b in bits[1:] if len(bits) > 1 else bits:
        b = b.strip().strip("。；;：: ")
        if b:
            out.append(b[:90])
    return out


def tail_after_output(text: str) -> str:
    if "输出为" not in text:
        return ""
    seg = text.split("输出为", 1)[1]
    return seg.split("。", 1)[0].strip()


def sentences(text: str, n: int = 3) -> str:
    parts = [p.strip() for p in re.split(r"[；。]", text) if p.strip()]
    return "；".join(parts[:n])


def split_agents(raw: str) -> tuple[str, str]:
    """「AI＋数据」这类多主体责任：第一个是主责，其余进协作。"""
    raw = raw.replace("`", "").strip()
    parts = [p.strip() for p in re.split(r"[＋+、,，/]", raw) if p.strip()]
    if not parts:
        return "待指派", ""
    return parts[0], "、".join(parts[1:])


def span_of(wave: str) -> str:
    """波次 → 建议起止（只到区间，不编造精确月份）。"""
    ws = [w for w in re.split(r"[–\-]", wave) if w in WAVE_MONTHS]
    if not ws:
        return ""
    a, b = WAVE_MONTHS[ws[0]][0], WAVE_MONTHS[ws[-1]][1]
    return f"第 {a}–{b} 月"


def main() -> None:
    data = load()
    cards = data["cards"]
    cards = [c for c in cards if c["fields"]]
    by_id = {c["id"]: c for c in cards}

    tasks: list[dict] = []

    # ---------- 1. 功能点任务 ----------
    for c in cards:
        f = c["fields"]
        landing = f.get("落点", "")
        wave_m = WAVE_PAT.search(landing)
        wave = wave_m.group(1).replace(" ", "") if wave_m else ""
        gates = GATE_PAT.findall(landing)
        raw_agent = (AGENT_PAT.search(landing).group(1).strip() if AGENT_PAT.search(landing) else "")
        raw_agent = re.sub(r"（.*?）", "", raw_agent).strip()
        agent, collab = split_agents(raw_agent)
        legacy = LEGACY_PAT.search(landing)
        io = f.get("输入 → 处理 → 输出", "")
        tasks.append({
            "id": c["id"],
            "kind": "功能点",
            "name": c["title"],
            "domain": c["domain"],
            "section": c["section"],
            "chapter": c["chapter"],
            "agent": agent or "待指派", "collab": collab,
            "wave": wave or "未标注",
            "gate": "、".join(dict.fromkeys(gates)) if gates else "门不涉及",
            "deliverable": tail_after_output(io) or "见技术方案对应卡片",
            "accept": sentences(f.get("异常与边界", ""), 2),
            "record": sentences(f.get("留痕与合规", ""), 2),
            "steps": steps_of(io),
            "basis": landing.split("/")[0].strip(" ；") if landing else "",
            "legacy": legacy.group(1) if legacy else "",
            "perf": "；".join(re.findall(r"[^；。]*?(?:≤|≥|<|>)\s*\d[^；。]*", io + f.get("数据与接口", "")))[:120],
        })

    # ---------- 2. 引擎任务（第 4 章 10 节） ----------
    sec_paras: dict[str, list[str]] = defaultdict(list)
    cur = None
    for b in data["blocks"]:
        if b["kind"] == "h2" and re.match(r"^4\.(?:[1-9]|10) ", b["text"]):
            cur = b["text"].split(" ")[0]
            sec_paras[cur] = []
        elif b["kind"] in ("h1",):
            cur = None
        elif cur and b["kind"] == "p":
            sec_paras[cur].append(b["text"])

    for idx, (sec, paras) in enumerate(sorted(sec_paras.items()), 1):
        title = next((b["text"] for b in data["blocks"]
                      if b["kind"] == "h2" and b["text"].startswith(sec + " ")), sec)
        name = title.split(" ", 1)[1] if " " in title else title
        tech = next((p for p in paras if p.startswith("技术路线")), "")
        verify = next((p for p in paras if p.startswith("验证")), "")
        own = next((p for p in paras if p.startswith("归属")), "")
        # 引擎节的归属写法是「归属与波次：core 智能体；1.5.1（P1）…」，与功能卡的「负责智能体」不同
        # 引擎节的归属写法五花八门（「core 智能体」「验证体系由 QA 主责」），
        # 直接用已知智能体名录在归属段里扫，取最先命中者。
        agent = next((a for a in KNOWN_AGENTS if a in own), "core")
        collab = ""
        m_own = re.search(r"归属与波次[：:]\s*([^；;]+)", own)
        waves_in_own = sorted({f"P{n}" for n in re.findall(r"P([1-4])", own)}, key=lambda x: x[1])
        wave = (waves_in_own[0] if len(waves_in_own) == 1
                else f"{waves_in_own[0]}–{waves_in_own[-1]}" if waves_in_own else "P2")
        tid = f"ENG-{idx:02d}"
        tasks.append({
            "id": tid, "kind": "引擎", "name": f"{name}·内核实现与接口冻结",
            "domain": "ENG", "section": f"{sec} {name}", "chapter": "4. 引擎技术设计",
            "agent": agent or "core", "collab": collab, "wave": wave, "gate": "QG4",
            "deliverable": sentences(tech.replace("技术路线：", ""), 2),
            "accept": sentences(verify.replace("验证与验收：", ""), 3) or "按第 4 章验证与验收指标",
            "record": "引擎版本、数据哈希、环境快照随任务归档（复现三要素）",
            "steps": [s.strip()[:90] for s in re.split(r"[；。]", tech.replace("技术路线：", "")) if s.strip()][:4],
            "basis": f"技术方案 {sec}", "legacy": "", "perf": "；".join(re.findall(r"[^；。]*?(?:≤|≥|<|>)\s*\d[^；。]*", verify))[:120],
            "engine": sec,
        })

    # ---------- 3. 验证与测试任务（7.6 测试与验证策略 + 1.6.x 口径） ----------
    qa_tasks = [
        ("QA-01", "基准数据集库建设（来源文献 + 预期结果 + 容差元数据）", "QA", "", "P1", "QG4",
         "首批基准数据集入库并纳入配置管理", "每份数据集附来源文献、预期结果与容差标准；引擎智能体不得自定容差",
         "7.6 / 4.10 引擎验证与基准测试策略", "1.6.1"),
        ("QA-02", "CSV 验证计划与 VAL 环境 IQ", "QA", "", "P1", "门不涉及",
         "验证计划与 IQ 记录", "IQ 通过；VAL 与 PROD 同构；验证计划与开发计划同步制定",
         "7.6 / 9.2 验证阶段", "1.6.2"),
        ("QA-03", "OQ 运行确认（质量门在受控环境下的工作与边界行为）", "QA", "各域", "P1–P2", "QG0–QG6",
         "OQ 测试脚本与执行记录", "全部质量门的强制行为可复现：未过 QG2 数据集不可被引用、未过 QG6 报告不可递交、角色互斥与签名校验通过",
         "7.6 测试与验证策略 / 9.2 验证阶段", "2.6.1"),
        ("QA-04", "功能测试与集成测试（V 模型功能层/设计层）", "QA", "各域", "P1–P4", "QG4",
         "功能测试与集成测试报告", "测试对象覆盖各功能点的功能边界行为与接口契约；缺陷闭环后方可进质量门",
         "7.6 测试与验证策略", ""),
        ("QA-05", "单元测试与数值内核回归（V 模型模块实现层）", "QA", "各引擎", "P1–P4", "QG4",
         "单元测试与回归套件", "算法类与数值内核模块覆盖；基准套件纳入 CI，回归失败阻断合并",
         "7.6 / 4.10 持续回归", ""),
        ("QA-06", "平台整体验证 PQ 与上线评审", "QA", "", "P4", "QG7",
         "PQ 报告与上线评审记录", "VAL 环境在生产同构条件下通过 PQ；转入运营期（年度合规自查 + 引擎持续回归）",
         "7.6 / 9.2 验证阶段", "4.6.1–4.6.2"),
    ]
    for tid, name, agent, collab, wave, gate, deliv, acc, basis, legacy in qa_tasks:
        tasks.append({
            "id": tid, "kind": "验证", "name": name, "domain": "QA",
            "section": "7.6 测试与验证策略", "chapter": "7. 实施映射",
            "agent": agent, "collab": collab, "wave": wave, "gate": gate, "deliverable": deliv,
            "accept": acc, "record": "验证证据归档，作为里程碑评审材料",
            "steps": [], "basis": f"技术方案 {basis}", "legacy": legacy, "perf": "",
        })

    # ---------- 4. 前置关系 ----------
    deps: dict[str, list[str]] = {}
    for t in tasks:
        if t["kind"] != "功能点":
            continue
        refs = []
        card = by_id[t["id"]]
        blob = " ".join(card["fields"].values())
        for m in CARD_REF.finditer(blob):
            other = f"{m.group(1)}-{m.group(2)}"
            if other != t["id"] and other in by_id and other not in refs:
                refs.append(other)
        for extra in STRUCT_DEPS.get(t["id"], []):
            if extra not in refs:
                refs.append(extra)
        deps[t["id"]] = refs
    for t in tasks:
        if t["kind"] == "引擎":
            t["deps"] = ENGINE_DEPS.get(t.get("engine", ""), [])
        elif t["kind"] == "验证":
            t["deps"] = []
        else:
            t["deps"] = deps.get(t["id"], [])
    id2task = {t["id"]: t for t in tasks}

    # ---------- 5. 统计与输出 ----------
    by_wave = defaultdict(list)
    for t in tasks:
        by_wave[t["wave"]].append(t)
    order = ["P1", "P2", "P3", "P4", "P1–P2", "P2–P3", "P2–P4", "P1–P4", "P3–P4", "P1–P2–P3", "未标注"]
    waves_sorted = sorted(by_wave, key=lambda w: (order.index(w) if w in order else 99, w))

    lines: list[str] = []
    add = lines.append
    add("# 定量药理学工作台技术方案实施工作计划")
    add("")
    add("> 依据《定量药理学工作台技术方案（总体设计 · 功能级细化）V2.1》拆解；"
        "字段全部来自该文档的功能卡与引擎章，未新增数值。由 `scripts/techdoc/gen_workplan.py` 生成，"
        "改了技术方案后重跑即可刷新。")
    add("")
    add("## 一、这份计划是什么")
    add("")
    add(f"**→ 规模。** 共 **{len(tasks)} 项派工级任务**：功能点任务 {sum(1 for t in tasks if t['kind']=='功能点')} 项、"
        f"引擎任务 {sum(1 for t in tasks if t['kind']=='引擎')} 项、验证与测试任务 {sum(1 for t in tasks if t['kind']=='验证')} 项；"
        f"另有执行级子步骤 {sum(len(t['steps']) for t in tasks)} 条，见配套 Excel 的「子步骤展开」表。")
    add("")
    add("**→ 层级。** 波次（P1–P4）→ 智能体（15 个）→ 任务（一条可独立验收的活）→ 子步骤（怎么干）。"
        "任务编号沿用技术方案的功能点编号（`PRJ-01` 这类），引擎任务用 `ENG-xx`，验证任务用 `QA-xx`，"
        "因此技术方案里任何一张卡都能直接对到计划里的一行。")
    add("")
    add("**→ 与既有计划的关系。** 《开发计划》（`notes/定量药理学工作台-开发计划.md`）是按设计方案的 101 项工程任务排的"
        "波次与里程碑视图；本计划是按技术方案的 95 个功能点排的**派工视图**。两者互补："
        "本计划每行给出「设计计划对应任务」（如 `1.3.2`），可回溯到工程计划的那一条。")
    add("")
    add("**→ 前置怎么来的。** 三种来源：① 功能卡正文里互相引用的功能编号（如 `REG-01` 引用 `EXT-04` 的映射产出）；"
        "② 第 4 章写明的引擎依赖（如 PBPK/PBBM/QSP/NLME 的 ODE 路径统一走共享内核）；"
        "③ 少量结构依赖（数据平台、锁库、治理底座等硬前置）。其余按波次顺序推进。")
    add("")
    add("## 二、总览")
    add("")
    add("| 波次 | 时间 | 功能点数 | 引擎任务 | 验证任务 | 合计 |")
    add("| --- | --- | --- | --- | --- | --- |")
    for w in waves_sorted:
        ts = by_wave[w]
        fp = sum(1 for t in ts if t["kind"] == "功能点")
        eg = sum(1 for t in ts if t["kind"] == "引擎")
        qa = sum(1 for t in ts if t["kind"] == "验证")
        label = WAVES[w][0] if w in WAVES else f"{w} 跨波次"
        add(f"| {label} | {span_of(w) or w} | {fp} | {eg} | {qa} | {len(ts)} |")
    add("")
    agent_count = defaultdict(int)
    for t in tasks:
        agent_count[t["agent"]] += 1
    add("| 智能体 | 任务数 | 智能体 | 任务数 |")
    add("| --- | --- | --- | --- |")
    items = sorted(agent_count.items(), key=lambda kv: -kv[1])
    for i in range(0, len(items), 2):
        left = items[i]
        right = items[i + 1] if i + 1 < len(items) else ("", "")
        add(f"| {left[0]} | {left[1]} | {right[0]} | {right[1]} |")
    add("")
    add("## 三、任务清单（按波次 → 智能体）")
    add("")
    for w in waves_sorted:
        ts = by_wave[w]
        label = WAVES.get(w, (w, w))[0]
        add(f"### {label}（{WAVES.get(w, (w, w))[1]}）")
        add("")
        by_agent = defaultdict(list)
        for t in ts:
            by_agent[t["agent"]].append(t)
        for agent in sorted(by_agent):
            add(f"#### 智能体 `{agent}`")
            add("")
            for t in by_agent[agent]:
                add(f"**{t['id']} {t['name']}**")
                add("")
                add(f"- **交付物**：{t['deliverable'] or '见技术方案对应卡片'}")
                add(f"- **验收**：{t['accept'] or '按技术方案对应卡片'}")
                if t["perf"]:
                    add(f"- **指标**：{t['perf']}")
                if t["record"]:
                    add(f"- **留痕**：{t['record']}")
                add(f"- **主责/协作**：`{t['agent']}`" + (f"（协作 {'、'.join('`'+c+'`' for c in t['collab'].split('、'))}）" if t.get("collab") else ""))
                add(f"- **前置**：{'、'.join(t['deps']) if t['deps'] else '无（同波次顺序推进）'}")
                if t["steps"]:
                    add(f"- **步骤**：{'；'.join(t['steps'])}")
                tail = f"- **落点**：质量门 {t['gate']}"
                if t["basis"]:
                    tail += f" ｜ 依据 {t['basis']}"
                if t["legacy"]:
                    tail += f" ｜ 设计计划 {t['legacy']}"
                add(tail)
                add("")
    add("## 四、依赖关系摘要")
    add("")
    add("| 任务 | 前置任务 | 依赖类型 |")
    add("| --- | --- | --- |")
    for t in tasks:
        if t["deps"]:
            kind = "引擎链路" if t["kind"] == "引擎" else ("卡片引用/结构" if t["kind"] == "功能点" else "—")
            add(f"| {t['id']} {t['name']} | {'、'.join(t['deps'])} | {kind} |")
    add("")
    add("## 五、编排约定")
    add("")
    add("1. **同一智能体内串行、跨智能体并行**：任务按波次先后推进，同波次内不同智能体可同时开工；"
        "表里的「前置」是硬约束，未满足不放行。")
    add("2. **质量门即出口**：每项任务以对应质量门放行为完成标志；门不涉及的任务以交付物产出 + 留痕为完成标志。")
    add("3. **接口先冻结**：`ENG-01`（引擎平台总体）与 `ENG-04`（ODE/DAE 共享内核）的接口冻结后，"
        "各引擎任务不得再改求解与注册约定。")
    add("4. **验证独立**：`QA-xx` 由验证智能体执行，引擎与功能作者不得自签验证结论。")
    add("5. **[待填写] 不阻塞开工**：技术方案里 12 类部署期标定值在计划中随对应任务一并标定，"
        "不因此推迟 P1 开工，但必须在相关质量门放行前落定。")
    add("")

    MD_OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"写入 {MD_OUT}")
    print(f"任务 {len(tasks)} 项，子步骤 {sum(len(t['steps']) for t in tasks)} 条")

    # ---------- Excel ----------
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1F3B63")
    head_font = Font(color="FFFFFF", bold=True, size=10)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def sheet(title: str, headers: list[str], rows: list[list], widths: list[int]):
        ws = wb.create_sheet(title)
        ws.append(headers)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=c)
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(headers)):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.border = border
                cell.font = Font(size=9)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{ws.max_row}"
        ws.row_dimensions[1].height = 26
        return ws

    wb.remove(wb.active)
    ov = wb.create_sheet("总览")
    ov_rows = [["项目", "定量药理学工作台"],
               ["计划名称", "技术方案实施工作计划"],
               ["依据", "定量药理学工作台技术方案（总体设计 · 功能级细化）V2.0"],
               ["任务总数", len(tasks)],
               ["功能点任务", sum(1 for t in tasks if t["kind"] == "功能点")],
               ["引擎任务", sum(1 for t in tasks if t["kind"] == "引擎")],
               ["验证与测试任务", sum(1 for t in tasks if t["kind"] == "验证")],
               ["执行级子步骤", sum(len(t["steps"]) for t in tasks)],
               ["智能体数", len({t["agent"] for t in tasks})],
               ["波次", "P1 第 1–6 月 / P2 第 7–12 月 / P3 第 13–18 月 / P4 第 19–24 月"],
               ["生成方式", "scripts/techdoc/gen_workplan.py（从 V2.0 docx 抽取后生成）"]]
    for r in ov_rows:
        ov.append(r)
    ov.column_dimensions["A"].width = 18
    ov.column_dimensions["B"].width = 90
    for row in ov.iter_rows(min_row=1, max_row=ov.max_row, max_col=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.font = Font(size=10, bold=(cell.column == 1))

    sheet("WBS任务总表",
          ["任务编号", "任务类型", "任务名称", "对应功能点/章节", "主责智能体", "协作智能体", "波次",
           "建议起止", "前置任务", "交付物", "验收判据", "留痕与合规", "质量门", "依据（技术方案）", "设计计划对应"],
          [[t["id"], t["kind"], t["name"], t["section"], t["agent"], t.get("collab", ""), t["wave"],
            span_of(t["wave"]),
            "、".join(t["deps"]), t["deliverable"], t["accept"], t["record"], t["gate"],
            t["basis"], t["legacy"]] for t in tasks],
          [10, 9, 30, 22, 14, 12, 10, 12, 16, 40, 46, 34, 12, 26, 14])

    sub_rows = []
    for t in tasks:
        for i, s in enumerate(t["steps"], 1):
            sub_rows.append([f"{t['id']}-S{i}", t["id"], t["name"], i, s, t["agent"], t["wave"]])
    sheet("子步骤展开", ["子步骤编号", "所属任务", "任务名称", "序号", "子步骤（来自功能卡处理步骤）", "负责智能体", "波次"],
          sub_rows, [14, 10, 30, 6, 80, 14, 10])

    ag = defaultdict(list)
    for t in tasks:
        ag[t["agent"]].append(t["id"])
    sheet("按智能体", ["智能体", "任务数", "任务编号", "涉及波次", "涉及质量门"],
          [[a, len(v), "、".join(v),
            "、".join(sorted({t["wave"] for t in tasks if t["agent"] == a})),
            "、".join(sorted({t["gate"] for t in tasks if t["agent"] == a}))] for a, v in
           sorted(ag.items(), key=lambda kv: -len(kv[1]))],
          [16, 8, 70, 20, 26])

    sheet("按波次", ["波次", "时间", "任务数", "功能点", "引擎", "验证", "涉及智能体", "退出条件要点"],
          [[WAVES.get(w, (w, w))[0], WAVES.get(w, (w, w))[1], len(by_wave[w]),
            sum(1 for t in by_wave[w] if t["kind"] == "功能点"),
            sum(1 for t in by_wave[w] if t["kind"] == "引擎"),
            sum(1 for t in by_wave[w] if t["kind"] == "验证"),
            "、".join(sorted({t["agent"] for t in by_wave[w]})),
            {"P1": "基础设施上线；数据导入/标准化/审计闭环；治理底座可用；NCA 通过基准验证",
             "P2": "NLME 全栈通过基准验证；PBPK 基础版可用；报告引擎与 SDK；QG3–QG6 贯通",
             "P3": "PBPK 完善版、PBBM、贝叶斯通过验证；QSP 基础版上线；LLM 与知识平台交付",
             "P4": "QSP 完善版；优化算法库；注册申报支持；SDK 生态；平台与 AI 运营化"}.get(w, "")]
           for w in waves_sorted],
          [16, 12, 8, 8, 8, 8, 40, 60])

    sheet("依赖关系", ["任务", "任务名称", "前置任务", "前置类型"],
          [[t["id"], t["name"], "、".join(t["deps"]),
            "引擎链路" if t["kind"] == "引擎" else ("卡片引用/结构" if t["kind"] == "功能点" else "—")]
           for t in tasks if t["deps"]],
          [12, 30, 26, 16])

    gate_rows = defaultdict(list)
    for t in tasks:
        for g in re.split(r"[、]", t["gate"]):
            gate_rows[g.strip()].append(t["id"])
    sheet("验收与质量门", ["质量门", "任务数", "任务编号"],
          [[g, len(v), "、".join(v)] for g, v in sorted(gate_rows.items()) if g],
          [14, 8, 90])

    sheet("编制说明", ["主题", "说明"],
          [["任务粒度", "派工级：一个功能点或一个引擎节 = 一条任务；执行级：功能卡「输入 → 处理 → 输出」里的 ①②③ 步骤，见「子步骤展开」表。"],
           ["编号规则", "功能点任务沿用技术方案功能编号（PRJ-01 等）；引擎任务 ENG-01…ENG-10；验证任务 QA-01…QA-06。"],
           ["前置来源", "① 功能卡正文互相引用的功能编号；② 第 4 章写明的引擎依赖；③ 结构依赖（数据平台、锁库、治理底座等）。"],
           ["排期口径", "只到波次与波次对应月份区间（P1 第 1–6 月 …），不在本表内编造精确到月的工期；精确排期见《开发计划》与项目排期工具。"],
           ["与开发计划的关系", "《开发计划》按设计方案的 101 项工程任务排波次与里程碑；本计划按技术方案的 95 个功能点排派工。每行给出「设计计划对应」编号以便回溯。"],
           ["待填写项", "技术方案 12 类部署期标定值不阻塞开工，但须在相关质量门放行前落定。"],
           ["生成方式", "python scripts/techdoc/gen_workplan.py（输入：stage3 的 V2.0 docx）"]],
          [18, 110])

    wb.save(XLSX_OUT)
    print(f"写入 {XLSX_OUT}")

    # ---------- 6. 机器可读产物：任务表 + TODO 板载荷 ----------
    work = ROOT / "working"
    (work / "_tasks.json").write_text(
        json.dumps(tasks, ensure_ascii=False, indent=1), encoding="utf-8")
    payload = []
    for t in tasks:
        note = (f"波次 {t['wave']}（{span_of(t['wave']) or '—'}）｜质量门 {t['gate']}"
                f"｜主责 {t['agent']}" + (f"（协作 {t['collab']}）" if t.get("collab") else "")
                + f"｜前置 {'、'.join(t['deps']) if t['deps'] else '无'}"
                + f"｜交付物：{t['deliverable'][:70]}"
                + f"｜依据 {t['basis']}")
        payload.append({"project": t["agent"], "title": f"{t['id']} {t['name']}",
                        "note": note, "mode": "remind",
                        "wave": t["wave"], "kind": t["kind"]})
    (work / "_board_payload.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写出 working/_tasks.json 与 working/_board_payload.json（{len(payload)} 条）")


if __name__ == "__main__":
    main()
