#include "pmx/nlme.hpp"

#include <cmath>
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

}  // namespace nlme
}  // namespace pmx
