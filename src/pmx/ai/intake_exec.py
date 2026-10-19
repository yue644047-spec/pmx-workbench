# -*- coding: utf-8 -*-
"""受理单的执行器：把计划里的步骤真正跑起来，并在需要人决策处停下。

原则：
1. **每一步都留结果**（成功/失败/跳过 + 关键数值），失败就停，不带着错继续往下跑。
2. **需要人决策的地方必须停**：例如锁库要双签、跑分析前要确认数据版本。
   执行器不会替人签字，也不会替人决定"要不要继续"。
3. **可解释**：返回里说清"做了什么、得到什么、为什么停"。
"""

from __future__ import annotations

import hashlib
from typing import Any, Sequence

from ..engine.contracts import TaskSpec
from .intake import IntakeSession, get_session
from .reproduce import align_metrics, compare_and_record, extract_paper


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def execute_plan(*, session_id: str, project_id: str, dataset_code: str,
                 rows: Sequence[dict[str, Any]], registry: Any,
                 importer: Any = None, qc_runner: Any = None) -> dict[str, Any]:
    """执行受理单的计划。返回每步结果、是否停在决策点、以及下一步要人做什么。

    importer / qc_runner 是可注入的真实服务函数（导入、质检）；
    不注入时对应步骤标记为 skipped 并说明原因——**不假装做过**。
    """
    intake: IntakeSession = get_session(session_id)
    extracted = extract_paper(intake.text)
    plan = intake.plan(extracted)
    steps: list[dict[str, Any]] = []
    if not rows:
        return {"session_id": session_id, "steps": steps, "awaiting": {
            "decision": "data", "question": "还没有数据：请上传数据文件（CSV），我再继续。"}}

    object_key = ""
    if importer is not None:
        try:
            record = importer(project_id=project_id, rows=rows, dataset_code=dataset_code)
            object_key = getattr(record, "object_key", "") or ""
            steps.append({"step": "import", "status": "ok",
                          "detail": f"已登记 {dataset_code}（{len(rows)} 行）",
                          "object_key": object_key})
        except Exception as exc:                    # noqa: BLE001 失败要停，不带着错继续
            steps.append({"step": "import", "status": "failed",
                          "detail": f"{type(exc).__name__}: {exc}"})
            return {"session_id": session_id, "steps": steps, "awaiting": {
                "decision": "fix_import", "question": "导入没成功，需要你先处理这一处。",
                "detail": str(exc)[:300]}}
    else:
        steps.append({"step": "import", "status": "skipped",
                      "detail": "未接入导入服务（调用方需注入 importer）"})

    if qc_runner is not None:
        try:
            report = qc_runner(project_id=project_id, dataset_code=dataset_code, rows=rows)
            passed = bool(getattr(report, "passed", False))
            steps.append({"step": "qc", "status": "ok" if passed else "failed",
                          "detail": f"质量校验{'通过' if passed else '未通过'}",
                          "report": getattr(report, "id", "")})
            if not passed:
                return {"session_id": session_id, "steps": steps, "awaiting": {
                    "decision": "fix_qc", "question": "质量校验没通过，要不要我列出问题项？"}}
        except Exception as exc:                    # noqa: BLE001
            steps.append({"step": "qc", "status": "failed",
                          "detail": f"{type(exc).__name__}: {exc}"})
            return {"session_id": session_id, "steps": steps, "awaiting": {
                "decision": "fix_qc", "question": "质量校验跑不起来，需要你看一下原因。",
                "detail": str(exc)[:300]}}
    else:
        steps.append({"step": "qc", "status": "skipped", "detail": "未接入质检服务"})

    # ---- 跑算法：走引擎注册表（失败即停） ----
    algorithm = (intake.answers.get("algorithm") or "").strip()
    engine_ref = "nca@1.0.0"
    if algorithm and algorithm not in ("不确定",):
        mapping = {"NCA": "nca@1.0.0", "群体PK": "nlme@1.0.0", "NLME": "nlme@1.0.0",
                   "PBPK": "pbpk@1.0.0", "PBBM": "pbbm@1.0.0", "QSP": "qsp@1.0.0",
                   "贝叶斯": "bayes@1.0.0"}
        engine_ref = mapping.get(algorithm.split(",")[0].strip(), "nca@1.0.0")
    task = TaskSpec(task_id=f"intake-{_fingerprint(session_id, dataset_code)}",
                    task_type="NCA", engine_ref=engine_ref, dataset_ref=dataset_code,
                    params={"rows": list(rows),
                            "config": {"dose": 100.0, "route": "IV", "dose_times": [0.0]}})
    try:
        result = registry.dispatch(task)
    except Exception as exc:                        # noqa: BLE001
        steps.append({"step": "run", "status": "failed",
                      "detail": f"{type(exc).__name__}: {exc}"})
        return {"session_id": session_id, "steps": steps, "awaiting": {
            "decision": "fix_run", "question": "算法没能跑起来，需要你先定一下用哪个引擎。",
            "detail": str(exc)[:300]}}
    if result.status != "成功":
        steps.append({"step": "run", "status": "failed",
                      "detail": result.diagnostics.get("error", "引擎执行失败")})
        return {"session_id": session_id, "steps": steps, "awaiting": {
            "decision": "fix_run", "question": "算法执行失败，要不要我换个引擎再试？"}}

    computed: dict[str, float] = {}
    for subject in result.parameters.get("subjects", []):
        for name, value in (subject.get("params") or {}).items():
            if isinstance(value, (int, float)):
                computed.setdefault(name.lower(), float(value))
    steps.append({"step": "run", "status": "ok",
                  "detail": f"{engine_ref} 跑完，得到 {len(computed)} 个指标",
                  "engine_ref": engine_ref})

    # ---- 对比：有报告值才比，没有就说明 ----
    aligned, unmatched = align_metrics(extracted.reported, computed)
    if aligned:
        record = compare_and_record(paper=extracted, computed=computed,
                                    engine_ref=engine_ref,
                                    kernel_build=result.diagnostics.get("kernel_build", ""),
                                    dataset_hash=object_key)
        steps.append({"step": "compare",
                      "status": "ok" if record.reproduced else "mismatch",
                      "detail": ("与文档数值一致" if record.reproduced
                                 else "与文档数值不一致"),
                      "computed": computed,
                      "deviations": record.deviations,
                      "fingerprint": record.fingerprint,
                      "reasons": record.reasons})
        if unmatched:
            steps[-1]["unmatched"] = unmatched
    else:
        steps.append({"step": "compare", "status": "skipped",
                      "detail": "文档里没有可比对的数值指标，跳过对比"})

    # ---- 停下来等决策：锁库要双签，这个决定不能替人做 ----
    return {"session_id": session_id, "steps": steps, "awaiting": {
        "decision": "lock_dataset",
        "question": f"数据和结果已就绪。要不要把 {dataset_code} 锁库？"
                    "锁库后数据不可再改，需要你和另一位同事双签。",
        "options": [{"value": "lock", "label": "去锁库（需要双签）"},
                    {"value": "later", "label": "先不锁，我还要核对"}]}}
