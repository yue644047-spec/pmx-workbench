// NCA 数值内核（ANA-02）：梯形积分、对数梯形、AUMC、λz 末端相回归。
// 与 src/pmx/ana/nca.py 的 Python 参考实现同一语义，互为交叉验证对照。
// 刻意不依赖任何第三方数值库（§4.1：数值内核基线 = C++20 标准库 + BLAS/LAPACK）。
#pragma once

#include <string>
#include <vector>

namespace pmx {
namespace nca {

struct Series {
    std::vector<double> times;
    std::vector<double> concs;
};

struct LambdaFit {
    bool ok{false};
    double lambda_z{0.0};
    double r2{0.0};
    int points{0};
    double span{0.0};
    std::string reason;
};

// 线性梯形法：按时间排序后求和
double trapezoid(const Series& s);

// 上升段线性、下降段对数（两端浓度须为正才用对数式）
double auc_linear_up_log_down(const Series& s);

// 一阶矩曲线下面积（AUMC），用线性梯形
double aumc(const Series& s);

// λz：在末尾窗口里挑 R² 最好的、点数 >= min_points 的回归
LambdaFit fit_lambda_z(const Series& s, int min_points = 3);

struct SubjectNca {
    bool reportable{false};
    std::string reason;
    double cmax{0.0};
    double tmax{0.0};
    double auc_last{0.0};
    double auc_inf{0.0};
    double auc_extrap_ratio{0.0};
    double lambda_z{0.0};
    double half_life{0.0};
    double cl{0.0};
    double vss{0.0};
    std::vector<std::string> warnings;
    int points_used{0};
};

// 单个受试者的 NCA。不可报时 reportable=false 并给出 reason。
SubjectNca subject(const Series& raw, double dose, int min_points, double min_r2,
                   double max_extrap_ratio, bool use_log_trapezoid, bool keep_values);

}  // namespace nca
}  // namespace pmx
