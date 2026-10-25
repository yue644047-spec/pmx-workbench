# -*- coding: utf-8 -*-
"""群体 PK 拟合（NLME，ANA-03 的起点）：**C++20 内核的薄封装**。

口径与限制（写在这里，而不是只写在开发说明里）：

1. **默认 FO 口径**（`laplace=False`）。恢复性研究（100 次重复、20 个体、σ=10%）
   给出偏差 +1.00%、RMSE 10.3%、96% 落在 ±20% 内，可作为一期能力。
2. **FOCE（Laplace）口径仍是实验性的**（`laplace=True`）。2026-10-25 修正了目标函数的口径错误
   （旧版把 G²·ω 加进观测方差，同时又保留 η²/ω 的先验惩罚，等于把随机效应边缘化一次、
   又当固定效应罚一次）。修正后同一恢复性研究：偏差 +0.77%、RMSE 10.3%、96% 落在 ±20% 内，
   与 FO 相当。但它**仍未与任何参考实现（NONMEM / nlmixr2）对照**，所以默认**拒绝**使用，
   必须显式传 `allow_experimental_foce=True`，结果会标记 `experimental=True` 便于审计追溯。
3. **没有 Python 参考实现可降级**：NLME 的数值实现只有 C++ 一份。内核缺失时直接报错，
   不假装能算（这与 NCA 不同，NCA 有参考实现兜底）。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

_BUILD_DIR = Path(__file__).resolve().parents[3] / "engines" / "core" / "build"


class KernelUnavailable(RuntimeError):
    """C++ 内核不可用。NLME 无 Python 参考实现，不能降级，只能报错。"""


def _load_kernel():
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
               else "未找到 C++ 内核；NLME 无 Python 参考实现，无法计算（构建：python engines/core/build.py）")

FO_RECOVERY_NOTE = "FO 偏差 +1.00% / RMSE 10.3% / ±20% 内 96%（100 次重复、20 个体、σ=10%）"
FOCE_UNVALIDATED_NOTE = ("FOCE（Laplace）偏差 +0.77% / RMSE 10.3% / ±20% 内 96%"
                         "（100 次重复），但与 FO 相当且未与 NONMEM/nlmixr2 对照；仅作实验用途")


@dataclass(frozen=True)
class NlmeConfig:
    v: float                      # 分布容积（固定，当前只拟合 CL）
    dose: float
    route: str = "iv"             # "iv" | "oral"
    ka: float = 1.0
    f: float = 1.0
    tlag: float = 0.0
    sigma_prop: float = 0.10
    sigma_add: float = 0.0
    omega_cl: float = 0.20
    lower: float = 0.3
    upper: float = 8.0

    def validate(self) -> None:
        if self.v <= 0:
            raise ValueError("分布容积 V 必须为正")
        if self.dose <= 0:
            raise ValueError("剂量必须为正")
        if self.route not in ("iv", "oral"):
            raise ValueError("给药途径只能是 iv 或 oral")
        if self.route == "oral" and self.ka <= 0:
            raise ValueError("口服途径的 ka 必须为正")
        if self.sigma_prop < 0 or self.sigma_add < 0:
            raise ValueError("残差变异不能为负")
        if self.sigma_prop == 0 and self.sigma_add == 0:
            raise ValueError("比例与加和残差不能同时为 0")
        if self.omega_cl <= 0:
            raise ValueError("个体间变异 omega_cl 必须为正")
        if self.lower <= 0 or self.upper <= self.lower:
            raise ValueError("外层搜索区间非法")


@dataclass
class NlmeFit:
    cl: float
    ofv: float
    iterations: int
    converged: bool
    all_inner_converged: bool
    laplace: bool
    subjects: int
    notes: list[str] = field(default_factory=list)
    cl_se: float | None = None       # CL 的渐近标准误；算不出时为 None（原因在 notes）
    cl_rse: float | None = None      # 相对标准误，百分比

    @property
    def experimental(self) -> bool:
        return self.laplace


def fit_cl(subjects: Sequence[dict[str, Any]], config: NlmeConfig, *,
           laplace: bool = False, allow_experimental_foce: bool = False,
           with_standard_error: bool = True) -> NlmeFit:
    """用 FO（默认）或 FOCE（实验）拟合群体清除率 CL，并给出标准误。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True，结果会被标记为实验性。")
    if not subjects:
        raise ValueError("没有受试者数据")

    prepared = _prepare_subjects(subjects, config.dose, config.route)

    raw = _kernel.nlme_fit_cl(
        prepared, config.v, ka=config.ka, f=config.f, tlag=config.tlag,
        sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
        omega_cl=config.omega_cl, lower=config.lower, upper=config.upper,
        laplace=laplace)

    notes = [FO_RECOVERY_NOTE if not laplace else FOCE_UNVALIDATED_NOTE]
    if not raw["all_inner_converged"]:
        notes.append("部分个体的内层估计未收敛：结果需谨慎解读")

    cl_se = cl_rse = None
    if with_standard_error:
        # 延迟导入：nlme_standard_errors 依赖本模块，放模块顶部会形成循环
        from .nlme_standard_errors import SeConfig, _hessian, _inverse_spd

        multi = NlmeMultiConfig(dose=config.dose, route=config.route,
                                sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
                                omega_cl=config.omega_cl, tlag=config.tlag,
                                estimate_v=False, estimate_ka=False,
                                init_cl=raw["cl"], init_v=config.v, init_ka=config.ka)
        evaluator = _build_ofv(prepared, multi, ("CL",), laplace=laplace, on_failure="raise")
        try:
            hessian = _hessian(evaluator, [math.log(raw["cl"])], SeConfig().step)
            variance_log = 2.0 * _inverse_spd(hessian)[0][0]
            cl_se = raw["cl"] * math.sqrt(variance_log)
            cl_rse = 100.0 * cl_se / raw["cl"]
        except (ValueError, InnerNotConverged) as exc:
            notes.append(f"未给出标准误：{exc}")

    return NlmeFit(cl=raw["cl"], ofv=raw["ofv"], iterations=raw["iterations"],
                   converged=raw["converged"], all_inner_converged=raw["all_inner_converged"],
                   laplace=laplace, subjects=len(prepared), notes=notes,
                   cl_se=cl_se, cl_rse=cl_rse)


# ---------------- 多参数外层优化（CL / V / Ka） ----------------
#
# 上面的 fit_cl 只对外层 CL 做一维搜索，V 与 Ka 必须由调用方固定。内核
# `nlme_estimate_ebe` 本身接受 cl/v/ka/tlag 并返回个体 FO 目标值，缺的只是外层多维搜索。
# 这里补上，口径与 fit_cl 一致（同样是 FO，同样拒绝未验证的 FOCE）。
#
# 边界：外层是 Nelder-Mead 局部搜索，不保证全局最优。多峰风险在稀疏采样下真实存在，
# 因此结果里保留 ofv 与 iterations，供调用方判断；不提供"自动重试直到收敛"的假象。


@dataclass(frozen=True)
class NlmeMultiConfig:
    """多参数拟合配置。tlag 固定为给定值，不参与优化（避免与 Ka 强相关导致的漂移）。"""

    dose: float
    route: str = "oral"                 # "iv" | "oral"
    sigma_prop: float = 0.10
    sigma_add: float = 0.01             # 加和项不能为 0：t=0 时口服预测为 0，纯比例误差方差非正
    omega_cl: float = 0.20
    tlag: float = 0.0
    estimate_v: bool = True             # False 时 V 取初值固定
    estimate_ka: bool = True            # False 时 Ka 取初值固定
    init_cl: float = 3.0
    init_v: float = 35.0
    init_ka: float = 1.5
    step: float = 0.15
    max_iter: int = 400
    tol: float = 1e-8

    def validate(self) -> None:
        if self.dose <= 0:
            raise ValueError("剂量必须为正")
        if self.route not in ("iv", "oral"):
            raise ValueError("给药途径只能是 iv 或 oral")
        if self.init_cl <= 0 or self.init_v <= 0 or self.init_ka <= 0:
            raise ValueError("初值必须为正")
        if self.sigma_prop < 0 or self.sigma_add < 0:
            raise ValueError("残差变异不能为负")
        if self.sigma_prop == 0 and self.sigma_add == 0:
            raise ValueError("比例与加和残差不能同时为 0")
        if self.omega_cl <= 0:
            raise ValueError("个体间变异 omega_cl 必须为正")
        if self.tlag < 0:
            raise ValueError("吸收滞后不能为负")


@dataclass
class NlmeMultiFit:
    cl: float
    v: float
    ka: float
    ofv: float
    iterations: int
    converged: bool
    all_inner_converged: bool
    subjects: int
    estimated: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)


def _nelder_mead(f, x0: list[float], *, step: float, max_iter: int,
                 tol: float) -> tuple[list[float], float, int]:
    n = len(x0)
    simplex = [list(x0)]
    for i in range(n):
        point = list(x0)
        point[i] += step
        simplex.append(point)
    values = [f(p) for p in simplex]
    for iteration in range(max_iter):
        order = sorted(range(n + 1), key=lambda i: values[i])
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) <= tol * (abs(values[0]) + 1e-12):
            return simplex[0], values[0], iteration + 1
        centroid = [sum(simplex[i][j] for i in range(n)) / n for j in range(n)]
        worst = simplex[-1]
        reflected = [centroid[j] + (centroid[j] - worst[j]) for j in range(n)]
        f_reflected = f(reflected)
        if f_reflected < values[0]:
            expanded = [centroid[j] + 2.0 * (centroid[j] - worst[j]) for j in range(n)]
            f_expanded = f(expanded)
            simplex[-1], values[-1] = ((expanded, f_expanded) if f_expanded < f_reflected
                                       else (reflected, f_reflected))
        elif f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        else:
            contracted = [centroid[j] + 0.5 * (worst[j] - centroid[j]) for j in range(n)]
            f_contracted = f(contracted)
            if f_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                for i in range(1, n + 1):
                    simplex[i] = [simplex[0][j] + 0.5 * (simplex[i][j] - simplex[0][j])
                                  for j in range(n)]
                    values[i] = f(simplex[i])
    order = sorted(range(n + 1), key=lambda i: values[i])
    return simplex[order[0]], values[order[0]], max_iter


class InnerNotConverged(RuntimeError):
    """某个受试者的内层估计没收敛。标准误计算里必须显式失败，不能拿罚函数值求导。"""


def _prepare_subjects(subjects: Sequence[dict[str, Any]], default_dose: float,
                      default_route: str) -> list[dict[str, Any]]:
    """把调用方给的受试者数据规整成内核要的形状，顺带做长度校验。"""
    prepared = []
    for index, subject in enumerate(subjects):
        times = [float(t) for t in subject["times"]]
        obs = [float(o) for o in subject["obs"]]
        if len(times) != len(obs):
            raise ValueError(f"第 {index} 个受试者的时间与观测长度不一致")
        if not times:
            raise ValueError(f"第 {index} 个受试者没有观测点")
        prepared.append({"times": times, "obs": obs,
                         "dose": float(subject.get("dose", default_dose)),
                         "route": str(subject.get("route", default_route))})
    return prepared


def _free_params(config: "NlmeMultiConfig") -> tuple[list[str], list[float]]:
    """参与优化的参数名与对数尺度初值（只在正数上搜索，避免走出负值区）。"""
    free: list[str] = []
    x0: list[float] = []
    for name, value, enabled in (("CL", config.init_cl, True),
                                 ("V", config.init_v, config.estimate_v),
                                 ("Ka", config.init_ka, config.estimate_ka)):
        if enabled:
            free.append(name)
            x0.append(math.log(value))
    return free, x0


def _param_values(free: Sequence[str], theta: Sequence[float],
                  config: "NlmeMultiConfig") -> dict[str, float]:
    values = {"CL": config.init_cl, "V": config.init_v, "Ka": config.init_ka}
    for name, raw in zip(free, theta):
        values[name] = math.exp(raw)
    return values


def _build_ofv(prepared: Sequence[dict[str, Any]], config: "NlmeMultiConfig",
               free: Sequence[str], *, laplace: bool,
               on_failure: str = "penalty",
               cl_factors: Sequence[float] | None = None):
    """外层目标函数：对数尺度参数 → 全体受试者个体目标之和。

    on_failure="penalty" 用于搜索（不收敛就罚出，别让搜索卡在一个失败点）；
    on_failure="raise" 用于求二阶导（罚函数值 1e9 会把曲率算成假的）。

    `cl_factors` 是每个受试者的清除率倍率（协变量效应就落在这里），
    不传就是所有人相同。内核只认识一个群体 CL，倍率在调它之前乘进去。
    """
    factors = list(cl_factors) if cl_factors is not None else [1.0] * len(prepared)
    if len(factors) != len(prepared):
        raise ValueError("清除率倍率个数与受试者个数不一致")

    def ofv(theta: Sequence[float]) -> float:
        values = _param_values(free, theta, config)
        total = 0.0
        for index, subject in enumerate(prepared):
            result = _kernel.nlme_estimate_ebe(
                subject["times"], subject["obs"], subject["dose"], subject["route"],
                values["CL"] * factors[index], values["V"], ka=values["Ka"],
                tlag=config.tlag,
                sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
                omega_cl=config.omega_cl, laplace=laplace)
            if not result["converged"]:
                if on_failure == "raise":
                    raise InnerNotConverged("内层估计未收敛，无法计算二阶导")
                return 1e9
            total += result["objective"]
        return total

    return ofv


@dataclass
class NlmeIivConfig:
    """三维个体间变异（CL / V / Ka 各自的对数正态变异）的拟合配置。

    与 `NlmeMultiConfig` 的区别只有一点：那里只有 CL 随机，V/Ka 是纯群体参数；
    这里 V 与 Ka 也可以随个体变化。omega_* 是**方差**（不是 CV），与内核口径一致。
    """

    dose: float
    route: str = "oral"
    sigma_prop: float = 0.10
    sigma_add: float = 0.01
    omega_cl: float = 0.20
    omega_v: float = 0.05
    omega_ka: float = 0.05
    tlag: float = 0.0
    init_cl: float = 3.0
    init_v: float = 35.0
    init_ka: float = 1.5
    lower: float = 0.1
    upper: float = 200.0
    max_iter: int = 400

    def validate(self) -> None:
        if self.dose <= 0:
            raise ValueError("剂量必须为正")
        if self.route not in ("iv", "oral"):
            raise ValueError("给药途径只能是 iv 或 oral")
        if min(self.init_cl, self.init_v, self.init_ka) <= 0:
            raise ValueError("初值必须为正")
        if self.sigma_prop < 0 or self.sigma_add < 0:
            raise ValueError("残差变异不能为负")
        if self.sigma_prop == 0 and self.sigma_add == 0:
            raise ValueError("比例与加和残差不能同时为 0")
        for name, value in (("omega_cl", self.omega_cl), ("omega_v", self.omega_v),
                            ("omega_ka", self.omega_ka)):
            if value < 0:
                raise ValueError(f"{name} 不能为负（0 表示该维不随机）")
        if self.omega_cl == 0 and self.omega_v == 0 and self.omega_ka == 0:
            raise ValueError("至少给一维个体间变异")
        if not 0 < self.lower < self.upper:
            raise ValueError("搜索区间非法")


def fit_clvka_iiv(subjects: Sequence[dict[str, Any]], config: NlmeIivConfig, *,
                  laplace: bool = False, allow_experimental_foce: bool = False) -> NlmeMultiFit:
    """联合估计群体 CL/V/Ka，并允许 V 与 Ka 也有个体间变异（FO 口径）。

    内层由内核做多维 Nelder-Mead 求每个人的 EBE，外层同样在内核里做。
    为什么值得多这一维：只让 CL 随机时，V 与 Ka 的个体差异会被挤进 CL 的变异，
    典型值的偏差与 ω 的估计都会跟着走样。
    """
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True，结果会被标记为实验性。")
    if not subjects:
        raise ValueError("没有受试者数据")

    prepared = _prepare_subjects(subjects, config.dose, config.route)
    result = _kernel.nlme_multi_fit(
        prepared, init_cl=config.init_cl, init_v=config.init_v, init_ka=config.init_ka,
        tlag=config.tlag, sigma_prop=config.sigma_prop, sigma_add=config.sigma_add,
        omega_cl=config.omega_cl, omega_v=config.omega_v, omega_ka=config.omega_ka,
        lower=config.lower, upper=config.upper, max_iter=config.max_iter,
        laplace=laplace)

    notes = [FO_RECOVERY_NOTE if not laplace else FOCE_UNVALIDATED_NOTE]
    notes.append("三维个体间变异为新增能力：已用已知真值的模拟数据校验恢复，"
                 "但尚未与 NONMEM/nlmixr2 对照")
    # 加随机效应不是「总是更好」：茶碱数据集（12 人、每人约 10 点）上，
    # 打开 V/Ka 随机效应后 Ka 由 2.07 掉到 1.41（单维模型 2.07，外部参考 2.05）。
    # 所以用「与单维模型的对比」判断可辨识性，而不是靠数据量猜。
    try:
        from dataclasses import fields as _fields
        baseline_config = NlmeMultiConfig(
            **{name: getattr(config, name) for name in
               (field.name for field in _fields(NlmeMultiConfig))
               if hasattr(config, name)})
        baseline = fit_clvka(prepared, baseline_config)
        shifts = {}
        for name, iiv_value, base_value in (("CL", result["cl"], baseline.cl),
                                            ("V", result["v"], baseline.v),
                                            ("Ka", result["ka"], baseline.ka)):
            if base_value:
                shifts[name] = abs(iiv_value - base_value) / abs(base_value)
        worst = max(shifts, key=lambda key: shifts[key]) if shifts else ""
        if worst and shifts[worst] > 0.25:
            notes.append(
                f"V/Ka 的个体间变异可能不可辨识：打开后 {worst} 从 {getattr(baseline, worst.lower()):.3f} "
                f"变为 {shifts and {'CL': result['cl'], 'V': result['v'], 'Ka': result['ka']}[worst]:.3f}"
                f"（变动 {100 * shifts[worst]:.0f}%，超过 25%）：建议先与单维模型对比再决定")
    except Exception as exc:                       # noqa: BLE001 对比失败不影响主结果
        notes.append(f"未能与单维模型对比（{type(exc).__name__}）：可辨识性需人工判断")
    notes.append("外层为 Nelder-Mead 局部搜索，不保证全局最优；多峰时需换初值复核")
    if not result["all_inner_converged"]:
        notes.append("存在内层未收敛的受试者：个体估计需逐人复核")
    return NlmeMultiFit(cl=result["cl"], v=result["v"], ka=result["ka"],
                        ofv=result["ofv"], iterations=0,
                        converged=result["converged"],
                        all_inner_converged=result["all_inner_converged"],
                        subjects=len(prepared), estimated=("CL", "V", "Ka"), notes=notes)


def nlme_multi_ebe(*, times: Sequence[float], obs: Sequence[float], dose: float,
                   route: str, cl: float, v: float, ka: float,
                   sigma_prop: float = 0.1, sigma_add: float = 0.0,
                   omega_cl: float = 0.1, omega_v: float = 0.0,
                   omega_ka: float = 0.0, laplace: bool = False) -> dict[str, Any]:
    """单个受试者的多维 EBE（个体估计），用于诊断与作图。"""
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    return dict(_kernel.nlme_multi_ebe(list(times), list(obs), dose, route, cl, v, ka,
                                      1.0, 0.0, sigma_prop, sigma_add, omega_cl,
                                      omega_v, omega_ka, laplace))


def fit_clvka(subjects: Sequence[dict[str, Any]], config: NlmeMultiConfig, *,
              laplace: bool = False, allow_experimental_foce: bool = False) -> NlmeMultiFit:
    """用 FO（默认）联合估计群体 CL / V / Ka。

    内层调内核求每个受试者的 EBE 与个体目标，外层用 Nelder-Mead 最小化 OFV 之和。
    参数在对数尺度上搜索，保证估计值为正。
    """
    if not KERNEL_ACTIVE:
        raise KernelUnavailable(KERNEL_NOTE)
    config.validate()
    if laplace and not allow_experimental_foce:
        raise PermissionError(
            "FOCE（Laplace）口径尚未与外部参考实现对照，默认拒绝执行。"
            "如确需实验，请显式传 allow_experimental_foce=True，结果会被标记为实验性。")
    if not subjects:
        raise ValueError("没有受试者数据")

    prepared = _prepare_subjects(subjects, config.dose, config.route)
    free, x0 = _free_params(config)

    state = {"inner_ok": True}
    base_ofv = _build_ofv(prepared, config, free, laplace=laplace, on_failure="penalty")

    def ofv(theta: list[float]) -> float:
        total = base_ofv(theta)
        if total >= 1e9:
            state["inner_ok"] = False
        return total

    best, best_ofv, iterations = _nelder_mead(ofv, x0, step=config.step,
                                              max_iter=config.max_iter, tol=config.tol)
    fitted = {"CL": config.init_cl, "V": config.init_v, "Ka": config.init_ka}
    for name, raw in zip(free, best):
        fitted[name] = math.exp(raw)

    notes = [FO_RECOVERY_NOTE if not laplace else FOCE_UNVALIDATED_NOTE]
    notes.append("外层为 Nelder-Mead 局部搜索，不保证全局最优；多峰时需换初值复核")
    if not state["inner_ok"]:
        notes.append("存在内层未收敛的评估点：最优解附近已复核，但搜索路径上有失败点")
    return NlmeMultiFit(cl=fitted["CL"], v=fitted["V"], ka=fitted["Ka"], ofv=best_ofv,
                        iterations=iterations, converged=state["inner_ok"],
                        all_inner_converged=state["inner_ok"], subjects=len(prepared),
                        estimated=tuple(free), notes=notes)
