# -*- coding: utf-8 -*-
"""对 C++ 内核做更硬的实验（不是跑一遍测试就算完）。

四条实验，每条都给出可核对的数字：
  A. 收敛阶：RK4 在步长减半下误差应约 /16（四阶）；
  B. 长轨迹逐步对比：不只比末值，比整条轨迹（最大相对误差）；
  C. 刚性系统：隐式梯形法能不能算（mild / stiff 两档）；
  D. 性能：C++ 与 Python 在同一问题、同一精度下的耗时对比。

结论如实打印：哪条通过、哪条不通过、哪条"能算但不够好"。
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "engines" / "core" / "build"))

import pmx_core  # noqa: E402
from pmx.engine.solver import rk4 as py_rk4, rk45 as py_rk45  # noqa: E402

DECAY = lambda t, y: [-2.0 * y[0]]                # noqa: E731
EXACT = lambda t: math.exp(-2.0 * t)              # noqa: E731


def section(title: str) -> None:
    print("\n" + "=" * 62)
    print(title)
    print("=" * 62)


def experiment_a() -> None:
    section("A. 收敛阶（RK4 应为四阶：步长减半，误差约 1/16）")
    steps = [20, 40, 80, 160, 320]
    errors = []
    for n in steps:
        out = pmx_core.rk4(DECAY, [1.0], 0.0, 1.0, 1.0 / n)
        errors.append(abs(out["states"][-1][0] - EXACT(1.0)))
    orders = [math.log2(errors[i - 1] / errors[i]) for i in range(1, len(errors))]
    for n, err, order in zip(steps[1:], errors[1:], orders):
        print(f"  步数 {n:4d}  误差 {err:.3e}  实测阶 {order:.2f}")
    print(f"  → 末端实测阶 {orders[-1]:.2f}（理论 4.00）",
          "通过" if 3.7 <= orders[-1] <= 4.3 else "未通过")


def experiment_b() -> None:
    section("B. 长轨迹逐步对比（不只比末值）")
    cpp = pmx_core.rk4(DECAY, [1.0], 0.0, 5.0, 0.001)
    py = py_rk4(DECAY, [1.0], 0.0, 5.0, 0.001)
    assert len(cpp["states"]) == len(py.states), "轨迹长度不一致"
    worst = 0.0
    worst_at = 0.0
    for t, cs, ps in zip(cpp["times"], cpp["states"], py.states):
        rel = abs(cs[0] - ps[0]) / max(abs(ps[0]), 1e-300)
        if rel > worst:
            worst, worst_at = rel, t
    print(f"  共 {len(cpp['states'])} 个轨迹点，最大相对偏差 {worst:.3e}（出现在 t={worst_at:.3f}）")
    print("  → 整条轨迹一致（验收线 1e-6）", "通过" if worst <= 1e-6 else "未通过")


def experiment_c() -> None:
    section("C. 刚性系统（dy/dt = -1000(y - cos t) - sin t，解析解 y = cos t）")

    def f(t, y):
        return [-1000.0 * (y[0] - math.cos(t)) - math.sin(t)]

    for label, h in (("mild h=0.01", 0.01), ("stiff h=0.001", 0.001), ("stiff h=0.0001", 0.0001)):
        try:
            out = pmx_core.implicit_trapezoid(f, [1.0], 0.0, 0.1, h)
            err = abs(out["states"][-1][0] - math.cos(0.1))
            verdict = "可接受" if err < 1e-2 else "能算但精度差，需改进"
            print(f"  {label:16s} 末值误差 {err:.3e}  → {verdict}")
        except Exception as exc:                       # noqa: BLE001
            print(f"  {label:16s} 抛错：{exc}")

    # 显式法做对照：刚性下应该明显更差或步数爆炸
    try:
        out = pmx_core.rk4(f, [1.0], 0.0, 0.1, 0.001)
        print(f"  RK4 显式 h=0.001   末值误差 {abs(out['states'][-1][0] - math.cos(0.1)):.3e}"
              "  → 显式法在刚性系统上不可靠（预期）")
    except Exception as exc:                           # noqa: BLE001
        print("  RK4 显式抛错：", exc)


def experiment_d() -> None:
    section("D. 性能对比（同一问题、同一精度）")
    big_steps = 20000
    t0 = time.perf_counter()
    pmx_core.rk4(DECAY, [1.0], 0.0, 100.0, 100.0 / big_steps)
    cpp_ms = (time.perf_counter() - t0) * 1000

    t0 = time.perf_counter()
    py_rk4(DECAY, [1.0], 0.0, 100.0, 100.0 / big_steps)
    py_ms = (time.perf_counter() - t0) * 1000

    print(f"  RK4 {big_steps} 步：C++ {cpp_ms:.1f} ms / Python {py_ms:.1f} ms"
          f"  → 快 {py_ms / cpp_ms:.1f}×")

    t0 = time.perf_counter()
    cpp = pmx_core.rk45(DECAY, [1.0], 0.0, 100.0, 1e-10, 1e-12, 0.0, 500000)
    cpp45_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    py = py_rk45(DECAY, [1.0], 0.0, 100.0, rtol=1e-10, atol=1e-12)
    py45_ms = (time.perf_counter() - t0) * 1000
    rel = abs(cpp["states"][-1][0] - py.states[-1][0]) / abs(py.states[-1][0])
    print(f"  RK45 长区间：C++ {cpp45_ms:.1f} ms（{cpp['steps']} 步）/ Python {py45_ms:.1f} ms"
          f"（{py.steps} 步）→ 快 {py45_ms / cpp45_ms:.1f}×，末值相对偏差 {rel:.3e}")


def experiment_e() -> None:
    section("E. 守恒性（简谐振子：能量应基本不漂移）")
    omega = 2.0 * math.pi

    def osc(t, y):        # y = [x, v]；dx/dt = v，dv/dt = -ω²x
        return [y[1], -(omega ** 2) * y[0]]

    energy = lambda y: 0.5 * y[1] ** 2 + 0.5 * (omega ** 2) * y[0] ** 2  # noqa: E731
    for label, method in (("RK4", pmx_core.rk4), ("RK45", None)):
        if method is pmx_core.rk4:
            out = method(osc, [1.0, 0.0], 0.0, 10.0, 0.001)
        else:
            out = pmx_core.rk45(osc, [1.0, 0.0], 0.0, 10.0, 1e-10, 1e-12, 0.0, 500000)
        e0, e1 = energy([1.0, 0.0]), energy(out["states"][-1])
        drift = abs(e1 - e0) / e0
        print(f"  {label:5s} 10 秒后能量漂移 {drift:.3e}",
              "→ 有界" if drift < 1e-6 else "→ 漂移明显（步长或方法需调整）")


def main() -> None:
    print(f"pmx_core 版本 {pmx_core.__version__}")
    experiment_a()
    experiment_b()
    experiment_c()
    experiment_d()
    experiment_e()
    print("\n实验结束。以上数字即结论：通过的就是通过，没通过的我不会写成通过。")


if __name__ == "__main__":
    main()
