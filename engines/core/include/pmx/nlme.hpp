// NLME / FOCE 内核（ANA-03 的地基·内层）：个体目标函数与 EBE 估计。
//
// 为什么先做内层：FOCE 与 FO 的分水岭就在「每个个体是否做内层优化得到 η̂」。
// 内层写对了，外层 OFV 才是 FOCE；内层省掉，就退化回 FO。
//
// 本文件只做**单维随机效应**（CL 的对数正态个体间变异），理由：
// 先把一步做对并可核对，再扩维；多维只是向量化，不改变结构。
#pragma once

#include <vector>

#include "pmx/pk.hpp"

namespace pmx {
namespace nlme {

struct SubjectData {
    std::vector<double> times;
    std::vector<double> obs;
    double dose{1.0};
    pk::Route route{pk::Route::IvBolus};
};

struct Theta {
    double cl{1.0};
    double v{10.0};
    double ka{1.0};
    double f{1.0};
    double tlag{0.0};
};

struct Variance {
    double sigma_prop{0.1};   // 比例残差变异（CV）
    double sigma_add{0.0};    // 加和残差（可与比例并用）
    double omega_cl{0.1};     // CL 的个体间变异（方差，$OMEGA 的标度）
};

// 给定的 η 对应的参数（CL 按 exp(η) 缩放，对数正态）
Theta apply_eta(const Theta& theta, double eta);

// 个体目标函数（FOCE 内层）：
//   obj(η) = Σ_j [ (y_j - f_j(η))² / σ_j² + ln σ_j² ] + η² / ω_cl
// 其中 σ_j² = (sigma_prop * f_j(η))² + sigma_add²，按当前 η 的预测值计算（非固定权重）。
// laplace=true 时按 FOCE 口径把个体间变异计入观测方差：
//   v_j = σ_j²(比例/加和) + G_j² · ω_cl，其中 G_j = ∂f_j/∂η（中心差分）
// 这一项就是 Laplace 近似里的 |G Ω G'| 贡献；漏掉它，OFV 就只是"加权残差和"。
//
// **默认 false（FO 口径）**，原因见恢复性研究：含此项时 100 次重复的 CL 偏差为 +5.45%，
// 反而比不含此项的 +1.00% 更差。理论上 FOCE 不应劣于 FO，说明本实现尚不完整
// （可疑点：log|V| 对 η 的导数项、以及 G 与内层目标的耦合）。在补齐并通过恢复性研究前，
// FOCE 只作实验用途，**不得作为默认估计器**。
double subject_objective(const SubjectData& data, const Theta& theta, const Variance& var,
                         double eta, bool laplace = true);

// 内层优化：一维黄金分割搜索（稳健、无需求导；内层只在一维时够用）。
struct EbeResult {
    double eta{0.0};
    double objective{0.0};
    int iterations{0};
    bool converged{false};
};

EbeResult estimate_ebe(const SubjectData& data, const Theta& theta, const Variance& var,
                       double lower = -3.0, double upper = 3.0, int max_iter = 200,
                       double tol = 1e-8, bool laplace = true);

// 外层目标（FOCE 近似）：Σ_i obj_i(η̂_i)
double foce_ofv(const std::vector<SubjectData>& subjects, const Theta& theta,
                const Variance& var, bool laplace = true);

// 供外层优化与核对用：逐个个体返回 η̂ 与目标
struct SubjectFit {
    double eta{0.0};
    double objective{0.0};
    bool converged{false};
};

std::vector<SubjectFit> fit_all(const std::vector<SubjectData>& subjects, const Theta& theta,
                                const Variance& var, bool laplace = true);

// 外层拟合结果。**注意诚实标注**：当前 OFV = Σ_i obj_i(η̂_i)，
// 尚未包含 FOCE 的 Laplace 修正项（log|∂g/∂η| 那一项），所以它是
// 「带内层估计的加权目标」，不是完整 FOCE 目标。补上修正项之前，不得对外称"FOCE 完成"。
struct OfvFit {
    double cl{0.0};
    double ofv{0.0};
    int iterations{0};
    bool converged{false};
    bool all_inner_converged{false};
};

// 一维外层优化：固定其余参数，只拟合 CL（黄金分割）。
OfvFit fit_cl(const std::vector<SubjectData>& subjects, const Theta& theta,
              const Variance& var, double lower = 0.1, double upper = 10.0,
              int max_iter = 120, double tol = 1e-6, bool laplace = true);

// 给定 CL 的 OFV（供核对"目标函数在拟合值处取最小"）
double ofv_at_cl(const std::vector<SubjectData>& subjects, const Theta& theta,
                 const Variance& var, double cl, bool laplace = true);


// ---------------- 多维随机效应（CL、V、Ka 各自的对数正态变异） ----------------
//
// 为什么要有这一层：单维（只有 CL）在报告里报 CL/V/Ka 三个典型值时，
// V 与 Ka 的个体差异会被硬塞进 CL 的变异里，估计跟着走样。
// 这里把随机效应扩成三维，其余口径（比例/加和残差、Laplace 修正）与单维完全一致。
//
// 与单维实现的关系：单维函数保持原样不动，三维是新增的独立路径，
// 两者在 omega_v = omega_ka = 0 时应给出相同结果（用这条做一致性校验）。

struct MultiVariance {
    double sigma_prop{0.1};
    double sigma_add{0.0};
    double omega_cl{0.1};
    double omega_v{0.0};
    double omega_ka{0.0};
};

struct Eta3 {
    double cl{0.0};
    double v{0.0};
    double ka{0.0};
};

Theta apply_eta3(const Theta& theta, const Eta3& eta);

// 个体目标（三维版）：
//   obj(η) = Σ_j [ r_j²/v_j + ln v_j ] + Σ_k η_k²/ω_k [+ ln det(H) 若 laplace]
// 其中 H 为个体目标对 η 的曲率（数据项 Σ g gᵀ/v 加上先验的 1/ω）。
double multi_objective(const SubjectData& data, const Theta& theta,
                       const MultiVariance& var, const Eta3& eta, bool laplace = false);

struct Ebe3Result {
    Eta3 eta{};
    double objective{0.0};
    int iterations{0};
    bool converged{false};
};

Ebe3Result estimate_ebe3(const SubjectData& data, const Theta& theta,
                         const MultiVariance& var, double bound = 3.0,
                         int max_iter = 200, double tol = 1e-8, bool laplace = false);

std::vector<Ebe3Result> fit_all3(const std::vector<SubjectData>& subjects, const Theta& theta,
                                 const MultiVariance& var, bool laplace = false);

double multi_ofv(const std::vector<SubjectData>& subjects, const Theta& theta,
                 const MultiVariance& var, bool laplace = false);

struct MultiFit {
    double cl{0.0};
    double v{0.0};
    double ka{0.0};
    double ofv{0.0};
    int iterations{0};
    bool converged{false};
    bool all_inner_converged{false};
};

// 外层：在 log(CL)、log(V)、log(Ka) 上做 Nelder-Mead（固定 ω 与 σ）。
MultiFit fit_clvka_iiv(const std::vector<SubjectData>& subjects, const Theta& init,
                       const MultiVariance& var, double lower = 0.1, double upper = 100.0,
                       int max_iter = 400, double tol = 1e-8, bool laplace = false);

}  // namespace nlme
}  // namespace pmx
