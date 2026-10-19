// 群体 PK 的模型基元（NLME / FOCE 的地基）：一室模型解析预测。
//
// 为什么先做预测而不是直接写 FOCE：FOCE 的目标函数与梯度都建立在「给定参数与随机效应
// 的浓度预测」之上；预测错了，优化器只会更快地收敛到错误答案。
// 这里只放**解析解**（无需求解器），可用闭式公式独立核对。
#pragma once

#include <string>
#include <vector>

namespace pmx {
namespace pk {

struct OneComp {
    double cl{1.0};    // 清除率 L/h
    double v{10.0};    // 分布容积 L
    double ka{1.0};    // 吸收速率常数 1/h（口服用）
    double f{1.0};     // 生物利用度（口服用）
    double tlag{0.0};  // 滞后时间 h
};

// 一室静脉推注：C(t) = (Dose/V) * exp(-k t)，k = CL/V
std::vector<double> predict_iv_bolus(const OneComp& p, double dose,
                                     const std::vector<double>& times);

// 一室一级吸收（口服）：
//   C(t) = F*Dose*ka / (V*(ka-k)) * (exp(-k*t') - exp(-ka*t')),  t' = t - tlag (t' > 0)
// ka == k 时退化为 C(t) = F*Dose*k*t'/V * exp(-k*t')（极限情况，须单独处理，否则除零）
std::vector<double> predict_oral(const OneComp& p, double dose,
                                 const std::vector<double>& times);

// 给药方式
enum class Route { IvBolus, Oral };

std::vector<double> predict(Route route, const OneComp& p, double dose,
                            const std::vector<double>& times);

}  // namespace pk
}  // namespace pmx
