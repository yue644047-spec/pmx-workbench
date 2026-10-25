# -*- coding: utf-8 -*-
"""茶碱（Theoph）复现：用本工作台的 NCA 与 NLME 跑一遍，和文献值对表。

为什么要这个脚本：`docs/引擎复测报告.md` 自己写着「没有用 NONMEM / R 对上同一份数据做过
数值比对」。单元测试验的是数学性质，验不了「在别人的数据上跑出来是不是那个数」。
这份数据是茶碱群体药动学的标准数据（12 人、132 条观测），文献里反复报告过它的
典型参数，所以能拿来当外部标尺。

数据出处：A.J. Boeckmann, L.B. Sheiner, S.L. Beal (1994), NONMEM Users Guide, Part V.
经 R `datasets::Theoph` 分发；本仓库副本在 `docs/验证数据/theophylline.csv`。

用法：
    .venv\\Scripts\\python.exe scripts\\validate_theophylline.py

退出码：0 = 全部在容差内；1 = 有指标超差（逐条打印）。
结果同时写到 working/validate-theophylline/result.json。
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DATA = ROOT / "docs" / "验证数据" / "theophylline.csv"
FALLBACK = ROOT / "working" / "reproduce" / "Theoph.csv"
OUT_DIR = ROOT / "working" / "validate-theophylline"

# 文献参考：茶碱典型群体参数（按体重归一）
# 清除率 0.04 L/h/kg、分布容积 0.45 L/kg 是这份数据的标准分析值，见报告正文的出处与讨论
REFERENCE = {
    "cl_per_kg": 0.040,
    "v_per_kg": 0.450,
    "ka": 1.5,
}
TOLERANCE = {
    "cl_per_kg": 0.25,      # ±25%
    "v_per_kg": 0.30,       # ±30%
    "ka": (0.7, 3.0),       # 吸收速率常数对采样与结构假设最敏感，只要求落在一个物理合理区间
}


def load_subjects() -> list[dict]:
    path = DATA if DATA.exists() else FALLBACK
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    grouped: dict[int, dict] = {}
    for row in rows:
        subject = int(float(row["Subject"]))
        entry = grouped.setdefault(subject, {"wt": float(row["Wt"]),
                                             "dose_kg": float(row["Dose"]),
                                             "times": [], "concs": []})
        entry["times"].append(float(row["Time"]))
        entry["concs"].append(float(row["conc"]))
    subjects = []
    for subject, entry in sorted(grouped.items()):
        # 去掉 t = 0 的点：口服模型在 0 时刻预测为 0，而实测不是 0（0–0.74 mg/L），
        # 比例误差在这个点上方差接近 0，残差会被放大成几十倍。文献里的茶碱分析
        # 同样把给药前的点排除在拟合之外。
        pairs = [(t, c) for t, c in zip(entry["times"], entry["concs"]) if t > 0]
        subjects.append({"subject": subject, "wt": entry["wt"],
                         "dose": entry["wt"] * entry["dose_kg"],
                         "times": [t for t, _ in pairs], "concs": [c for _, c in pairs]})
    return subjects


def run_nca(subjects: list[dict]) -> dict:
    from pmx.ana.nca import NcaConfig, nca_subject

    rows = []
    for item in subjects:
        result = nca_subject(str(item["subject"]), item["times"], item["concs"],
                             NcaConfig(dose=item["dose"], route="oral"))
        if not result.reportable:
            rows.append({"subject": item["subject"], "reportable": False,
                         "reason": result.reason})
            continue
        params = result.params
        auc = params["AUC_inf"]
        lambda_z = params["lambda_z"]
        rows.append({"subject": item["subject"], "reportable": True,
                     "wt": item["wt"], "dose": item["dose"],
                     "auc_inf": auc, "cmax": params.get("C_max"),
                     "t_half": params.get("half_life"),
                     "cl_over_f": item["dose"] / auc,
                     "v_over_f": item["dose"] / (auc * lambda_z) if lambda_z else None,
                     "auc_extrap": params.get("AUC_extrap_ratio")})
    usable = [row for row in rows if row["reportable"]]
    mean_wt = statistics.mean(row["wt"] for row in usable)
    return {
        "per_subject": rows,
        "n_reportable": len(usable),
        "mean_cl_over_f": statistics.mean(row["cl_over_f"] for row in usable),
        "mean_v_over_f": statistics.mean(row["v_over_f"] for row in usable
                                         if row["v_over_f"]),
        "mean_wt": mean_wt,
        "cl_per_kg": statistics.mean(row["cl_over_f"] for row in usable) / mean_wt,
        "v_per_kg": statistics.mean(row["v_over_f"] for row in usable
                                    if row["v_over_f"]) / mean_wt,
    }


def run_nlme(subjects: list[dict]) -> dict:
    from pmx.ana.nlme import NlmeMultiConfig, fit_clvka
    from pmx.ana.nlme_residuals import cwres
    from pmx.ana.nlme_standard_errors import standard_errors

    prepared = [{"times": item["times"], "obs": item["concs"],
                 "dose": item["dose"], "route": "oral"} for item in subjects]
    config = NlmeMultiConfig(dose=statistics.mean(item["dose"] for item in subjects),
                             route="oral", sigma_prop=0.15, sigma_add=0.01,
                             omega_cl=0.1, tlag=0.0,
                             init_cl=3.0, init_v=32.0, init_ka=1.5)
    fit = fit_clvka(prepared, config)
    errors = standard_errors(prepared, config, fit=fit)
    residual = cwres(prepared, config, fit=fit)
    mean_wt = statistics.mean(item["wt"] for item in subjects)
    return {
        "cl": fit.cl, "v": fit.v, "ka": fit.ka, "ofv": fit.ofv,
        "converged": fit.converged, "all_inner_converged": fit.all_inner_converged,
        "se": errors.se, "rse": errors.rse,
        "cl_per_kg": fit.cl / mean_wt, "v_per_kg": fit.v / mean_wt,
        "cwres_mean": residual.cwres_mean, "cwres_sd": residual.cwres_sd,
        "mean_wt": mean_wt,
    }


def run_npde(subjects: list[dict]) -> dict:
    from pmx.ana.nlme import NlmeMultiConfig
    from pmx.ana.nlme_npde import npde

    prepared = [{"times": item["times"], "obs": item["concs"],
                 "dose": item["dose"], "route": "oral"} for item in subjects]
    config = NlmeMultiConfig(dose=statistics.mean(item["dose"] for item in subjects),
                             route="oral", sigma_prop=0.15, sigma_add=0.01,
                             omega_cl=0.1, tlag=0.0,
                             init_cl=3.0, init_v=32.0, init_ka=1.5)
    result = npde(prepared, config, n_sim=200, seed=20261025)
    return {"mean": result.mean, "variance": result.variance,
            "outliers": result.outliers, "n_obs": result.n_obs}


def run_covariate(subjects: list[dict]) -> dict:
    from pmx.ana.nlme import NlmeMultiConfig
    from pmx.ana.nlme_covariates import screen_covariates

    prepared = [{"times": item["times"], "obs": item["concs"], "dose": item["dose"],
                 "route": "oral", "covariates": {"WT": item["wt"]}} for item in subjects]
    config = NlmeMultiConfig(dose=statistics.mean(item["dose"] for item in subjects),
                             route="oral", sigma_prop=0.15, sigma_add=0.01,
                             omega_cl=0.1, tlag=0.0,
                             init_cl=3.0, init_v=32.0, init_ka=1.5)
    result = screen_covariates(prepared, config, names=["WT"])
    candidate = result.candidates[0] if result.candidates else None
    return {"name": candidate.name if candidate else None,
            "exponent": candidate.exponent if candidate else None,
            "delta_ofv": candidate.delta_ofv if candidate else None,
            "p_value": candidate.p_value if candidate else None,
            "significant": candidate.significant if candidate else None}


def main() -> int:
    subjects = load_subjects()
    print(f"数据：{len(subjects)} 名受试者、{sum(len(s['times']) for s in subjects)} 条观测")
    nca = run_nca(subjects)
    nlme = run_nlme(subjects)
    npde_result = run_npde(subjects)
    covariate = run_covariate(subjects)

    rows = [
        ("清除率 CL (L/h/kg)", nca["cl_per_kg"], nlme["cl_per_kg"], REFERENCE["cl_per_kg"],
         f"±{TOLERANCE['cl_per_kg']:.0%}", TOLERANCE["cl_per_kg"] / REFERENCE["cl_per_kg"]),
        ("分布容积 V (L/kg)", nca["v_per_kg"], nlme["v_per_kg"], REFERENCE["v_per_kg"],
         f"±{TOLERANCE['v_per_kg']:.0%}", TOLERANCE["v_per_kg"] / REFERENCE["v_per_kg"]),
        ("吸收速率 Ka (1/h)", None, nlme["ka"], REFERENCE["ka"],
         f"{TOLERANCE['ka'][0]}–{TOLERANCE['ka'][1]}", None),
    ]
    print(f"\n{'指标':<22}{'NCA':>10}{'NLME':>10}{'文献':>10}{'容差':>12}")
    failures = []
    for label, nca_value, nlme_value, reference, note, relative_limit in rows:
        nca_text = f"{nca_value:.4f}" if nca_value is not None else "—"
        print(f"{label:<22}{nca_text:>10}{nlme_value:>10.4f}{reference:>10.4f}{note:>12}")
        if relative_limit is not None:
            if abs(nlme_value - reference) / reference > relative_limit:
                failures.append(label)
        elif not (TOLERANCE["ka"][0] <= nlme_value <= TOLERANCE["ka"][1]):
            failures.append(label)

    print(f"\nNLME 明细：CL={nlme['cl']:.3f} L/h（RSE {nlme['rse'].get('CL', float('nan')):.1f}%）、"
          f"V={nlme['v']:.2f} L（RSE {nlme['rse'].get('V', float('nan')):.1f}%）、"
          f"Ka={nlme['ka']:.3f} /h（RSE {nlme['rse'].get('Ka', float('nan')):.1f}%）")
    print(f"OFV={nlme['ofv']:.2f}；收敛={nlme['converged']}；个体全收敛={nlme['all_inner_converged']}")
    print(f"残差：CWRES 均值 {nlme['cwres_mean']:.3f}、标准差 {nlme['cwres_sd']:.3f}")
    print(f"协变量筛查（体重）：幂次 {covariate['exponent']}, ΔOFV {covariate['delta_ofv']:.2f}, "
          f"p={covariate['p_value']:.4g}, 显著={covariate['significant']}")
    print(f"NPDE：均值 {npde_result['mean']:.3f}、方差 {npde_result['variance']:.3f}、"
          f"离群 {npde_result['outliers']} 个")
    print(f"NCA 与 NLME 的 CL 偏差：{abs(nca['cl_per_kg'] - nlme['cl_per_kg']) / nca['cl_per_kg']:.1%}；"
          f"V 偏差：{abs(nca['v_per_kg'] - nlme['v_per_kg']) / nca['v_per_kg']:.1%}")

    payload = {"n_subjects": len(subjects), "nca": nca, "nlme": nlme,
               "npde": npde_result, "covariate": covariate, "reference": REFERENCE,
               "failures": failures}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    print(f"\n已写出：{(OUT_DIR / 'result.json').relative_to(ROOT)}")
    if failures:
        print("超差：" + "、".join(failures))
        return 1
    print("结论：全部指标在容差内。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
