# -*- coding: utf-8 -*-
"""用真实数据把七个引擎从接口到结果跑一遍，产出可复核的复测记录。

为什么要有这个脚本：单元测试大多用构造数据验证数学性质，
回答不了「引擎在这份真实数据上到底跑不跑得通」。
这里的输入是 R 自带数据集 Theoph（茶碱，12 名受试者、133 条实测浓度），
不是模拟生成的数据；走的是和界面完全相同的 HTTP 接口与锁库前置。

用法：
    .venv\\Scripts\\python.exe scripts\\verify_engines_real_data.py

输出：
    working/verify-engines/result.json   每个引擎的状态与关键数值
"""

from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "working" / "reproduce" / "Theoph.csv"
OUT_DIR = ROOT / "working" / "verify-engines"


def _prepare_database() -> None:
    """每个进程一个临时库：不碰开发库，结果可重复。"""
    handle, path = tempfile.mkstemp(prefix="pmx-verify-", suffix=".db")
    os.close(handle)
    os.environ["PMX_DB_URL"] = f"sqlite+pysqlite:///{path.replace(os.sep, '/')}"
    os.environ.setdefault("PMX_ENV", "TEST")
    print(f"临时库：{path}")


def _standard_rows() -> list[dict]:
    """把 Theoph 的真实列名换成受控术语（USUBJID/TIME/CONC），不改数值。"""
    rows = []
    for line in DATA.read_text(encoding="utf-8-sig").splitlines()[1:]:
        rownames, subject, wt, dose, time, conc = line.split(",")
        rows.append({"USUBJID": f"S{int(float(subject))}", "TIME": float(time),
                     "CONC": float(conc), "WT": float(wt), "DOSE": float(dose)})
    return rows


def _csv_bytes(rows: list[dict]) -> bytes:
    buffer = io.StringIO()
    buffer.write("USUBJID,TIME,CONC,WT,DOSE,STUDY\n")
    for row in rows:
        buffer.write(f"{row['USUBJID']},{row['TIME']},{row['CONC']},"
                     f"{row['WT']},{row['DOSE']},THEOP-R-{time.time_ns()}\n")
    return buffer.getvalue().encode("utf-8-sig")


def main() -> int:
    _prepare_database()
    from fastapi.testclient import TestClient

    from pmx.api.app import API_VERSION, create_app
    from pmx.bootstrap import seed
    from pmx.db import create_all, get_engine, session_scope

    create_all(get_engine())
    with session_scope(get_engine()) as session:
        seed(session)

    client = TestClient(create_app())
    admin = {"X-User-Id": "admin"}
    base = f"/api/{API_VERSION}"
    rows = _standard_rows()
    report: dict = {"dataset": str(DATA), "rows": len(rows),
                    "subjects": len({row["USUBJID"] for row in rows}), "engines": {}}

    # ---------- 真实数据入库：上传 → 质检 → 锁库 ----------
    project = client.post(f"{base}/prj/projects", headers=admin, json={
        "code": "P-VERIFY", "name": "引擎复测", "indication": "哮喘",
        "region": "NMPA", "data_class": "受控", "owner_id": "u-o",
        "compliance_owner_id": "u-q"}).json()["data"]["project_id"]
    client.post(f"{base}/prj/projects/{project}/qg0/approve",
                headers={"X-User-Id": "compliance.officer"}, json={"comment": "复测"})
    uploaded = client.post(f"{base}/ext/imports/upload", headers=admin, json={
        "project_id": project, "filename": "theoph-verify.csv",
        "content_base64": base64.b64encode(_csv_bytes(rows)).decode("ascii"),
        "kind": "csv"}, )
    assert uploaded.status_code == 201, uploaded.text
    object_key = uploaded.json()["data"]["object_key"]
    register = client.post(f"{base}/dat/datasets", headers=admin, json={
        "dataset_code": "DS-THEOP", "project_id": project, "layer": "L0",
        "domain": "RAW", "source_object_key": object_key})
    print("project =", project)
    print("object_key =", object_key)
    print("register =", register.status_code, register.text[:400])
    assert register.status_code == 201, register.text
    qc = client.post(f"{base}/ext/qc", headers=admin, json={
        "project_id": project, "dataset_code": "DS-THEOP", "rows": rows,
        "spec": {"required": ["USUBJID", "TIME", "CONC"],
                 "numeric": ["TIME", "CONC"]}})
    assert qc.json()["data"]["passed"] is True, qc.text

    for user_id, role in (("u-dm", "数据管理员"), ("u-owner", "项目负责人")):
        client.post(f"{base}/gov/users", headers=admin, json={
            "user_id": user_id, "display_name": user_id, "department": "复测"})
        client.post(f"{base}/gov/users/{user_id}/roles", headers=admin, json={
            "role": role, "scope": "project", "project_id": project})
    for user_id, role in (("u-dm", "数据管理员"), ("u-owner", "项目负责人")):
        signed = client.post(f"{base}/dat/datasets/DS-THEOP/lock/sign",
                             headers={"X-User-Id": user_id},
                             json={"version": 1, "role": role, "comment": "复测签署"})
        assert signed.status_code == 200, signed.text
    lock_state = client.get(f"{base}/dat/datasets/DS-THEOP/lock/signatures",
                            headers=admin, params={"version": 1}).json()["data"]
    report["lock"] = {"locked": lock_state["locked"],
                      "signers": {item["role"]: item["signer"]
                                  for item in lock_state["signed"]}}

    # ---------- 1. NCA：真实浓度-时间曲线 ----------
    nca_rows = [{"USUBJID": row["USUBJID"], "TIME": row["TIME"], "CONC": row["CONC"]}
                for row in rows]
    nca = client.post(f"{base}/engine/tasks", headers=admin, json={
        "task_id": "verify-nca", "task_type": "NCA", "engine_ref": "nca@1.0.0",
        "dataset_ref": "DS-THEOP@1",
        "params": {"rows": nca_rows, "config": {"auc_method": "linear"}}})
    nca_body = nca.json()["data"]
    subjects = nca_body.get("parameters", {}).get("subjects", [])
    s1 = next((item["params"] for item in subjects if item["subject"] == "S1"), {})
    auc1 = s1.get("AUC_inf") or s1.get("AUC_last")
    # NCA 侧用剂量 / AUC_inf 推出 CL/F，和后面的 NLME 估计对照：
    # 两个数字差多少，比单看任何一个都更能说明问题。
    clf = []
    for item in subjects:
        auc = item["params"].get("AUC_inf") or item["params"].get("AUC_last")
        dose_mg = next(
            (row["DOSE"] * row["WT"] for row in rows if row["USUBJID"] == item["subject"]),
            None)
        if auc and dose_mg:
            clf.append(dose_mg / auc)
    report["engines"]["nca"] = {"status": nca_body["status"],
                                "subjects": len(subjects),
                                "s1_auc_inf": auc1,
                                "s1_params": s1,
                                "clf_mean_from_nca": round(sum(clf) / len(clf), 3) if clf else None,
                                "warnings": nca_body.get("warnings", [])[:5]}

    # ---------- 2. NLME：真实个体曲线做群体拟合 ----------
    by_subject: dict[str, dict] = {}
    for row in rows:
        item = by_subject.setdefault(row["USUBJID"], {
            "id": row["USUBJID"], "times": [], "obs": [], "dose": row["DOSE"],
            "weight": row["WT"]})
        # t=0 的浓度无法用口服一室模型表达（预测浓度恰为 0，残差方差不正），
        # 这是数据口径问题而不是引擎故障；拟合时剔除，原值仍留在数据集里。
        if row["TIME"] == 0:
            continue
        item["times"].append(row["TIME"])
        item["obs"].append(row["CONC"])
    nlme_subjects = [{"times": item["times"], "obs": item["obs"],
                      "dose": item["dose"] * item["weight"]}
                     for item in by_subject.values()]
    nlme = client.post(f"{base}/ana/nlme/fit", headers=admin, json={
        "subjects": nlme_subjects,
        "config": {"dose": 300.0, "route": "oral", "v": 35.0, "ka": 1.5},
        "project_id": project, "dataset_code": "DS-THEOP", "dataset_version": 1})
    nlme_payload = nlme.json()
    if nlme.status_code != 200:
        report["engines"]["nlme"] = {"status": "失败", "http": nlme.status_code,
                                     "detail": nlme_payload.get("detail")}
    else:
        nlme_body = nlme_payload["data"]
        report["engines"]["nlme"] = {"status": "成功",
                                     "cl": nlme_body.get("cl"), "ofv": nlme_body.get("ofv"),
                                     "converged": nlme_body.get("converged"),
                                     "notes": nlme_body.get("notes", [])[:3]}

    # ---------- 3. 贝叶斯：S1 的真实观测做一室后验 ----------
    subject1 = by_subject["S1"]
    bayes = client.post(f"{base}/engine/tasks", headers=admin, json={
        "task_id": "verify-bayes", "task_type": "贝叶斯", "engine_ref": "bayes@1.0.0",
        "dataset_ref": "DS-THEOP@1", "seed": 7,
        "params": {"dose": subject1["dose"] * subject1["weight"], "times": subject1["times"],
                   "obs": subject1["obs"], "sigma": 0.2, "n_iter": 4000,
                   "priors": {"cl": {"median": 3.0, "cv": 0.4},
                              "v": {"median": 35.0, "cv": 0.3}}}})
    bayes_body = bayes.json()["data"]
    report["engines"]["bayes"] = {"status": bayes_body["status"],
                                  **bayes_body.get("parameters", {})}

    # ---------- 4. 机制类引擎：输入是参数而非数据集 ----------
    pbpk = client.post(f"{base}/engine/tasks", headers=admin, json={
        "task_id": "verify-pbpk", "task_type": "PBPK", "engine_ref": "pbpk@1.0.0",
        "params": {"central_volume": 35.0, "clearance": 2.8, "dose": 300.0,
                   "t_end": 24.0,
                   "tissues": [{"name": "liver", "volume": 1.8, "blood_flow": 1.5,
                                "kp": 2.0}]}})
    report["engines"]["pbpk"] = {"status": pbpk.json()["data"]["status"],
                                 **pbpk.json()["data"].get("parameters", {})}
    report["engines"]["pbpk"]["diagnostics"] = pbpk.json()["data"].get("diagnostics")

    pbbm = client.post(f"{base}/engine/tasks", headers=admin, json={
        "task_id": "verify-pbbm", "task_type": "PBBM", "engine_ref": "pbbm@1.0.0",
        "params": {"dose": 300.0, "solubility": 8.0, "dissolution_rate": 0.8, "precipitation_rate": 0.05,
                   "permeability": 3.0, "clearance": 2.8, "central_volume": 35.0,
                   "t_end": 48.0}})
    report["engines"]["pbbm"] = {"status": pbbm.json()["data"]["status"],
                                 **pbbm.json()["data"].get("parameters", {})}
    report["engines"]["pbbm"]["diagnostics"] = pbbm.json()["data"].get("diagnostics")

    qsp = client.post(f"{base}/engine/tasks", headers=admin, json={
        "task_id": "verify-qsp", "task_type": "QSP", "engine_ref": "qsp@1.0.0",
        "params": {"dose": 50.0, "t_end": 400.0}})
    report["engines"]["qsp"] = {"status": qsp.json()["data"]["status"],
                                **qsp.json()["data"].get("parameters", {})}

    optimize = client.post(f"{base}/engine/tasks", headers=admin, json={
        "task_id": "verify-opt", "task_type": "优化", "engine_ref": "optimize@1.0.0",
        "params": {"objective": "quadratic", "target": [2.5, -1.0],
                   "x0": [0.0, 0.0], "algorithm": "bfgs"}})
    report["engines"]["optimize"] = {"status": optimize.json()["data"]["status"],
                                     **optimize.json()["data"].get("parameters", {})}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "result.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(item["status"] == "成功" for item in report["engines"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
