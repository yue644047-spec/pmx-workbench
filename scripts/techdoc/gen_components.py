# -*- coding: utf-8 -*-
"""第三方组件台账生成器。

做两件事：
  1. 把《技术方案》V2.1 里出现的第三方组件**逐个归集**，自动带出它出现的章节位置
     （依据列是扫描出来的，不是我写的），据此判定：允许的基础设施件 / 仅作对标物 /
     禁止 / 文档未点名的缺口；
  2. 输出 Markdown 台账与 CSV，并写 `infra/ci/components.json`（门禁读它，
     没登记的依赖一律拦下）。

判定口径来自文档原文，不自行放宽：
  * 「开源仅用于基础设施（操作系统、PostgreSQL、MinIO、Redis、Kubernetes、FastAPI、React、
     BLAS/LAPACK 等），并须纳入前置审查与验证，登记 SBOM」——含「等」字，所以白名单是开放的，
     但每个新增件都必须先登记（这正是门禁存在的意义）；
  * 「数值内核基线为 C++20（ISO 标准库 + BLAS/LAPACK），禁用任何商业数值库」；
  * 「不调用任何外部 AI API」；
  * NONMEM/nlmixr 与 SciPy/SUNDIALS 只作为**精度与性能对标基准**出现，不得成为运行时依赖。

用法：python scripts/techdoc/gen_components.py
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCX = ROOT / "stage3" / "定量药理学工作台技术方案（总体设计·功能级细化）V2.1.docx"
OUT_MD = ROOT / "notes" / "定量药理学工作台-第三方组件清单.md"
OUT_CSV = ROOT / "定量药理学工作台-第三方组件清单.csv"
OUT_JSON = ROOT / "infra" / "ci" / "components.json"

# 允许 = 基础设施白名单（文档点名或明确属基础设施范畴）
ALLOWED = "允许（基础设施）"
ALLOWED_API = "允许（外部通用模型 API）"
BENCH = "仅作对标基准"
FORBIDDEN = "禁止"
GAP = "缺口（文档未点名）"
INTERFACE = "对外接口支持"

# 组件 → (类别, 判定, 许可证, 用途, 自研替代/落地说明, 扫描别名)
REGISTRY: list[dict[str, str]] = [
    # ---------- 基础设施：文档点名 ----------
    {"name": "PostgreSQL", "group": "数据层", "verdict": ALLOWED, "license": "PostgreSQL License",
     "use": "业务库：数据集元数据、审计追踪、治理配置",
     "note": "生产须 16.x；分区、RLS、主从与备份策略见 infra/db/README.md"},
    {"name": "MinIO", "group": "数据层", "verdict": ALLOWED, "license": "AGPL-3.0",
     "use": "对象存储：L0 原始层与 L4 归档包，须开版本化与对象锁",
     "note": "AGPL 属传染性许可，仅作独立服务部署、不做二次分发；本地 DEV 用文件系统适配"},
    {"name": "Redis", "group": "数据层", "verdict": ALLOWED, "license": "RSALv2/SSPL（7.x 起）",
     "use": "缓存、会话、任务队列",
     "note": "许可变更需法务复核；本地 DEV 用进程内适配"},
    {"name": "Kubernetes", "group": "基础设施", "verdict": ALLOWED, "license": "Apache-2.0",
     "use": "容器编排与 GPU 节点池调度", "note": "平台不引入 Docker Desktop（授权问题）", "alias": "K8s"},
    {"name": "FastAPI", "group": "应用服务层", "verdict": ALLOWED, "license": "MIT",
     "use": "应用服务层 Web 框架", "note": "已在用（pyproject）"},
    {"name": "SQLAlchemy", "group": "应用服务层", "verdict": ALLOWED, "license": "MIT",
     "use": "ORM 与数据库访问", "note": "文档未点名，属实施补充；已登记"},
    {"name": "openpyxl", "group": "应用服务层", "verdict": ALLOWED, "license": "MIT",
     "use": "Excel（xlsx）导入解析（EXT-02）", "note": "文档未点名，属实施补充；已登记"},
    {"name": "PaddleOCR（含 PaddlePaddle）", "group": "数据抽取", "verdict": ALLOWED,
     "license": "Apache-2.0", "use": "扫描件与纸质记录的 OCR 识别（EXT-06）",
     "note": "口径变更（用户决策，晚于 V2.1）：本文档原写 OCR「不调用任何外部 OCR/AI API」且隐含自研；"
             "现改为调用 PaddleOCR 开源库。**本地推理、数据不出站**，对合规更有利；"
             "识别结果仍须经 EXT-08 四眼复核后才进标准层"},
    {"name": "React", "group": "前端", "verdict": ALLOWED, "license": "MIT",
     "use": "Web 控制台前端", "note": "前端尚未开工"},
    {"name": "BLAS", "group": "数值内核基线", "verdict": ALLOWED, "license": "BSD-3-Clause（参考实现）",
     "use": "数值内核线性代数基线（C++20 内核调用）", "note": "只用开源实现，禁用商业数值库"},
    {"name": "LAPACK", "group": "数值内核基线", "verdict": ALLOWED, "license": "BSD-3-Clause（参考实现）",
     "use": "数值内核线性代数基线", "note": "同上"},
    {"name": "pybind11", "group": "引擎胶水层", "verdict": ALLOWED, "license": "BSD-3-Clause",
     "use": "C++20 数值内核的 Python 绑定（Python 3.13）", "note": "本机无 C++ 编译器，未验证"},
    {"name": "Prometheus", "group": "可观测性", "verdict": ALLOWED, "license": "Apache-2.0",
     "use": "指标采集与告警", "note": "PLT-04 性能回归门禁的数据来源"},
    {"name": "Grafana", "group": "可观测性", "verdict": ALLOWED, "license": "AGPL-3.0",
     "use": "监控大盘", "note": "AGPL：独立服务部署"},
    {"name": "Loki", "group": "可观测性", "verdict": ALLOWED, "license": "AGPL-3.0",
     "use": "日志聚合", "note": "AGPL：独立服务部署"},
    {"name": "OpenResty", "group": "接入层", "verdict": ALLOWED, "license": "BSD-2-Clause",
     "use": "自研网关宿主（鉴权插件、限流、审计埋点）", "note": "网关本身自研，宿主用 OpenResty"},
    {"name": "OpenAPI", "group": "接口规范", "verdict": ALLOWED, "license": "Apache-2.0（规范）",
     "use": "接口契约（3.1.0）+ JSON Schema 2020-12", "note": "接口清单是平台契约，未登记端点不可达"},
    {"name": "OAuth", "group": "安全", "verdict": ALLOWED, "license": "IETF 规范",
     "use": "统一认证入口（OAuth 2.0 + JWT，PKCE）", "note": "身份源对接机构统一身份，属既有范围"},
    # ---------- 仅作对标基准：不得成为运行时依赖 ----------
    {"name": "NONMEM", "group": "对标基准", "verdict": BENCH, "license": "商业软件",
     "use": "NLME 参数与 OFV 的精度对标（偏差 ≤5%、OFV ≤1 单位）",
     "note": "只在验证报告里引用其公开基准结果，不引入、不部署、不参与运行"},
    {"name": "nlmixr", "group": "对标基准", "verdict": BENCH, "license": "GPL-3.0",
     "use": "NLME 对标（含耗时对比）", "note": "GPL 传染性，绝不进运行时；仅用于离线比对"},
    {"name": "SciPy", "group": "对标基准", "verdict": BENCH, "license": "BSD-3-Clause",
     "use": "ODE/DAE 求解器解轨迹对标（相对误差 ≤1e-6）", "note": "许可宽松，但按文档定位只作对标；若要引入须走前置审查"},
    {"name": "SUNDIALS", "group": "对标基准", "verdict": BENCH, "license": "BSD-3-Clause",
     "use": "ODE/DAE 求解器对标", "note": "同上，仅作对标"},
    {"name": "通用大模型 API（DeepSeek 等）", "group": "AI 能力", "verdict": ALLOWED_API,
     "license": "商业服务（按调用计费）", "alias": "外部 AI API",
     "use": "通用大模型的推理能力（起草、抽取、摘要），**唯一被允许的外部依赖**",
     "note": "口径变更（用户决策，晚于 V2.1）：本文档原写「不调用任何外部 AI API」，"
             "现改为允许调用通用大模型 API；其余一切仍全部自研。出站数据受分级约束，"
             "实现见 src/pmx/ai/gateway.py"},
    # ---------- 禁止 ----------
    {"name": "商业数值库（Phoenix/WinNonlin/Simcyp/GastroPlus 等）", "group": "禁止项",
     "verdict": FORBIDDEN, "license": "商业", "alias": "商业数值库",
     "use": "—", "note": "文档明确：数值内核禁用任何商业数值库；引擎全部自研"},
    {"name": "领域专用商业软件或引擎内核（第三方 PK/PD、PBPK、统计求解器实现）",
     "group": "禁止项", "verdict": FORBIDDEN, "license": "商业",
     "use": "—", "note": "通用大模型 API 之外一律自研；引擎算法不得外包给第三方实现"},
    # ---------- 对外接口支持 ----------
    {"name": "R", "group": "对外接口支持", "verdict": INTERFACE, "license": "GPL-2/3",
     "use": "对外提供 Python/R SDK，让统计师在 R 里调用平台",
     "note": "R 是**客户端语言**，不是平台运行时依赖；SDK 由平台自研，公共测试套件守护双侧语义一致"},
    # ---------- 缺口：文档未点名但实施必需 ----------
    {"name": "本地推理框架（vLLM/TensorRT-LLM 等，未选型）", "group": "AI 能力",
     "verdict": GAP, "license": "待定", "use": "自部署模型与微调（现为可选路径）",
     "note": "口径变更后：通用能力改走外部 API，本地自部署不再是 P1 必需项；"
             "若甲方要求数据不出域，再回到这条路径并立项选型"},
    {"name": "向量检索库（pgvector/Milvus 等，未选型）", "group": "AI 能力", "verdict": GAP,
     "license": "待定", "use": "知识库检索（RAG）", "note": "文档未点名；倾向 pgvector 以少引入一套组件"},
    {"name": "离线密码学/签名库（未选型）", "group": "治理", "verdict": GAP, "license": "待定",
     "use": "电子签名内容哈希与签名（GOV-05）", "note": "当前用标准库 hashlib；签名算法与密钥托管须专项选型"},
    {"name": "文档转换与 PDF 生成（未选型）", "group": "报告", "verdict": GAP, "license": "待定",
     "use": "报告成文与 PDF 归档（REP-02/03）", "note": "文档未点名；本轮交付的 docx 生成用的是 python-docx（MIT）"},
]

# 判定 → 门禁口径
GATE_STATUS = {ALLOWED: "allowed", ALLOWED_API: "allowed-external-api",
               BENCH: "benchmark-only", FORBIDDEN: "forbidden",
               GAP: "gap", INTERFACE: "interface-only"}


def scan_docx(keywords: list[str]) -> dict[str, list[str]]:
    """在 V2.1 里逐个找组件出现的位置，返回 组件 → [「章节路径 ｜ 原文片段」]。"""
    from docx import Document

    doc = Document(str(DOCX))
    path: list[str] = []
    hits: dict[str, list[str]] = {k: [] for k in keywords}
    for para in doc.paragraphs:
        style = para.style.name or ""
        text = para.text.strip()
        if not text:
            continue
        if style.startswith("Heading") or style == "Title":
            level = 0 if style == "Title" else int(style.split()[-1])
            path = path[: level - 1] + [text]
            continue
        for kw in keywords:
            pattern = r"(?<![A-Za-z])" + re.escape(kw) + r"(?![A-Za-z])"
            match = re.search(pattern, text)
            if match:
                section = " › ".join(path[-2:]) if path else "（无标题）"
                # 摘录围绕关键词截窗，避免每条都贴同一段长段落
                start = max(0, match.start() - 45)
                excerpt = ("…" if start else "") + text[start:match.end() + 45] + "…"
                hits[kw].append(f"{section} ｜ {excerpt}")
    return hits


def main() -> None:
    aliases: dict[str, str] = {}
    for item in REGISTRY:
        alias = item.get("alias") or item["name"]
        aliases[alias] = item["name"]
    hits = scan_docx(list(aliases))

    rows = []
    for item in REGISTRY:
        alias = item.get("alias") or item["name"]
        occurrences = hits.get(alias, [])
        basis = occurrences[0] if occurrences else "文档未点名（实施补充，须走前置审查）"
        rows.append({**item, "hits": len(occurrences), "basis": basis})

    # ---------- Markdown ----------
    lines = [
        "# 定量药理学工作台 · 第三方组件清单（逐个归集）",
        "",
        "> 依据《技术方案（总体设计 · 功能级细化）V2.1》。**「依据」列由脚本扫描文档自动带出**，",
        "> 不是手写的；扫描不到出处的条目标为「文档未点名」，属实施补充，须走前置审查。",
        "> 重新生成：`python scripts/techdoc/gen_components.py`",
        "",
        "## 判定口径（摘自文档原文）",
        "",
        "1. 开源**仅用于基础设施**（操作系统、PostgreSQL、MinIO、Redis、Kubernetes、FastAPI、React、",
        "   BLAS/LAPACK 等），并须纳入前置审查与验证、登记 SBOM —— 注意「等」字：白名单是开放的，",
        "   但**每个新增件都必须先登记**，这正是 `infra/ci/components.json` 与门禁的作用。",
        "2. 数值内核基线为 C++20（ISO 标准库 + BLAS/LAPACK），**禁用任何商业数值库**。",
        "3. ~~AI 模型一律本地自部署，不调用任何外部 AI API。~~ **本版口径变更（用户决策，晚于 V2.1）**：",
        "   允许调用通用大模型 API（DeepSeek 等）——这是**唯一**被允许的外部依赖；其余全部自研。",
        "   代价与边界（必须配套）：受控/患者数据不得出站、每次调用须留痕（模型标识 + 提示词哈希 + 响应哈希），",
        "   AI 输出一律定位为初稿，未经人工定稿不得进入审批（REP-02 已实现该约束）。",
        "4. NONMEM/nlmixr 与 SciPy/SUNDIALS 只作为**精度与性能对标基准**出现，不得成为运行时依赖。",
        "5. 除通用大模型 API 外，一律自研：引擎算法、求解器、质量门、审计链、报告生成都由平台自己实现。",
        "",
        "## 汇总",
        "",
        "| 判定 | 数量 | 含义 |",
        "| --- | --- | --- |",
    ]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    meaning = {ALLOWED: "可引入，但须登记 SBOM 与前置审查",
               ALLOWED_API: "可调用，但受数据出站分级与调用留痕约束（见 src/pmx/ai/gateway.py）",
               BENCH: "只引用其公开基准结果，不进运行时",
               FORBIDDEN: "一律不得引入",
               INTERFACE: "作为客户端语言对外支持，不是平台依赖",
               GAP: "文档未点名但实施必需，须立项选型后登记"}
    for verdict, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {verdict} | {count} | {meaning[verdict]} |")

    for verdict in (ALLOWED, ALLOWED_API, BENCH, FORBIDDEN, INTERFACE, GAP):
        subset = [r for r in rows if r["verdict"] == verdict]
        if not subset:
            continue
        lines += ["", f"## {verdict}（{len(subset)} 项）", "",
                  "| 组件 | 层 | 许可证 | 用途 | 出处（扫描得到） |", "| --- | --- | --- | --- | --- |"]
        for r in subset:
            lines.append(f"| {r['name']} | {r['group']} | {r['license']} | {r['use']} | {r['basis']} |")

    lines += ["", "## 自研边界（第三方清单的反面）", "",
              "引擎与算法**全部自研**，第三方只允许出现在基础设施与胶水层。必须自己写的部分：",
              "NCA、NLME（FOCE-I/SAEM）、PBPK、PBBM、贝叶斯 MCMC、QSP、ODE/DAE 求解器、优化算法库、",
              "四眼与电子签名、质量门状态机、审计哈希链、报告与申报产物生成。",
              "第三方数值库（含 SciPy/SUNDIALS 的求解器）不得替代这些实现，只能用来对答案。", ""]
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")

    # ---------- CSV ----------
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["name", "group", "verdict", "license", "use",
                                                "note", "hits", "basis"])
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in writer.fieldnames})

    # ---------- 门禁登记表 ----------
    registry = {
        "generated_from": "scripts/techdoc/gen_components.py",
        "policy": "任何未在此登记的依赖一律被 infra/ci/license_gate.py 拦下",
        "components": [{"name": r["name"], "status": GATE_STATUS[r["verdict"]],
                        "license": r["license"], "group": r["group"], "basis": r["basis"]}
                       for r in rows],
        # 门禁查的是 Python 包名，这里给出可安装包 → 许可证的映射
        "python_packages": {"fastapi": "MIT", "uvicorn": "BSD-3-Clause", "sqlalchemy": "MIT",
                            "pydantic": "MIT", "openpyxl": "MIT", "pytest": "MIT",
                            "httpx": "BSD-3-Clause",
                            "paddleocr": "Apache-2.0", "paddlepaddle": "Apache-2.0"},
    }
    OUT_JSON.write_text(json.dumps(registry, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"写 {OUT_MD}")
    print(f"写 {OUT_CSV}")
    print(f"写 {OUT_JSON}：共 {len(rows)} 项，判定分布 {counts}")


if __name__ == "__main__":
    main()
