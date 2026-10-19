#include "pmx/nca.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <string>

namespace pmx {
namespace nca {
namespace {

Series sorted(const Series& raw) {
    std::vector<std::size_t> order(raw.times.size());
    std::iota(order.begin(), order.end(), 0);
    std::sort(order.begin(), order.end(),
              [&raw](std::size_t a, std::size_t b) { return raw.times[a] < raw.times[b]; });
    Series out;
    out.times.reserve(order.size());
    out.concs.reserve(order.size());
    for (auto idx : order) {
        out.times.push_back(raw.times[idx]);
        out.concs.push_back(raw.concs[idx]);
    }
    return out;
}

}  // namespace

double trapezoid(const Series& raw) {
    const Series s = sorted(raw);
    double total = 0.0;
    for (std::size_t i = 1; i < s.times.size(); ++i)
        total += (s.times[i] - s.times[i - 1]) * (s.concs[i] + s.concs[i - 1]) / 2.0;
    return total;
}

double auc_linear_up_log_down(const Series& raw) {
    const Series s = sorted(raw);
    double total = 0.0;
    for (std::size_t i = 1; i < s.times.size(); ++i) {
        const double dt = s.times[i] - s.times[i - 1];
        const double c0 = s.concs[i - 1];
        const double c1 = s.concs[i];
        if (c0 > 0 && c1 > 0 && c1 < c0)
            total += dt * (c0 - c1) / std::log(c0 / c1);
        else
            total += dt * (c0 + c1) / 2.0;
    }
    return total;
}

double aumc(const Series& raw) {
    const Series s = sorted(raw);
    double total = 0.0;
    for (std::size_t i = 1; i < s.times.size(); ++i) {
        const double dt = s.times[i] - s.times[i - 1];
        total += dt * (s.times[i] * s.concs[i] + s.times[i - 1] * s.concs[i - 1]) / 2.0;
    }
    return total;
}

LambdaFit fit_lambda_z(const Series& raw, int min_points) {
    const Series s = sorted(raw);
    std::vector<std::pair<double, double>> pts;          // 只保留正浓度（对数要求）
    for (std::size_t i = 0; i < s.times.size(); ++i)
        if (s.concs[i] > 0) pts.emplace_back(s.times[i], s.concs[i]);

    LambdaFit best;
    if (static_cast<int>(pts.size()) < min_points) {
        best.reason = "末端相可用点不足（" + std::to_string(pts.size()) + " < " +
                      std::to_string(min_points) + "）";
        return best;
    }
    for (std::size_t start = 0; start + min_points <= pts.size(); ++start) {
        const std::size_t n = pts.size() - start;
        double mx = 0.0, my = 0.0;
        for (std::size_t i = start; i < pts.size(); ++i) {
            mx += pts[i].first;
            my += std::log(pts[i].second);
        }
        mx /= static_cast<double>(n);
        my /= static_cast<double>(n);
        double sxx = 0.0, sxy = 0.0, syy = 0.0;
        for (std::size_t i = start; i < pts.size(); ++i) {
            const double dx = pts[i].first - mx;
            const double dy = std::log(pts[i].second) - my;
            sxx += dx * dx;
            sxy += dx * dy;
            syy += dy * dy;
        }
        if (sxx == 0.0) continue;
        const double slope = sxy / sxx;
        if (slope >= 0.0) continue;                       // 末端相必须下降
        const double r2 = (syy > 0.0) ? (sxy * sxy) / (sxx * syy) : 0.0;
        if (!best.ok || r2 > best.r2) {
            best.ok = true;
            best.lambda_z = -slope;
            best.r2 = r2;
            best.points = static_cast<int>(n);
            best.span = pts.back().first - pts[start].first;
            best.reason.clear();
        }
    }
    if (!best.ok) best.reason = "无可用回归窗口";
    return best;
}

SubjectNca subject(const Series& raw, double dose, int min_points, double min_r2,
                   double max_extrap_ratio, bool use_log_trapezoid, bool keep_values) {
    (void)keep_values;
    SubjectNca out;
    const Series s = sorted(raw);
    if (s.times.empty()) {
        out.reason = "该受试者无浓度记录";
        return out;
    }
    out.cmax = *std::max_element(s.concs.begin(), s.concs.end());
    out.tmax = s.times[static_cast<std::size_t>(
        std::max_element(s.concs.begin(), s.concs.end()) - s.concs.begin())];
    out.auc_last = use_log_trapezoid ? auc_linear_up_log_down(s) : trapezoid(s);

    const LambdaFit fit = fit_lambda_z(s, min_points);
    if (!fit.ok) {
        out.reason = fit.reason;
        return out;
    }
    if (fit.r2 < min_r2) {
        out.reason = "λz 回归 R² 低于阈值";
        return out;
    }
    out.lambda_z = fit.lambda_z;
    out.half_life = std::log(2.0) / fit.lambda_z;
    out.auc_inf = out.auc_last + s.concs.back() / fit.lambda_z;
    out.auc_extrap_ratio = (out.auc_inf - out.auc_last) / out.auc_inf;
    if (out.auc_extrap_ratio > max_extrap_ratio)
        out.warnings.push_back("AUC 外推占比超阈值");
    if (dose > 0) {
        out.cl = dose / out.auc_inf;
        const double t_last = s.times.back();
        const double c_last = s.concs.back();
        const double aumc_inf = aumc(s) + c_last * t_last / fit.lambda_z +
                                c_last / (fit.lambda_z * fit.lambda_z);
        out.vss = out.cl * (aumc_inf / out.auc_inf);
    }
    out.reportable = true;
    out.points_used = fit.points;
    out.reason.clear();
    return out;
}

}  // namespace nca
}  // namespace pmx
