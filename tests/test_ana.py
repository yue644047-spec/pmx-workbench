# -*- coding: utf-8 -*-
"""ANA-01 数据探索 与 ANA-02 NCA 分析的验收测试（V2.1 场景链 S1 的计算环节）。

解析解基准：一室静脉推注 C(t) = C0·e^(−k·t)，
理论值 λz = k、t½ = ln2/k、AUC∞ = C0/k、CL = Dose/AUC∞ = k·V、Vss = V（IV 推注一室）。
用它来验「对标文献时参数相对偏差 ≤ 1%」这条验收标准。
"""

from __future__ import annotations

import math
import time

import pytest

from pmx.ana.nca import NcaConfig, nca_subject, relative_deviation
from pmx.ana.service import AnalysisService
from pmx.errors import DatasetNotLocked, PlatformError
from pmx.ext.service import QcSpec

K, V, DOSE = 0.15, 10.0, 100.0
C0 = DOSE / V


def decay_rows(subjects=("S1",), t_end=12.0, step=0.25, flag="") -> list[dict]:
    rows = []
    t = 0.0
    while t <= t_end + 1e-9:
        for sid in subjects:
            rows.append({"USUBJID": sid, "TIME": f"{t:g}", "CONC": f"{C0 * math.exp(-K * t):.6f}",
                         "FLAG": flag})
        t += step
    return rows


@pytest.fixture()
def ana(session, store) -> AnalysisService:
    return AnalysisService(session, store)


def prepare_locked(session, ext, dat, project, tmp_path, text: str, code: str) -> str:
    src = tmp_path / f"{code}.csv"
    src.write_text(text, encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code=code, project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    rows = []
    reader = text.strip().splitlines()
    header = reader[0].split(",")
    for line in reader[1:]:
        rows.append(dict(zip(header, line.split(","))))
    ext.run_qc(project_id=project.id, dataset_code=code, rows=rows, actor="u-dm",
               spec=QcSpec(required=("USUBJID", "TIME", "CONC")))
    dat.lock(dataset_code=code, version=1, actor="u-dm",
             signatures={"数据管理员": "u-dm", "项目负责人": "u-owner"})
    return code


# ---------------- ANA-02 NCA ----------------

def test_NCA对标解析解_参数相对偏差不超过一个百分点():
    """验收②：λz、t½、AUC∞、CL、Vss 相对偏差均 ≤ 1%。"""
    rows = decay_rows()
    config = NcaConfig(auc_method="lin_up_log_down", dose=DOSE, route="IV", dose_times=[0.0])
    result = nca_subject("S1", [float(r["TIME"]) for r in rows],
                         [float(r["CONC"]) for r in rows], config)
    assert result.reportable, result.reason
    p = result.params
    checks = {
        "lambda_z": (p["lambda_z"], K),
        "half_life": (p["half_life"], math.log(2) / K),
        "AUC_inf": (p["AUC_inf"], C0 / K),
        "CL": (p["CL"], K * V),
        "Vss": (p["Vss"], V),
    }
    for name, (estimated, reference) in checks.items():
        dev = relative_deviation(estimated, reference)
        assert dev <= 0.01, f"{name} 相对偏差 {dev:.2%} 超过 1%（估计 {estimated} vs 理论 {reference}）"


def test_NCA线性梯形法同样满足一个百分点偏差():
    rows = decay_rows(step=0.05)
    config = NcaConfig(auc_method="linear", dose=DOSE, route="IV", dose_times=[0.0])
    result = nca_subject("S1", [float(r["TIME"]) for r in rows],
                         [float(r["CONC"]) for r in rows], config)
    assert relative_deviation(result.params["AUC_inf"], C0 / K) <= 0.01


def test_NCA单受试者单次给药耗时低于1秒(ana, project, locked_dataset, session):
    """验收①：性能基线 < 1 秒。这里直接跑 200 点的单受试者算例并计时。"""
    rows = decay_rows(t_end=50.0, step=0.25)
    config = NcaConfig(dose=DOSE, route="IV", dose_times=[0.0])
    started = time.perf_counter()
    out = ana.run_nca(project_id=project.id, dataset_code=locked_dataset, rows=rows,
                      config=config, actor="u-dm", engine_ref="NCA@1.0.0")
    wall = time.perf_counter() - started
    assert out["elapsed_ms"] < 1000 and wall < 1.5


def test_NCA末端相点数不足个体被标记不可报且不进可报结果(ana, project, locked_dataset, session):
    """验收③：点不足的个体不可报、附原因、不出现可报结果中。"""
    rows = [{"USUBJID": "S-BAD", "TIME": "0", "CONC": "10"},
            {"USUBJID": "S-BAD", "TIME": "1", "CONC": "8"}]
    rows += [{"USUBJID": "S-OK", "TIME": t, "CONC": c} for t, c in
             [(0, 10.0), (1, 8.6), (2, 7.4), (4, 5.5), (6, 4.1), (8, 3.0), (12, 1.7)]]
    out = ana.run_nca(project_id=project.id, dataset_code=locked_dataset, rows=rows,
                      config=NcaConfig(dose=DOSE, route="IV", dose_times=[0.0]), actor="u-dm")
    assert out["reportable"] == 1
    assert out["not_reportable"] and out["not_reportable"][0]["subject"] == "S-BAD"
    reportable = ana.reportable_results(out["run_id"])
    assert [r["subject_id"] for r in reportable] == ["S-OK"]
    assert all(r["params"].get("lambda_z") for r in reportable)


def test_NCA外推占比超阈值时告警(ana, project, locked_dataset):
    """验收④：采样过短导致外推占比超阈值 → 告警（但仍可报，交人工判断）。"""
    rows = [{"USUBJID": "S1", "TIME": t, "CONC": c} for t, c in
            [(0, 10.0), (0.5, 9.3), (1, 8.6), (1.5, 8.0), (2, 7.4)]]
    out = ana.run_nca(project_id=project.id, dataset_code=locked_dataset, rows=rows,
                      config=NcaConfig(dose=DOSE, route="IV", dose_times=[0.0]), actor="u-dm")
    assert out["warnings"] and any("外推占比" in w for w in out["warnings"])


def test_NCA给药信息缺失拒绝运行并列出缺项(ana, project, locked_dataset, audit_reader, session):
    """验收④：给药信息缺失 → 拒绝运行并列出缺项，且留拒绝审计。"""
    from pmx.ana.nca import MissingDosingInfo

    with pytest.raises(MissingDosingInfo) as exc:
        ana.run_nca(project_id=project.id, dataset_code=locked_dataset, rows=decay_rows(),
                    config=NcaConfig(), actor="u-dm")
    assert "dose" in str(exc.value) and "route" in str(exc.value)
    session.commit()
    assert any(e.action == "deny" and "给药信息缺失" in e.reason
               for e in audit_reader(object_type="analysis_run"))


# ---------------- ANA-01 探索 ----------------

def test_探索前后行数不变且离群点仅标记(ana, project, locked_dataset):
    """验收①：只标记不剔除——行数前后一致，原数据列表未被改动。"""
    rows = decay_rows(subjects=("S1", "S2"), t_end=4.0, step=1.0)
    rows.append({"USUBJID": "S3", "TIME": "0", "CONC": "1.0", "FLAG": ""})
    rows.append({"USUBJID": "S3", "TIME": "1", "CONC": "1.1", "FLAG": ""})
    rows.append({"USUBJID": "S3", "TIME": "2", "CONC": "50.0", "FLAG": ""})   # 明显离群
    rows.append({"USUBJID": "S3", "TIME": "3", "CONC": "1.2", "FLAG": ""})
    snapshot = [dict(r) for r in rows]

    out = ana.run_exploration(project_id=project.id, dataset_code=locked_dataset, rows=rows,
                              actor="u-dm")
    assert out["rows_in"] == out["rows_out"] == len(snapshot)
    assert rows == snapshot                                   # 原始数据一字未改
    assert any(m["subject_id"] == "S3" for m in out["outlier_marks"])
    assert all(m["handling"].startswith("仅标记") for m in out["outlier_marks"])


def test_重复时点阻断探索并列出明细(ana, project, locked_dataset, audit_reader, session):
    """验收③：同一受试者重复时点 → 阻断并列出明细。"""
    from pmx.ana.explore import DuplicateTimepoint

    rows = decay_rows(subjects=("S1",), t_end=2.0, step=1.0)
    rows.append({"USUBJID": "S1", "TIME": "1", "CONC": "9.9", "FLAG": ""})   # 重复时点
    with pytest.raises(DuplicateTimepoint) as exc:
        ana.run_exploration(project_id=project.id, dataset_code=locked_dataset, rows=rows,
                            actor="u-dm")
    assert exc.value.details and exc.value.details[0]["subject_id"] == "S1"
    session.commit()
    assert any(e.action == "deny" and "重复时点" in e.reason
               for e in audit_reader(object_type="analysis_run"))


def test_BLQ比例超阈值给建模假设提示(ana, project, locked_dataset):
    """验收②：BLQ 比例超阈值 → 输出建模假设说明提示。"""
    rows = decay_rows(subjects=("S1",), t_end=2.0, step=1.0)
    for i, row in enumerate(rows):
        row["FLAG"] = "BLQ" if i % 2 == 0 else ""
    out = ana.run_exploration(project_id=project.id, dataset_code=locked_dataset, rows=rows,
                              actor="u-dm")
    assert out["blq_ratio"] > 0.3
    assert any("BLQ" in w for w in out["warnings"])


def test_离群点处置须人工签署并留痕(ana, project, locked_dataset, session, audit_reader):
    """验收④：未签署的处置被拒；签署后生效并进审计。"""
    out = ana.run_exploration(project_id=project.id, dataset_code=locked_dataset,
                              rows=decay_rows(t_end=2.0, step=1.0), actor="u-dm")
    with pytest.raises(PlatformError):
        ana.sign_outlier_decision(run_id=out["run_id"], subject_id="S1", row_ref=3,
                                  decision="排除", signed_by="")
    signed = ana.sign_outlier_decision(run_id=out["run_id"], subject_id="S1", row_ref=3,
                                       decision="保留", signed_by="u-dm", note="复核后保留")
    assert signed.signed_by == "u-dm"
    session.commit()
    assert any(e.action == "sign" and e.object_type == "outlier_decision"
               for e in audit_reader(object_type="outlier_decision"))


# ---------------- 前置：QG2 门 ----------------

def test_未过QG2的数据集不能做分析(ana, ext, dat, project, tmp_path):
    src = tmp_path / "open.csv"
    src.write_text("USUBJID,TIME,CONC\nS1,0,10\nS1,1,8.6\n", encoding="utf-8")
    rec = ext.import_file(project_id=project.id, path=src, actor="u-dm")
    dat.register(dataset_code="DS-NOLOCK", project_id=project.id, layer="L0", actor="u-dm",
                 source_object_key=rec.object_key)
    with pytest.raises(DatasetNotLocked):
        ana.load_rows(dataset_code="DS-NOLOCK", dataset_version=1)


def test_从L0对象读行到NCA的端到端(ana, ext, dat, project, tmp_path, session):
    """S1 链的计算入口：导入 → 登记 → 质检 → 锁库 → 读行 → NCA。"""
    lines = ["USUBJID,TIME,CONC,FLAG"]
    lines += [f"S1,{t:g},{C0 * math.exp(-K * t):.6f}," for t in
              (0, 0.5, 1, 1.5, 2, 3, 4, 6, 8, 12)]
    code = prepare_locked(session, ext, dat, project, tmp_path, "\n".join(lines) + "\n", "DS-E2E")
    rows = ana.load_rows(dataset_code=code, dataset_version=1)
    out = ana.run_nca(project_id=project.id, dataset_code=code, rows=rows,
                      config=NcaConfig(auc_method="lin_up_log_down", dose=DOSE, route="IV",
                                       dose_times=[0.0]),
                      actor="u-dm", engine_ref="NCA@1.0.0")
    assert out["reportable"] == 1
    params = ana.reportable_results(out["run_id"])[0]["params"]
    assert relative_deviation(params["AUC_inf"], C0 / K) <= 0.01


def test_服务层NCA确实走Cpp内核():
    """下沉后的关键断言：数值路径必须是 C++ 内核，不许悄悄回退还声称下沉完成。

    内核未构建的机器（如未装 C++ 工具链的 CI）跳过本用例；
    「必须有内核」这条硬门禁由 CI 的 kernel job 用 `assert nca.KERNEL_ACTIVE` 把关。
    """
    from pmx.ana import nca

    if not nca.KERNEL_ACTIVE:
        pytest.skip(f"C++ 内核未构建：{nca.KERNEL_NOTE}")
    assert "C++20 内核" in nca.KERNEL_NOTE
    # 内核在场时，模块级函数也应走 C++（用解析解数据交叉核对）
    value = nca.trapezoid([0.0, 1.0], [1.0, 0.5])
    assert abs(value - 0.75) < 1e-12


def test_Python参考实现仍保留作对照():
    """参考实现不能删：它是双实现交叉验证的另一半，也是降级时的兜底。"""
    from pmx.ana import nca_reference

    assert hasattr(nca_reference, "nca_subject")
    assert abs(nca_reference.trapezoid([0.0, 1.0], [1.0, 0.5]) - 0.75) < 1e-12
