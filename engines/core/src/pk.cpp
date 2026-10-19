#include "pmx/pk.hpp"

#include <cmath>
#include <stdexcept>

namespace pmx {
namespace pk {

std::vector<double> predict_iv_bolus(const OneComp& p, double dose,
                                     const std::vector<double>& times) {
    if (p.v <= 0) throw std::invalid_argument("分布容积必须为正");
    if (p.cl <= 0) throw std::invalid_argument("清除率必须为正");
    const double k = p.cl / p.v;
    std::vector<double> out;
    out.reserve(times.size());
    for (double t : times) {
        if (t < 0) throw std::invalid_argument("时间不能为负");
        out.push_back((dose / p.v) * std::exp(-k * t));
    }
    return out;
}

std::vector<double> predict_oral(const OneComp& p, double dose,
                                 const std::vector<double>& times) {
    if (p.v <= 0) throw std::invalid_argument("分布容积必须为正");
    if (p.cl <= 0) throw std::invalid_argument("清除率必须为正");
    if (p.ka <= 0) throw std::invalid_argument("吸收速率常数必须为正");
    if (p.f <= 0) throw std::invalid_argument("生物利用度必须为正");
    const double k = p.cl / p.v;
    std::vector<double> out;
    out.reserve(times.size());
    for (double t : times) {
        const double tp = t - p.tlag;            // 滞后后的实际时间
        if (t < 0) throw std::invalid_argument("时间不能为负");
        if (tp <= 0) {
            out.push_back(0.0);                  // 尚未吸收
            continue;
        }
        double c;
        if (std::abs(p.ka - k) < 1e-12) {
            // 极限情形：ka 与 k 相等时公式退化，不单独处理会除零
            c = p.f * dose * k * tp / p.v * std::exp(-k * tp);
        } else {
            c = p.f * dose * p.ka / (p.v * (p.ka - k)) *
                (std::exp(-k * tp) - std::exp(-p.ka * tp));
        }
        out.push_back(c);
    }
    return out;
}

std::vector<double> predict(Route route, const OneComp& p, double dose,
                            const std::vector<double>& times) {
    return route == Route::Oral ? predict_oral(p, dose, times)
                                : predict_iv_bolus(p, dose, times);
}

}  // namespace pk
}  // namespace pmx
