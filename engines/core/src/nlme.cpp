#include "pmx/nlme.hpp"

#include <algorithm>
#include <cmath>
#include <functional>
#include <limits>
#include <stdexcept>

namespace pmx {
namespace nlme {
namespace {

constexpr double kGolden = 0.6180339887498949;

double residual_variance(double prediction, const Variance& var) {
    const double prop = var.sigma_prop * prediction;
    return prop * prop + var.sigma_add * var.sigma_add;
}

double residual_variance_multi(double prediction, const MultiVariance& var) {
    const double prop = var.sigma_prop * prediction;
    return prop * prop + var.sigma_add * var.sigma_add;
}

}  // namespace

Theta apply_eta(const Theta& theta, double eta) {
    Theta out = theta;
    out.cl = theta.cl * std::exp(eta);
    return out;
}

namespace {

std::vector<double> predict_at(const SubjectData& data, const Theta& theta, double eta) {
    const Theta scaled = apply_eta(theta, eta);
    return pk::predict(data.route,
                       pk::OneComp{scaled.cl, scaled.v, scaled.ka, scaled.f, scaled.tlag},
                       data.dose, data.times);
}

}  // namespace

double subject_objective(const SubjectData& data, const Theta& theta, const Variance& var,
                         double eta, bool laplace) {
    if (data.times.size() != data.obs.size())
        throw std::invalid_argument("时间与观测长度不一致");
    if (var.omega_cl <= 0) throw std::invalid_argument("omega_cl 必须为正");
    const std::vector<double> pred = predict_at(data, theta, eta);
    // Laplace 近似：先在 η̂ 处算个体目标的曲率，再补上 log|H|/2 的归一化项。
    // 旧实现是把 G_j²·ω 加进观测方差、同时保留 η²/ω 的先验惩罚——那等于把
    // 随机效应既边缘化了一次又当固定效应罚了一次，口径自相矛盾，
    // 压力测试里偏差反而比 FO 大（CL −8% 对 +4%）。
    // G_j = ∂f_j/∂η 用中心差分。
    std::vector<double> g;
    if (laplace) {
        const double h = 1e-5 * std::max(1.0, std::abs(eta));
        const std::vector<double> plus = predict_at(data, theta, eta + h);
        const std::vector<double> minus = predict_at(data, theta, eta - h);
        g.resize(pred.size());
        for (std::size_t j = 0; j < pred.size(); ++j)
            g[j] = (plus[j] - minus[j]) / (2.0 * h);
    }
    double obj = 0.0;
    double information = 1.0 / var.omega_cl;      // 先验曲率
    for (std::size_t j = 0; j < pred.size(); ++j) {
        const double v = residual_variance(pred[j], var);
        if (v <= 0) throw std::invalid_argument("观测方差非正：检查 sigma 与 omega 设定");
        const double r = data.obs[j] - pred[j];
        obj += r * r / v + std::log(v);
        if (laplace) information += g[j] * g[j] / v;   // 数据曲率
    }
    obj += eta * eta / var.omega_cl;      // 个体间变异的先验惩罚
    if (laplace) obj += std::log(information);    // 归一化项（常数 -log π 省略）
    return obj;
}

EbeResult estimate_ebe(const SubjectData& data, const Theta& theta, const Variance& var,
                       double lower, double upper, int max_iter, double tol, bool laplace) {
    EbeResult out;
    double a = lower;
    double b = upper;
    double x1 = b - kGolden * (b - a);
    double x2 = a + kGolden * (b - a);
    double f1 = subject_objective(data, theta, var, x1, laplace);
    double f2 = subject_objective(data, theta, var, x2, laplace);
    for (int i = 0; i < max_iter; ++i) {
        out.iterations = i + 1;
        if (std::abs(b - a) < tol) {
            out.converged = true;
            break;
        }
        if (f1 < f2) {
            b = x2;
            x2 = x1;
            f2 = f1;
            x1 = b - kGolden * (b - a);
            f1 = subject_objective(data, theta, var, x1, laplace);
        } else {
            a = x1;
            x1 = x2;
            f1 = f2;
            x2 = a + kGolden * (b - a);
            f2 = subject_objective(data, theta, var, x2, laplace);
        }
    }
    out.eta = (a + b) / 2.0;
    out.objective = subject_objective(data, theta, var, out.eta, laplace);
    // 边界处更优说明最优在区间外：不谎称收敛
    const double edge = std::min(subject_objective(data, theta, var, lower, laplace),
                                 subject_objective(data, theta, var, upper, laplace));
    if (out.objective > edge) out.converged = false;
    return out;
}

std::vector<SubjectFit> fit_all(const std::vector<SubjectData>& subjects, const Theta& theta,
                                const Variance& var, bool laplace) {
    std::vector<SubjectFit> out;
    out.reserve(subjects.size());
    for (const auto& s : subjects) {
        const EbeResult r = estimate_ebe(s, theta, var, -3.0, 3.0, 200, 1e-8, laplace);
        out.push_back({r.eta, r.objective, r.converged});
    }
    return out;
}

double foce_ofv(const std::vector<SubjectData>& subjects, const Theta& theta,
                const Variance& var, bool laplace) {
    double total = 0.0;
    for (const auto& fit : fit_all(subjects, theta, var, laplace)) {
        if (!std::isfinite(fit.objective))
            throw std::runtime_error("目标函数出现非有限值：检查参数初值");
        total += fit.objective;
    }
    return total;
}

double ofv_at_cl(const std::vector<SubjectData>& subjects, const Theta& theta,
                 const Variance& var, double cl, bool laplace) {
    Theta scaled = theta;
    scaled.cl = cl;
    return foce_ofv(subjects, scaled, var, laplace);
}

OfvFit fit_cl(const std::vector<SubjectData>& subjects, const Theta& theta,
              const Variance& var, double lower, double upper, int max_iter, double tol,
              bool laplace) {
    if (lower <= 0 || upper <= lower) throw std::invalid_argument("外层搜索区间非法");
    double a = lower, b = upper;
    double x1 = b - kGolden * (b - a);
    double x2 = a + kGolden * (b - a);
    double f1 = ofv_at_cl(subjects, theta, var, x1, laplace);
    double f2 = ofv_at_cl(subjects, theta, var, x2, laplace);
    OfvFit out;
    for (int i = 0; i < max_iter; ++i) {
        out.iterations = i + 1;
        if (std::abs(b - a) < tol) {
            out.converged = true;
            break;
        }
        if (f1 < f2) {
            b = x2; x2 = x1; f2 = f1;
            x1 = b - kGolden * (b - a);
            f1 = ofv_at_cl(subjects, theta, var, x1, laplace);
        } else {
            a = x1; x1 = x2; f1 = f2;
            x2 = a + kGolden * (b - a);
            f2 = ofv_at_cl(subjects, theta, var, x2, laplace);
        }
    }
    out.cl = (a + b) / 2.0;
    out.ofv = ofv_at_cl(subjects, theta, var, out.cl, laplace);
    const auto fits = fit_all(subjects, Theta{out.cl, theta.v, theta.ka, theta.f, theta.tlag},
                              var, laplace);
    out.all_inner_converged = true;
    for (const auto& fit : fits) out.all_inner_converged = out.all_inner_converged && fit.converged;
    return out;
}


// ---------------- 多维随机效应（三维 Nelder-Mead） ----------------
namespace {

std::vector<double> predict_at3(const SubjectData& data, const Theta& theta, const Eta3& eta) {
    const Theta scaled = apply_eta3(theta, eta);
    return pk::predict(data.route,
                       pk::OneComp{scaled.cl, scaled.v, scaled.ka, scaled.f, scaled.tlag},
                       data.dose, data.times);
}

// 3×3 Cholesky 求 log det。非正定就抛错——不能把一个「不是正定」的曲率当成功拟合。
double log_det_3x3(double matrix[3][3], int dim) {
    double lower[3][3] = {{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}};
    for (int i = 0; i < dim; ++i) {
        for (int j = 0; j <= i; ++j) {
            double sum = matrix[i][j];
            for (int k = 0; k < j; ++k) sum -= lower[i][k] * lower[j][k];
            if (i == j) {
                if (sum <= 0.0) throw std::runtime_error("信息阵非正定：检查残差与 omega 设定");
                lower[i][i] = std::sqrt(sum);
            } else {
                lower[i][j] = sum / lower[j][j];
            }
        }
    }
    double total = 0.0;
    for (int i = 0; i < dim; ++i) total += 2.0 * std::log(lower[i][i]);
    return total;
}

// 通用的 Nelder-Mead：内层（η）与外层（θ）都用它，避免两套实现口径漂移。
std::vector<double> nelder_mead(const std::function<double(const std::vector<double>&)>& f,
                                const std::vector<double>& start, double step,
                                int max_iter, double tol, bool* converged) {
    const int n = static_cast<int>(start.size());
    std::vector<std::vector<double>> simplex;
    simplex.push_back(start);
    for (int i = 0; i < n; ++i) {
        std::vector<double> point = start;
        const double delta = (point[i] == 0.0) ? step : step * std::abs(point[i]);
        point[i] += delta;
        simplex.push_back(point);
    }
    std::vector<double> values;
    for (const auto& point : simplex) values.push_back(f(point));
    *converged = false;
    for (int iter = 0; iter < max_iter; ++iter) {
        std::vector<int> order(n + 1);
        for (int i = 0; i <= n; ++i) order[i] = i;
        std::sort(order.begin(), order.end(),
                  [&](int a, int b) { return values[a] < values[b]; });
        std::vector<std::vector<double>> s2;
        std::vector<double> v2;
        for (int i = 0; i <= n; ++i) { s2.push_back(simplex[order[i]]); v2.push_back(values[order[i]]); }
        simplex = s2; values = v2;
        if (std::abs(values.back() - values.front()) <= tol * (std::abs(values.front()) + tol)) {
            *converged = true;
            break;
        }
        std::vector<double> centroid(n, 0.0);
        for (int i = 0; i < n; ++i)
            for (int d = 0; d < n; ++d) centroid[d] += simplex[i][d] / n;
        std::vector<double> worst = simplex[n];
        std::vector<double> reflected(n);
        for (int d = 0; d < n; ++d) reflected[d] = centroid[d] + (centroid[d] - worst[d]);
        const double f_reflected = f(reflected);
        if (f_reflected < values[0]) {
            std::vector<double> expanded(n);
            for (int d = 0; d < n; ++d) expanded[d] = centroid[d] + 2.0 * (centroid[d] - worst[d]);
            const double f_expanded = f(expanded);
            if (f_expanded < f_reflected) { simplex[n] = expanded; values[n] = f_expanded; }
            else { simplex[n] = reflected; values[n] = f_reflected; }
        } else if (f_reflected < values[n - 1]) {
            simplex[n] = reflected; values[n] = f_reflected;
        } else {
            std::vector<double> contracted(n);
            for (int d = 0; d < n; ++d) contracted[d] = centroid[d] + 0.5 * (worst[d] - centroid[d]);
            const double f_contracted = f(contracted);
            if (f_contracted < values[n]) { simplex[n] = contracted; values[n] = f_contracted; }
            else {
                for (int i = 1; i <= n; ++i)
                    for (int d = 0; d < n; ++d)
                        simplex[i][d] = simplex[0][d] + 0.5 * (simplex[i][d] - simplex[0][d]);
                for (int i = 1; i <= n; ++i) values[i] = f(simplex[i]);
            }
        }
    }
    std::vector<int> order(n + 1);
    for (int i = 0; i <= n; ++i) order[i] = i;
    std::sort(order.begin(), order.end(), [&](int a, int b) { return values[a] < values[b]; });
    return simplex[order[0]];
}

}  // namespace

Theta apply_eta3(const Theta& theta, const Eta3& eta) {
    Theta out = theta;
    out.cl = theta.cl * std::exp(eta.cl);
    out.v = theta.v * std::exp(eta.v);
    out.ka = theta.ka * std::exp(eta.ka);
    return out;
}

double multi_objective(const SubjectData& data, const Theta& theta,
                       const MultiVariance& var, const Eta3& eta, bool laplace) {
    if (data.times.size() != data.obs.size())
        throw std::invalid_argument("时间与观测长度不一致");
    if (var.omega_cl < 0 || var.omega_v < 0 || var.omega_ka < 0)
        throw std::invalid_argument("omega 不能为负");
    const double omegas[3] = {var.omega_cl, var.omega_v, var.omega_ka};
    const double etas[3] = {eta.cl, eta.v, eta.ka};

    const std::vector<double> pred = predict_at3(data, theta, eta);
    std::vector<std::vector<double>> grads;       // 3 × n（仅 laplace 时需要）
    if (laplace) {
        const double h = 1e-5;
        for (int k = 0; k < 3; ++k) {
            if (omegas[k] <= 0.0) { grads.push_back({}); continue; }
            Eta3 plus = eta, minus = eta;
            (&plus.cl)[k] += h;
            (&minus.cl)[k] -= h;
            const std::vector<double> fp = predict_at3(data, theta, plus);
            const std::vector<double> fm = predict_at3(data, theta, minus);
            std::vector<double> g(pred.size());
            for (std::size_t j = 0; j < pred.size(); ++j) g[j] = (fp[j] - fm[j]) / (2.0 * h);
            grads.push_back(g);
        }
    }

    double obj = 0.0;
    double info[3][3] = {{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}};
    int dim = 0;
    for (int k = 0; k < 3; ++k) {
        if (omegas[k] <= 0.0) {
            // 方差为 0 表示该维不随机：η 必须为 0，否则目标为无穷
            if (etas[k] != 0.0) return std::numeric_limits<double>::infinity();
            continue;
        }
        obj += etas[k] * etas[k] / omegas[k];
        info[dim][dim] = 1.0 / omegas[k];
        ++dim;
    }
    // 把每个观测的 r²/v 与 g gᵀ / v 累加。信息阵的行列顺序与「自由维」一致。
    int map[3] = {-1, -1, -1};
    int cursor = 0;
    for (int k = 0; k < 3; ++k) if (omegas[k] > 0.0) map[k] = cursor++;

    for (std::size_t j = 0; j < pred.size(); ++j) {
        const double v = residual_variance_multi(pred[j], var);
        if (v <= 0) throw std::invalid_argument("观测方差非正：检查 sigma 与 omega 设定");
        const double r = data.obs[j] - pred[j];
        obj += r * r / v + std::log(v);
        if (laplace && dim > 0) {
            for (int a = 0; a < 3; ++a) {
                if (map[a] < 0) continue;
                for (int b = 0; b < 3; ++b) {
                    if (map[b] < 0) continue;
                    info[map[a]][map[b]] += grads[a][j] * grads[b][j] / v;
                }
            }
        }
    }
    if (laplace && dim > 0) obj += log_det_3x3(info, dim);
    return obj;
}

Ebe3Result estimate_ebe3(const SubjectData& data, const Theta& theta,
                         const MultiVariance& var, double bound, int max_iter,
                         double tol, bool laplace) {
    Ebe3Result out;
    const double omegas[3] = {var.omega_cl, var.omega_v, var.omega_ka};
    int free_count = 0;
    for (int k = 0; k < 3; ++k) if (omegas[k] > 0.0) ++free_count;
    if (free_count == 0) {
        out.eta = Eta3{};
        out.objective = multi_objective(data, theta, var, out.eta, laplace);
        out.converged = true;
        return out;
    }
    std::vector<double> start(free_count, 0.0);
    const std::function<double(const std::vector<double>&)> f =
        [&](const std::vector<double>& point) {
            Eta3 eta{};
            int cursor = 0;
            double* slots[3] = {&eta.cl, &eta.v, &eta.ka};
            for (int k = 0; k < 3; ++k) if (omegas[k] > 0.0) *slots[k] = point[cursor++];
            for (int k = 0; k < 3; ++k)
                if (omegas[k] > 0.0 && std::abs((&eta.cl)[k]) > bound)
                    return std::numeric_limits<double>::infinity();
            return multi_objective(data, theta, var, eta, laplace);
        };
    bool converged = false;
    const std::vector<double> best = nelder_mead(f, start, 0.5, max_iter, tol, &converged);
    int cursor = 0;
    double* slots[3] = {&out.eta.cl, &out.eta.v, &out.eta.ka};
    for (int k = 0; k < 3; ++k) if (omegas[k] > 0.0) *slots[k] = best[cursor++];
    out.objective = multi_objective(data, theta, var, out.eta, laplace);
    out.converged = converged;
    return out;
}

std::vector<Ebe3Result> fit_all3(const std::vector<SubjectData>& subjects, const Theta& theta,
                                 const MultiVariance& var, bool laplace) {
    std::vector<Ebe3Result> out;
    out.reserve(subjects.size());
    for (const auto& subject : subjects)
        out.push_back(estimate_ebe3(subject, theta, var, 3.0, 200, 1e-8, laplace));
    return out;
}

double multi_ofv(const std::vector<SubjectData>& subjects, const Theta& theta,
                 const MultiVariance& var, bool laplace) {
    double total = 0.0;
    for (const auto& fit : fit_all3(subjects, theta, var, laplace)) {
        if (!std::isfinite(fit.objective))
            throw std::runtime_error("目标函数出现非有限值：检查参数初值");
        total += fit.objective;
    }
    return total;
}

MultiFit fit_clvka_iiv(const std::vector<SubjectData>& subjects, const Theta& init,
                       const MultiVariance& var, double lower, double upper,
                       int max_iter, double tol, bool laplace) {
    if (lower <= 0 || upper <= lower) throw std::invalid_argument("外层搜索区间非法");
    if (init.cl <= 0 || init.v <= 0 || init.ka <= 0)
        throw std::invalid_argument("初值必须为正");
    const std::function<double(const std::vector<double>&)> f =
        [&](const std::vector<double>& point) {
            Theta theta = init;
            theta.cl = std::exp(point[0]);
            theta.v = std::exp(point[1]);
            theta.ka = std::exp(point[2]);
            if (theta.cl < lower || theta.cl > upper || theta.v < lower || theta.v > upper ||
                theta.ka < lower || theta.ka > upper)
                return std::numeric_limits<double>::infinity();
            try {
                return multi_ofv(subjects, theta, var, laplace);
            } catch (const std::exception&) {
                return std::numeric_limits<double>::infinity();
            }
        };
    const std::vector<double> start = {std::log(init.cl), std::log(init.v), std::log(init.ka)};
    bool converged = false;
    const std::vector<double> best = nelder_mead(f, start, 0.2, max_iter, tol, &converged);
    MultiFit out;
    out.cl = std::exp(best[0]);
    out.v = std::exp(best[1]);
    out.ka = std::exp(best[2]);
    out.converged = converged;
    Theta theta = init;
    theta.cl = out.cl; theta.v = out.v; theta.ka = out.ka;
    out.ofv = multi_ofv(subjects, theta, var, laplace);
    out.all_inner_converged = true;
    for (const auto& fit : fit_all3(subjects, theta, var, laplace))
        out.all_inner_converged = out.all_inner_converged && fit.converged;
    return out;
}

}  // namespace nlme
}  // namespace pmx
