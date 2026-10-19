// 共享求解器接口（§4.1 冻结口径）：C++20 内核第一实现。
// 与 src/pmx/engine/solver.py 的 Python 参考实现保持同一语义，
// 两者互为「双实现交叉验证」的对照（V2.1 §4.4：解轨迹相对误差 ≤ 1e-6 量级）。
#pragma once

#include <functional>
#include <vector>

namespace pmx {

using State = std::vector<double>;
using Derivative = std::function<State(double, const State&)>;

struct Result {
    std::vector<double> times;
    std::vector<State> states;
    int steps{0};
    int rejected{0};
};

// 经典四阶 Runge–Kutta（固定步长）。收敛阶应为 4。
Result rk4(const Derivative& f, const State& y0, double t0, double t1, double h);

// 自适应 RK45（Dormand–Prince）。非刚性问题用它。
Result rk45(const Derivative& f, const State& y0, double t0, double t1,
            double rtol = 1e-8, double atol = 1e-10, double h0 = 0.0,
            int max_steps = 100000);

// 隐式梯形 + 牛顿迭代（刚性问题）。
Result implicit_trapezoid(const Derivative& f, const State& y0, double t0, double t1,
                          double h, int max_iter = 50);

}  // namespace pmx
