#include "pmx/solver.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace pmx {
namespace {

constexpr int kMaxDims = 64;   // 共享内核只处理小系统；大系统走 BLAS/LAPACK（见 §4.1）

State combine(const State& y, const State& k, double scale) {
    State out(y.size());
    for (std::size_t i = 0; i < y.size(); ++i) out[i] = y[i] + scale * k[i];
    return out;
}

// Dormand–Prince 系数（与 Python 参考实现完全一致，避免"两边各写一套"）
constexpr double C[7] = {0, 1.0 / 5, 3.0 / 10, 4.0 / 5, 8.0 / 9, 1.0, 1.0};
constexpr double A[7][6] = {
    {},
    {1.0 / 5},
    {3.0 / 40, 9.0 / 40},
    {44.0 / 45, -56.0 / 15, 32.0 / 9},
    {19372.0 / 6561, -25360.0 / 2187, 64448.0 / 6561, -212.0 / 729},
    {9017.0 / 3168, -355.0 / 33, 46732.0 / 5247, 49.0 / 176, -5103.0 / 18656},
    {35.0 / 384, 0, 500.0 / 1113, 125.0 / 192, -2187.0 / 6784, 11.0 / 84},
};
constexpr double B5[7] = {35.0 / 384, 0, 500.0 / 1113, 125.0 / 192, -2187.0 / 6784,
                          11.0 / 84, 0};
constexpr double B4[7] = {5179.0 / 57600, 0, 7571.0 / 16695, 393.0 / 640,
                          -92097.0 / 339200, 187.0 / 2100, 1.0 / 40};

void check(const State& y) {
    if (y.size() > kMaxDims) throw std::invalid_argument("状态维度过大，共享内核仅支持小系统");
}

// 高斯消元（部分主元）：隐式法的小系统求解，避免为此引入 LAPACK 依赖
State solve_linear(State matrix, State rhs) {
    const int n = static_cast<int>(rhs.size());
    for (int col = 0; col < n; ++col) {
        int pivot = col;
        for (int row = col + 1; row < n; ++row)
            if (std::abs(matrix[row * n + col]) > std::abs(matrix[pivot * n + col])) pivot = row;
        if (std::abs(matrix[pivot * n + col]) < 1e-300)
            throw std::runtime_error("矩阵奇异：牛顿迭代无法继续");
        if (pivot != col) {
            for (int k = 0; k < n; ++k) std::swap(matrix[col * n + k], matrix[pivot * n + k]);
            std::swap(rhs[col], rhs[pivot]);
        }
        for (int row = col + 1; row < n; ++row) {
            const double factor = matrix[row * n + col] / matrix[col * n + col];
            for (int k = col; k < n; ++k) matrix[row * n + k] -= factor * matrix[col * n + k];
            rhs[row] -= factor * rhs[col];
        }
    }
    State x(n, 0.0);
    for (int row = n - 1; row >= 0; --row) {
        double total = rhs[row];
        for (int k = row + 1; k < n; ++k) total -= matrix[row * n + k] * x[k];
        x[row] = total / matrix[row * n + row];
    }
    return x;
}


}  // namespace

Result rk4(const Derivative& f, const State& y0, double t0, double t1, double h) {
    check(y0);
    if (h <= 0) throw std::invalid_argument("步长必须为正");
    const int n = std::max(1, static_cast<int>(std::llround((t1 - t0) / h)));
    const double step = (t1 - t0) / n;
    Result out;
    out.times.push_back(t0);
    out.states.push_back(y0);
    State y = y0;
    double t = t0;
    for (int i = 0; i < n; ++i) {
        const State k1 = f(t, y);
        const State k2 = f(t + step / 2, combine(y, k1, step / 2));
        const State k3 = f(t + step / 2, combine(y, k2, step / 2));
        const State k4 = f(t + step, combine(y, k3, step));
        for (std::size_t j = 0; j < y.size(); ++j)
            y[j] += step / 6.0 * (k1[j] + 2 * k2[j] + 2 * k3[j] + k4[j]);
        t += step;
        out.times.push_back(t);
        out.states.push_back(y);
    }
    out.steps = n;
    return out;
}

Result rk45(const Derivative& f, const State& y0, double t0, double t1, double rtol,
            double atol, double h0, int max_steps) {
    check(y0);
    double h = h0 > 0 ? h0 : (t1 - t0) / 100.0;
    Result out;
    State y = y0;
    double t = t0;
    out.times.push_back(t);
    out.states.push_back(y);
    while (t < t1 - 1e-15) {
        if (out.steps > max_steps)
            throw std::runtime_error("步数超过上限，疑似刚性问题或不收敛");
        h = std::min({h, std::abs(t1 - t0), t1 - t});
        State k[7];
        for (int stage = 0; stage < 7; ++stage) {
            State yy = y;
            for (int j = 0; j < stage; ++j) {
                if (A[stage][j] == 0.0) continue;
                for (std::size_t i = 0; i < yy.size(); ++i) yy[i] += h * A[stage][j] * k[j][i];
            }
            k[stage] = f(t + C[stage] * h, yy);
        }
        State y5(y.size()), y4(y.size());
        for (std::size_t i = 0; i < y.size(); ++i) {
            double s5 = 0, s4 = 0;
            for (int j = 0; j < 7; ++j) {
                s5 += B5[j] * k[j][i];
                s4 += B4[j] * k[j][i];
            }
            y5[i] = y[i] + h * s5;
            y4[i] = y[i] + h * s4;
        }
        double error = 0.0;
        for (std::size_t i = 0; i < y.size(); ++i) {
            const double scale = std::max(atol, rtol * std::max(std::abs(y4[i]), std::abs(y5[i])));
            error = std::max(error, std::abs(y4[i] - y5[i]) / scale);
        }
        ++out.steps;
        if (error <= 1.0 || h <= 1e-14) {
            t += h;
            y = y5;
            out.times.push_back(t);
            out.states.push_back(y);
        } else {
            ++out.rejected;
        }
        const double factor = std::clamp(0.9 * std::pow(std::max(error, 1e-16), -0.2), 0.2, 5.0);
        h *= factor;
    }
    return out;
}

Result implicit_trapezoid(const Derivative& f, const State& y0, double t0, double t1, double h,
                          int max_iter) {
    check(y0);
    const int n = std::max(1, static_cast<int>(std::llround((t1 - t0) / h)));
    const double step = (t1 - t0) / n;
    const std::size_t dim = y0.size();
    Result out;
    State y = y0;
    double t = t0;
    out.times.push_back(t);
    out.states.push_back(y);
    for (int i = 0; i < n; ++i) {
        const State f0 = f(t, y);
        State guess(dim);
        for (std::size_t j = 0; j < dim; ++j) guess[j] = y[j] + step * f0[j];
        double norm = 1e300;
        // 真牛顿迭代：(I - h/2 * J) * delta = -(guess - y - h/2*(f0 + f(guess)))
        // 雅可比用数值差分（与 Python 参考实现同一策略），线性解用高斯消元。
        for (int iter = 0; iter < max_iter; ++iter) {
            const State fi = f(t + step, guess);
            State residual(dim);
            norm = 0.0;
            for (std::size_t j = 0; j < dim; ++j) {
                residual[j] = guess[j] - y[j] - step / 2.0 * (f0[j] + fi[j]);
                norm = std::max(norm, std::abs(residual[j]));
            }
            if (norm < 1e-12) break;
            const double eps = 1e-8;
            State matrix(dim * dim, 0.0);
            for (std::size_t col = 0; col < dim; ++col) {
                State shifted = guess;
                shifted[col] += eps;
                const State moved = f(t + step, shifted);
                for (std::size_t row = 0; row < dim; ++row) {
                    const double jac = (moved[row] - fi[row]) / eps;
                    matrix[row * dim + col] = (row == col ? 1.0 : 0.0) - step / 2.0 * jac;
                }
            }
            const State delta = solve_linear(matrix, residual);
            for (std::size_t j = 0; j < dim; ++j) guess[j] -= delta[j];
        }
        if (norm > 1e-6) {
            throw std::runtime_error("隐式梯形法未收敛：请减小步长（刚性系统尤须注意）");
        }
        t += step;
        y = guess;
        out.times.push_back(t);
        out.states.push_back(y);
    }
    out.steps = n;
    return out;
}

}  // namespace pmx
