# -*- coding: utf-8 -*-
"""NCA 分析（ANA-02）：**C++20 内核的薄封装**。

数值计算已下沉到 `engines/core`（`pmx_core` 扩展）；本模块只负责：
  1. 数据形状转换（时间/浓度序列 → `SubjectNca`）；
  2. 剂量信息校验、不可报判定与外推告警的**口径统一**；
  3. 内核不可用时的**显式降级**（回退到 Python 参考实现，数值一致、性能较低）。

降级绝不静默：`KERNEL_ACTIVE` / `KERNEL_NOTE` 可查询；测试会断言内核在场时确实走了 C++ 路径。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import nca_reference as _ref
from .nca_reference import (MIN_LAMBDA_POINTS, MIN_LAMBDA_R2, MissingDosingInfo, NcaConfig,
                            SubjectNca, check_dosing, relative_deviation)

__all__ = [
    "NcaConfig", "SubjectNca", "MissingDosingInfo", "check_dosing", "relative_deviation",
    "trapezoid", "auc_linear_up_log_down", "aumc", "fit_lambda_z", "nca_subject",
    "nca_batch", "KERNEL_ACTIVE", "KERNEL_NOTE",
]

_BUILD_DIR = Path(__file__).resolve().parents[3] / "engines" / "core" / "build"


def _load_kernel():
    """加载 C++ 内核扩展；没构建就返回 None（由调用方决定降级）。"""
    try:
        import pmx_core  # type: ignore

        return pmx_core
    except ImportError:
        pass
    if _BUILD_DIR.exists() and str(_BUILD_DIR) not in sys.path:
        sys.path.insert(0, str(_BUILD_DIR))
        try:
            import pmx_core  # type: ignore

            return pmx_core
        except ImportError:
            return None
    return None


_kernel = _load_kernel()
KERNEL_ACTIVE = _kernel is not None
KERNEL_NOTE = ("数值计算走 C++20 内核（engines/core/build/pmx_core）" if KERNEL_ACTIVE
               else "未找到 C++ 内核，已回退到 Python 参考实现（数值一致、性能较低）；"
                    "构建：python engines/core/build.py")


def trapezoid(times: Sequence[float], concs: Sequence[float]) -> float:
    if KERNEL_ACTIVE:
        return _kernel.nca_trapezoid(list(times), list(concs))
    return _ref.trapezoid(times, concs)


def auc_linear_up_log_down(times: Sequence[float], concs: Sequence[float]) -> float:
    if KERNEL_ACTIVE:
        return _kernel.nca_auc_log(list(times), list(concs))
    return _ref.auc_linear_up_log_down(times, concs)


def aumc(times: Sequence[float], concs: Sequence[float]) -> float:
    if KERNEL_ACTIVE:
        return _kernel.nca_aumc(list(times), list(concs))
    return _ref.aumc(times, concs)


def fit_lambda_z(times: Sequence[float], concs: Sequence[float], *,
                 min_points: int = MIN_LAMBDA_POINTS) -> dict[str, Any]:
    if KERNEL_ACTIVE:
        return dict(_kernel.nca_lambda_z(list(times), list(concs), int(min_points)))
    return _ref.fit_lambda_z(times, concs, min_points=min_points)


def nca_subject(subject_id: str, times: Sequence[float], concs: Sequence[float],
                config: NcaConfig) -> SubjectNca:
    """单个受试者的 NCA。不可报的个体照样返回，但 reportable=False 且不进可报结果。"""
    if not KERNEL_ACTIVE:
        return _ref.nca_subject(subject_id, times, concs, config)

    raw = _kernel.nca_subject(
        [float(t) for t in times], [float(c) for c in concs],
        float(config.dose or 0.0), int(config.min_lambda_points),
        float(config.min_lambda_r2), float(config.max_auc_extrap_ratio),
        config.auc_method == "lin_up_log_down")
    params: dict[str, float] = {"Cmax": raw["cmax"], "Tmax": raw["tmax"],
                                "AUC_last": raw["auc_last"]}
    if raw["reportable"]:
        params.update({"lambda_z": raw["lambda_z"], "half_life": raw["half_life"],
                       "AUC_inf": raw["auc_inf"],
                       "AUC_extrap_ratio": raw["auc_extrap_ratio"]})
        if config.dose:
            params["CL"] = raw["cl"]
            params["Vss"] = raw["vss"]
    warnings: list[str] = []
    for text in raw["warnings"]:
        if "外推占比" in text:
            warnings.append(f"AUC 外推占比 {raw['auc_extrap_ratio']:.1%} "
                            f"超阈值 {config.max_auc_extrap_ratio:.0%}")
        else:
            warnings.append(text)
    reason = raw["reason"]
    if not raw["reportable"] and "R²" in reason:
        reason = f"λz 回归 R² 低于阈值 {config.min_lambda_r2}"
    return SubjectNca(subject_id=subject_id, reportable=bool(raw["reportable"]),
                      reason=reason, params=params, warnings=warnings,
                      points_used=int(raw["points_used"]))


def nca_batch(rows: Iterable[dict[str, Any]], config: NcaConfig, *,
              subject_col: str = "USUBJID", time_col: str = "TIME",
              conc_col: str = "CONC") -> list[SubjectNca]:
    grouped: dict[str, list[tuple[float, float]]] = {}
    for row in rows:
        sid = str(row.get(subject_col, ""))
        if not sid or row.get(time_col) in (None, "") or row.get(conc_col) in (None, ""):
            continue
        grouped.setdefault(sid, []).append((float(row[time_col]), float(row[conc_col])))
    return [nca_subject(sid, [t for t, _ in pts], [c for _, c in pts], config)
            for sid, pts in grouped.items()]
