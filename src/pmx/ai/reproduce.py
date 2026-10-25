# -*- coding: utf-8 -*-
"""论文复现智能体（最小可信闭环）。

流程：论文文本 → 抽取算法/数据来源/报告指标 → 取数据 → 走引擎注册表计算 → 与论文报告值比对 → 记录算法指纹。

**边界写在这里，避免被误读成"能读懂任意论文"：**
- 抽取是**规则式**（DOI、URL、GEO/NCT/ClinVar 类 accession、`指标 = 数值 单位` 行），
  规则抽不到就进 `missing` 列表，**绝不编造**。LLM 抽取是可选增强（`extractor` 可注入），不是必需。
- 数据下载默认**关闭**：只接受白名单主机的 http(s)、限 50MB、按 sha256 落库；
  测试与离线环境注入假的取数函数即可，不需要联网。
- 复现判据：把论文报告值与重算值并列，偏差超阈值 → `reproduced=False` 并写明原因。
  **不允许"跑出来了就算复现成功"**。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
URL_RE = re.compile(r"https?://[^\s<>\"']+")
ACCESSION_RE = re.compile(r"\b(GSE\d{3,7}|PRJNA\d+|NCT\d{8}|E-MTAB-\d+|phs\d{6})\b")
METRIC_RE = re.compile(
    r"(?P<name>[A-Za-z][A-Za-z0-9_\- ]{1,30}?)\s*[=:：]\s*(?P<value>-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
    r"\s*(?P<unit>%|h|hr|hours|mg/L|ng/mL|L/h|mL/min)?")
# 这些"看起来像指标"的字段不是结果指标，必须排除，否则 doi 会被当成 CL 那样的数值
_NOT_METRICS = {"doi", "url", "pmid", "isbn", "issn", "version", "page", "figure"}
# 单字母（或两字母但短）的药动学参数是常规写法，别被长度过滤误杀
_SHORT_METRICS = {"v", "cl", "ka", "t"}

ALGORITHM_HINTS = (
    "非房室分析", "NCA", "非线性混合效应", "NLME", "FOCE", "PBPK", "PBBM", "QSP",
    "贝叶斯", "MCMC", "蒙特卡洛",
)

DEFAULT_ALLOWED_HOSTS = ("pubmed.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov", "ftp.ncbi.nlm.nih.gov",
                         "www.ebi.ac.uk", "raw.githubusercontent.com")


@dataclass
class PaperRecord:
    title: str = ""
    doi: str = ""
    dataset_urls: list[str] = field(default_factory=list)
    accessions: list[str] = field(default_factory=list)
    algorithms: list[str] = field(default_factory=list)
    reported: dict[str, float] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    # LLM 抽取相关：每条字段来自规则还是模型、以及两者冲突但未被采纳的地方。
    # 冲突**不静默丢弃**，要能被审阅人看到。
    sources: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"title": self.title, "doi": self.doi, "dataset_urls": self.dataset_urls,
                "accessions": self.accessions, "algorithms": self.algorithms,
                "reported": self.reported, "missing": self.missing,
                "sources": self.sources, "conflicts": self.conflicts}


def _first_line(text: str) -> str:
    for line in text.splitlines():
        cleaned = line.strip()
        if len(cleaned) >= 8:
            return cleaned[:200]
    return ""


def extract_paper(text: str) -> PaperRecord:
    """规则式抽取。抽不到的一律进 missing，不猜。"""
    if not text or not text.strip():
        raise ValueError("论文文本为空")
    record = PaperRecord(title=_first_line(text))

    doi = DOI_RE.search(text)
    if doi:
        record.doi = doi.group(0).rstrip(".,;)")
    else:
        record.missing.append("doi")

    seen: set[str] = set()
    for url in URL_RE.findall(text):
        url = url.rstrip(".,;)")
        if url not in seen:
            seen.add(url)
            record.dataset_urls.append(url)
    record.accessions = sorted(set(ACCESSION_RE.findall(text)))
    if not record.dataset_urls and not record.accessions:
        record.missing.append("dataset_source")

    algorithms = [hint for hint in ALGORITHM_HINTS if hint.lower() in text.lower()]
    record.algorithms = algorithms
    if not algorithms:
        record.missing.append("algorithm")

    for match in METRIC_RE.finditer(text):
        name = match.group("name").strip().lower().replace(" ", "_")
        if (len(name) < 2 and name not in _SHORT_METRICS) or name.isdigit() or name in _NOT_METRICS:
            continue
        try:
            record.reported[name] = float(match.group("value"))
        except ValueError:                      # pragma: no cover - 正则已保证可转
            continue
    if not record.reported:
        record.missing.append("reported_metrics")
    return record


class DownloadRefused(RuntimeError):
    """下载被策略拒绝（主机不在白名单、非 http(s)、体积超限）。"""


Fetcher = Callable[[str], bytes]


def fetch_dataset(url: str, *, fetcher: Fetcher | None = None,
                  allowed_hosts: Iterable[str] = DEFAULT_ALLOWED_HOSTS,
                  max_bytes: int = 50 * 1024 * 1024) -> tuple[str, int]:
    """取数据集内容并返回 (sha256, 字节数)。

    默认**不联网**：没有注入 fetcher 就报错，避免在生产里悄悄下载任意 URL。
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise DownloadRefused(f"只允许 http(s)：{url}")
    if parsed.hostname not in set(allowed_hosts):
        raise DownloadRefused(f"主机不在白名单：{parsed.hostname}")
    if fetcher is None:
        raise DownloadRefused("未提供取数实现：默认禁止联网下载（请注入 fetcher 或改用上传）")
    payload = fetcher(url)
    if not isinstance(payload, (bytes, bytearray)):
        raise DownloadRefused("取数实现必须返回 bytes")
    if len(payload) > max_bytes:
        raise DownloadRefused(f"内容超过上限：{len(payload)} > {max_bytes}")
    return hashlib.sha256(bytes(payload)).hexdigest(), len(payload)


@dataclass
class ReproductionRecord:
    algorithm: str = ""
    engine_ref: str = ""
    kernel_build: str = ""
    dataset_hash: str = ""
    seed: int | None = None
    computed: dict[str, float] = field(default_factory=dict)
    reported: dict[str, float] = field(default_factory=dict)
    deviations: dict[str, float] = field(default_factory=dict)
    reproduced: bool = False
    tolerance: float = 0.10
    reasons: list[str] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        """算法指纹：把"用了什么引擎、什么内核、什么数据、什么种子"固化成可追溯的哈希。"""
        payload = json.dumps({"algorithm": self.algorithm, "engine_ref": self.engine_ref,
                              "kernel_build": self.kernel_build,
                              "dataset_hash": self.dataset_hash, "seed": self.seed},
                             sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compare_and_record(*, paper: PaperRecord, computed: dict[str, float],
                       engine_ref: str, kernel_build: str, dataset_hash: str = "",
                       seed: int | None = None, tolerance: float = 0.10) -> ReproductionRecord:
    """把论文报告值与重算值并列；超阈值就判"未复现"，不给模糊结论。"""
    record = ReproductionRecord(algorithm=",".join(paper.algorithms) or "未识别",
                                engine_ref=engine_ref, kernel_build=kernel_build,
                                dataset_hash=dataset_hash, seed=seed,
                                computed=dict(computed), reported=dict(paper.reported),
                                tolerance=tolerance)
    common = [name for name in paper.reported if name in computed]
    if not common:
        record.reasons.append("论文报告值与本次计算值没有同名指标，无法比对")
        return record
    worst = 0.0
    for name in common:
        reference = paper.reported[name]
        value = computed[name]
        deviation = abs(value - reference) / abs(reference) if reference else float("inf")
        record.deviations[name] = deviation
        worst = max(worst, deviation)
    record.reproduced = worst <= tolerance
    if not record.reproduced:
        record.reasons.append(
            f"最大相对偏差 {worst:.2%} 超过容差 {tolerance:.0%}")
    if paper.missing:
        record.reasons.append(f"抽取缺失字段：{', '.join(paper.missing)}")
    return record


# ---------------- LLM 增强抽取 ----------------

LLM_FIELDS = ("title", "doi", "dataset_urls", "accessions", "algorithms", "reported")

LLM_PROMPT = """你是严格的论文信息抽取器。只输出一个 JSON 对象，不要解释、不要 Markdown。
字段（没有就给 null，**绝对不要猜测或补全**）：
- title: string|null
- doi: string|null（形如 10.xxxx/yyy）
- dataset_urls: string[]（论文中给出的数据下载地址）
- accessions: string[]（GSE/PRJNA/NCT/phs 等公开库编号）
- algorithms: string[]（如 NCA、NLME、FOCE、PBPK、PBBM、QSP、贝叶斯、MCMC）
- reported: object（结果指标名 → 数值，只放论文明确给出的数字；单位不要混进数值）
论文文本如下（--- 之间）：
---
{text}
---
"""


class LlmExtractionError(RuntimeError):
    """LLM 抽取失败：不是"退回规则"的借口，必须让调用方看到失败原因。"""


def _parse_llm_json(text: str) -> dict[str, Any]:
    """从模型输出里取出 JSON。取不出就报错，不猜。"""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise LlmExtractionError("模型输出里没有 JSON 对象")
    try:
        payload = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError as exc:
        raise LlmExtractionError(f"模型输出不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise LlmExtractionError("模型输出的 JSON 不是对象")
    return payload


def _clean_llm_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """只保留白名单字段，并做类型收敛；类型不对的丢弃而不是硬转。"""
    clean: dict[str, Any] = {}
    for field_name in LLM_FIELDS:
        value = payload.get(field_name)
        if value is None:
            continue
        if field_name in ("dataset_urls", "accessions", "algorithms"):
            if isinstance(value, list):
                items = [str(item).strip() for item in value if str(item).strip()]
                if items:
                    clean[field_name] = items
        elif field_name == "reported":
            if isinstance(value, dict):
                numbers = {}
                for key, raw in value.items():
                    try:
                        numbers[str(key).strip().lower().replace(" ", "_")] = float(raw)
                    except (TypeError, ValueError):
                        continue          # 非数值一律丢弃，不"估算"
                if numbers:
                    clean[field_name] = numbers
        else:
            text = str(value).strip()
            if text and text.lower() not in ("null", "none", "n/a"):
                clean[field_name] = text
    return clean


def merge_extractions(rule: PaperRecord, llm: dict[str, Any]) -> PaperRecord:
    """规则优先、LLM 补缺；两者冲突时保留规则值并记入 conflicts（不静默）。"""
    merged = PaperRecord(title=rule.title, doi=rule.doi,
                         dataset_urls=list(rule.dataset_urls),
                         accessions=list(rule.accessions), algorithms=list(rule.algorithms),
                         reported=dict(rule.reported), missing=list(rule.missing),
                         sources=dict(rule.sources), conflicts=list(rule.conflicts))
    for field_name in ("title", "doi"):
        rule_value = getattr(rule, field_name)
        llm_value = llm.get(field_name)
        if llm_value and not rule_value:
            setattr(merged, field_name, llm_value)
            merged.sources[field_name] = "llm"
        elif llm_value and rule_value and llm_value != rule_value:
            merged.conflicts.append(f"{field_name}：规则 {rule_value!r} vs 模型 {llm_value!r}")
    for field_name in ("dataset_urls", "accessions", "algorithms"):
        llm_values = llm.get(field_name) or []
        current = list(getattr(merged, field_name))
        for value in llm_values:
            if value not in current:
                current.append(value)
                merged.sources[field_name] = "rules+llm"
        setattr(merged, field_name, current)
    for name, value in (llm.get("reported") or {}).items():
        if name not in merged.reported:
            merged.reported[name] = value
            merged.sources[f"reported.{name}"] = "llm"
        elif merged.reported[name] != value:
            merged.conflicts.append(
                f"reported.{name}：规则 {merged.reported[name]} vs 模型 {value}")
    merged.missing = [item for item in merged.missing if not _filled(merged, item)]
    return merged


def _filled(record: PaperRecord, field_name: str) -> bool:
    return bool({"doi": record.doi, "dataset_source": record.dataset_urls or record.accessions,
                 "algorithm": record.algorithms, "reported_metrics": record.reported,
                 "title": record.title}.get(field_name))


def extract_paper_with_llm(text: str, *, gateway: Any, project_id: str,
                           caller: str = "reproduce-agent",
                           model_id: str = "deepseek-chat", data_class: str = "公开",
                           trace_id: str = "") -> PaperRecord:
    """规则抽取 + LLM 补缺。LLM 不可用或输出不合规 → 抛错，由调用方决定如何处理。

    刻意不在这里"失败就默默用规则"：那会让审阅人以为结果经过了模型增强。
    """
    rule = extract_paper(text)                      # 文本为空会在这里就报错
    try:
        response = gateway.call(project_id=project_id, purpose="paper_extraction",
                                prompt=LLM_PROMPT.replace("{text}", text[:20000]),
                                data_class=data_class, model_id=model_id, caller=caller,
                                trace_id=trace_id)
    except Exception as exc:                        # noqa: BLE001 网关各类失败统一转义
        raise LlmExtractionError(f"模型调用失败：{type(exc).__name__}: {exc}") from exc
    raw_text = ""
    if isinstance(response, dict):
        raw_text = str(response.get("text", ""))
    if not raw_text.strip():
        raise LlmExtractionError("模型返回为空")
    payload = _parse_llm_json(raw_text)
    return merge_extractions(rule, _clean_llm_payload(payload))


# ---------------- 编排：抽取 → 跑引擎 → 比对 → 记录 ----------------

# 论文里的指标名与引擎产出名并不总一样，这里只放**明确无歧义**的映射，
# 不做模糊匹配（模糊匹配会把 Cmax 配到 AUC 上，得出错误结论）。
METRIC_ALIASES = {
    "cl": ("cl", "clearance"),
    "v": ("v", "vss", "volume"),
    "auc_inf": ("auc_inf", "aucinf"),
    "auc_last": ("auc_last", "auclast"),
    "cmax": ("cmax",),
    "half_life": ("half_life", "t12", "thalf"),
    "ka": ("ka", "absorption_rate", "ka_absorption"),
}


def align_metrics(reported: dict[str, float],
                  computed: dict[str, float]) -> tuple[dict[str, float], list[str]]:
    """把论文指标名对齐到引擎产出名。对不上的名字进 unmatched，不硬配。"""
    aligned: dict[str, float] = {}
    unmatched: list[str] = []
    for paper_name, value in reported.items():
        key = paper_name.lower().replace(" ", "_")
        match = None
        for engine_name, aliases in METRIC_ALIASES.items():
            if key in aliases and engine_name in computed:
                match = engine_name
                break
        if match:
            aligned[match] = value
        else:
            unmatched.append(paper_name)
    return aligned, unmatched


def run_reproduction(*, text: str, rows: list[dict[str, Any]], engine_ref: str,
                     registry: Any, project_id: str, dataset_ref: str = "",
                     dataset_hash: str = "", seed: int | None = None,
                     tolerance: float = 0.10, dose: float = 100.0,
                     route: str = "IV") -> dict[str, Any]:
    """一条龙：抽取论文 → 调度引擎 → 对齐指标 → 比对 → 返回可追溯记录。

    刻意不做的两件事：
    1. **不自动下载数据集**：rows 必须来自已落库的数据（调用方从预览接口取），
       否则"复现"就变成了"从任意 URL 拉数据跑一遍"。
    2. **不把对不上的指标硬配**：名字对不上就列进 unmatched，比对结果只基于能对上的。
    """
    from ..engine.contracts import TaskSpec

    paper = extract_paper(text)
    task = TaskSpec(task_id=f"repro-{abs(hash((engine_ref, dataset_ref))) % 10**8}",
                    task_type="NCA", engine_ref=engine_ref,
                    dataset_ref=dataset_ref or "adhoc",
                    params={"rows": rows, "config": {"dose": dose, "route": route,
                                                     "dose_times": [0.0]}},
                    seed=seed)
    try:
        result = registry.dispatch(task)
    except Exception as exc:                    # noqa: BLE001 契约错误也要变成"未复现 + 原因"
        return {"reproduced": False, "engine_ref": engine_ref, "paper": paper.as_dict(),
                "reasons": [f"引擎调度失败：{type(exc).__name__}: {exc}"],
                "computed": {}, "deviations": {}, "fingerprint": "", "unmatched": []}
    if result.status != "成功":
        return {"reproduced": False, "engine_ref": engine_ref, "paper": paper.as_dict(),
                "reasons": [f"引擎执行失败：{result.diagnostics.get('error', '未知')}"],
                "computed": {}, "deviations": {}, "fingerprint": ""}

    computed: dict[str, float] = {}
    for subject in result.parameters.get("subjects", []):
        for name, value in (subject.get("params") or {}).items():
            if isinstance(value, (int, float)):
                computed.setdefault(name.lower(), float(value))

    aligned, unmatched = align_metrics(paper.reported, computed)
    aligned_paper = PaperRecord(algorithms=paper.algorithms, reported=aligned,
                                missing=[m for m in paper.missing if m != "reported_metrics"])
    record = compare_and_record(paper=aligned_paper, computed=computed,
                                engine_ref=engine_ref,
                                kernel_build=result.diagnostics.get("kernel_build", ""),
                                dataset_hash=dataset_hash, seed=seed, tolerance=tolerance)
    if unmatched:
        record.reasons.append(f"论文指标未能与引擎产出对齐：{', '.join(unmatched)}")
    return {"reproduced": record.reproduced, "engine_ref": engine_ref,
            "kernel_build": record.kernel_build, "dataset_ref": dataset_ref,
            "dataset_hash": dataset_hash, "algorithm": record.algorithm,
            "computed": record.computed, "reported": in_aligned(aligned),
            "deviations": record.deviations, "tolerance": tolerance,
            "reasons": record.reasons, "fingerprint": record.fingerprint,
            "unmatched": unmatched, "paper": paper.as_dict()}


def in_aligned(aligned: dict[str, float]) -> dict[str, float]:
    return dict(aligned)
