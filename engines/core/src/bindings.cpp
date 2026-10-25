// pybind11 绑定：把 C++20 内核暴露成 Python 模块 pmx_core（§4.1 的「统一任务接口」入口）。
#include <pybind11/functional.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "pmx/nca.hpp"
#include "pmx/nlme.hpp"
#include "pmx/pk.hpp"
#include "pmx/solver.hpp"

namespace py = pybind11;

namespace {

py::dict to_dict(const pmx::Result& r) {
    py::dict out;
    out["times"] = r.times;
    out["states"] = r.states;
    out["steps"] = r.steps;
    out["rejected"] = r.rejected;
    return out;
}

}  // namespace

PYBIND11_MODULE(pmx_core, m) {
    m.doc() = "定量药理学工作台 · 共享求解器（C++20 第一实现）";
    m.attr("__version__") = "0.1.0";

    m.def(
        "rk4",
        [](const pmx::Derivative& f, const pmx::State& y0, double t0, double t1, double h) {
            return to_dict(pmx::rk4(f, y0, t0, t1, h));
        },
        py::arg("f"), py::arg("y0"), py::arg("t0"), py::arg("t1"), py::arg("h"));

    m.def(
        "rk45",
        [](const pmx::Derivative& f, const pmx::State& y0, double t0, double t1, double rtol,
           double atol, double h0, int max_steps) {
            return to_dict(pmx::rk45(f, y0, t0, t1, rtol, atol, h0, max_steps));
        },
        py::arg("f"), py::arg("y0"), py::arg("t0"), py::arg("t1"), py::arg("rtol") = 1e-8,
        py::arg("atol") = 1e-10, py::arg("h0") = 0.0, py::arg("max_steps") = 100000);

    // 原生导数基准：导数在 C++ 侧计算，不跨语言回调。
    // 用途是把「内核自身速度」与「跨语言回调开销」分开量——
    // 否则用 Python lambda 做导数时，C++ 永远只快一点点，结论会被误读成"内核没优势"。
    // ---------------- NCA（ANA-02） ----------------
    m.def("nca_trapezoid", [](const std::vector<double>& t, const std::vector<double>& c) {
        return pmx::nca::trapezoid({t, c});
    }, py::arg("times"), py::arg("concs"));

    m.def("nca_auc_log", [](const std::vector<double>& t, const std::vector<double>& c) {
        return pmx::nca::auc_linear_up_log_down({t, c});
    }, py::arg("times"), py::arg("concs"));

    m.def("nca_aumc", [](const std::vector<double>& t, const std::vector<double>& c) {
        return pmx::nca::aumc({t, c});
    }, py::arg("times"), py::arg("concs"));

    m.def("nca_lambda_z", [](const std::vector<double>& t, const std::vector<double>& c,
                             int min_points) {
        const auto fit = pmx::nca::fit_lambda_z({t, c}, min_points);
        py::dict out;
        out["ok"] = fit.ok;
        out["lambda_z"] = fit.lambda_z;
        out["r2"] = fit.r2;
        out["points"] = fit.points;
        out["span"] = fit.span;
        out["reason"] = fit.reason;
        return out;
    }, py::arg("times"), py::arg("concs"), py::arg("min_points") = 3);

    m.def("nca_subject", [](const std::vector<double>& t, const std::vector<double>& c,
                            double dose, int min_points, double min_r2,
                            double max_extrap_ratio, bool use_log_trapezoid) {
        const auto r = pmx::nca::subject({t, c}, dose, min_points, min_r2, max_extrap_ratio,
                                         use_log_trapezoid, true);
        py::dict out;
        out["reportable"] = r.reportable;
        out["reason"] = r.reason;
        out["cmax"] = r.cmax;
        out["tmax"] = r.tmax;
        out["auc_last"] = r.auc_last;
        out["auc_inf"] = r.auc_inf;
        out["auc_extrap_ratio"] = r.auc_extrap_ratio;
        out["lambda_z"] = r.lambda_z;
        out["half_life"] = r.half_life;
        out["cl"] = r.cl;
        out["vss"] = r.vss;
        out["warnings"] = r.warnings;
        out["points_used"] = r.points_used;
        return out;
    }, py::arg("times"), py::arg("concs"), py::arg("dose"), py::arg("min_points") = 3,
       py::arg("min_r2") = 0.90, py::arg("max_extrap_ratio") = 0.20,
       py::arg("use_log_trapezoid") = false);

    // ---------------- 群体 PK 预测（NLME 地基） ----------------
    m.def("pk_predict", [](const std::string& route, double cl, double v, double ka, double f,
                           double tlag, double dose, const std::vector<double>& times) {
        pmx::pk::OneComp p{cl, v, ka, f, tlag};
        const auto kind = (route == "oral") ? pmx::pk::Route::Oral : pmx::pk::Route::IvBolus;
        return pmx::pk::predict(kind, p, dose, times);
    }, py::arg("route"), py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0,
       py::arg("f") = 1.0, py::arg("tlag") = 0.0, py::arg("dose") = 1.0,
       py::arg("times") = std::vector<double>{});

    // ---------------- NLME 内层（FOCE）：个体目标与 EBE ----------------
    m.def("nlme_subject_objective",
          [](const std::vector<double>& times, const std::vector<double>& obs, double dose,
             const std::string& route, double cl, double v, double ka, double f, double tlag,
             double sigma_prop, double sigma_add, double omega_cl, double eta,
             bool laplace) {
              pmx::nlme::SubjectData data{times, obs, dose,
                                          route == "oral" ? pmx::pk::Route::Oral
                                                          : pmx::pk::Route::IvBolus};
              return pmx::nlme::subject_objective(
                  data, {cl, v, ka, f, tlag}, {sigma_prop, sigma_add, omega_cl}, eta,
                  laplace);
          },
          py::arg("times"), py::arg("obs"), py::arg("dose"), py::arg("route"),
          py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0, py::arg("f") = 1.0,
          py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.1, py::arg("sigma_add") = 0.0,
          py::arg("omega_cl") = 0.1, py::arg("eta") = 0.0, py::arg("laplace") = false);

    m.def("nlme_estimate_ebe",
          [](const std::vector<double>& times, const std::vector<double>& obs, double dose,
             const std::string& route, double cl, double v, double ka, double f, double tlag,
             double sigma_prop, double sigma_add, double omega_cl, bool laplace) {
              pmx::nlme::SubjectData data{times, obs, dose,
                                          route == "oral" ? pmx::pk::Route::Oral
                                                          : pmx::pk::Route::IvBolus};
              const auto r = pmx::nlme::estimate_ebe(
                  data, {cl, v, ka, f, tlag}, {sigma_prop, sigma_add, omega_cl},
                  -3.0, 3.0, 200, 1e-8, laplace);
              py::dict out;
              out["eta"] = r.eta;
              out["objective"] = r.objective;
              out["iterations"] = r.iterations;
              out["converged"] = r.converged;
              return out;
          },
          py::arg("times"), py::arg("obs"), py::arg("dose"), py::arg("route"),
          py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0, py::arg("f") = 1.0,
          py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.1, py::arg("sigma_add") = 0.0,
          py::arg("omega_cl") = 0.1, py::arg("laplace") = false);

    m.def("nlme_fit_cl", [](py::list subjects, double v, double ka, double f, double tlag,
                            double sigma_prop, double sigma_add, double omega_cl,
                            double lower, double upper, bool laplace) {
        std::vector<pmx::nlme::SubjectData> data;
        for (auto item : subjects) {
            py::dict d = py::cast<py::dict>(item);
            pmx::nlme::SubjectData s;
            s.times = py::cast<std::vector<double>>(d["times"]);
            s.obs = py::cast<std::vector<double>>(d["obs"]);
            s.dose = py::cast<double>(d["dose"]);
            s.route = py::cast<std::string>(d["route"]) == "oral" ? pmx::pk::Route::Oral
                                                                 : pmx::pk::Route::IvBolus;
            data.push_back(s);
        }
        const auto r = pmx::nlme::fit_cl(data, {1.0, v, ka, f, tlag},
                                         {sigma_prop, sigma_add, omega_cl}, lower, upper,
                                         120, 1e-6, laplace);
        py::dict out;
        out["cl"] = r.cl;
        out["ofv"] = r.ofv;
        out["iterations"] = r.iterations;
        out["converged"] = r.converged;
        out["all_inner_converged"] = r.all_inner_converged;
        return out;
    }, py::arg("subjects"), py::arg("v"), py::arg("ka") = 1.0, py::arg("f") = 1.0,
       py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.05, py::arg("sigma_add") = 0.0,
       py::arg("omega_cl") = 0.1, py::arg("lower") = 0.1, py::arg("upper") = 10.0,
       py::arg("laplace") = false);

    m.def("nlme_ofv_at_cl", [](py::list subjects, double cl, double v, double ka, double f,
                               double tlag, double sigma_prop, double sigma_add,
                               double omega_cl, bool laplace) {
        std::vector<pmx::nlme::SubjectData> data;
        for (auto item : subjects) {
            py::dict d = py::cast<py::dict>(item);
            pmx::nlme::SubjectData s;
            s.times = py::cast<std::vector<double>>(d["times"]);
            s.obs = py::cast<std::vector<double>>(d["obs"]);
            s.dose = py::cast<double>(d["dose"]);
            s.route = py::cast<std::string>(d["route"]) == "oral" ? pmx::pk::Route::Oral
                                                                 : pmx::pk::Route::IvBolus;
            data.push_back(s);
        }
        return pmx::nlme::ofv_at_cl(data, {cl, v, ka, f, tlag},
                                    {sigma_prop, sigma_add, omega_cl}, cl, laplace);
    }, py::arg("subjects"), py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0,
       py::arg("f") = 1.0, py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.05,
       py::arg("sigma_add") = 0.0, py::arg("omega_cl") = 0.1, py::arg("laplace") = false);

    // ---------------- NLME 多维随机效应（CL / V / Ka） ----------------
    auto load_subjects = [](py::list subjects) {
        std::vector<pmx::nlme::SubjectData> data;
        for (auto item : subjects) {
            py::dict d = py::cast<py::dict>(item);
            pmx::nlme::SubjectData s;
            s.times = py::cast<std::vector<double>>(d["times"]);
            s.obs = py::cast<std::vector<double>>(d["obs"]);
            s.dose = py::cast<double>(d["dose"]);
            s.route = py::cast<std::string>(d["route"]) == "oral" ? pmx::pk::Route::Oral
                                                                 : pmx::pk::Route::IvBolus;
            data.push_back(s);
        }
        return data;
    };

    m.def("nlme_multi_objective",
          [](const std::vector<double>& times, const std::vector<double>& obs, double dose,
             const std::string& route, double cl, double v, double ka, double f, double tlag,
             double sigma_prop, double sigma_add, double omega_cl, double omega_v,
             double omega_ka, double eta_cl, double eta_v, double eta_ka, bool laplace) {
              pmx::nlme::SubjectData data{times, obs, dose,
                                          route == "oral" ? pmx::pk::Route::Oral
                                                          : pmx::pk::Route::IvBolus};
              return pmx::nlme::multi_objective(
                  data, {cl, v, ka, f, tlag},
                  {sigma_prop, sigma_add, omega_cl, omega_v, omega_ka},
                  {eta_cl, eta_v, eta_ka}, laplace);
          },
          py::arg("times"), py::arg("obs"), py::arg("dose"), py::arg("route"),
          py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0, py::arg("f") = 1.0,
          py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.1, py::arg("sigma_add") = 0.0,
          py::arg("omega_cl") = 0.1, py::arg("omega_v") = 0.0, py::arg("omega_ka") = 0.0,
          py::arg("eta_cl") = 0.0, py::arg("eta_v") = 0.0, py::arg("eta_ka") = 0.0,
          py::arg("laplace") = false);

    m.def("nlme_multi_ebe",
          [](const std::vector<double>& times, const std::vector<double>& obs, double dose,
             const std::string& route, double cl, double v, double ka, double f, double tlag,
             double sigma_prop, double sigma_add, double omega_cl, double omega_v,
             double omega_ka, bool laplace) {
              pmx::nlme::SubjectData data{times, obs, dose,
                                          route == "oral" ? pmx::pk::Route::Oral
                                                          : pmx::pk::Route::IvBolus};
              const auto r = pmx::nlme::estimate_ebe3(
                  data, {cl, v, ka, f, tlag},
                  {sigma_prop, sigma_add, omega_cl, omega_v, omega_ka}, 3.0, 200, 1e-8,
                  laplace);
              py::dict out;
              out["eta_cl"] = r.eta.cl;
              out["eta_v"] = r.eta.v;
              out["eta_ka"] = r.eta.ka;
              out["objective"] = r.objective;
              out["converged"] = r.converged;
              return out;
          },
          py::arg("times"), py::arg("obs"), py::arg("dose"), py::arg("route"),
          py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0, py::arg("f") = 1.0,
          py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.1, py::arg("sigma_add") = 0.0,
          py::arg("omega_cl") = 0.1, py::arg("omega_v") = 0.0, py::arg("omega_ka") = 0.0,
          py::arg("laplace") = false);

    m.def("nlme_multi_ofv",
          [load_subjects](py::list subjects, double cl, double v, double ka, double f,
                          double tlag, double sigma_prop, double sigma_add, double omega_cl,
                          double omega_v, double omega_ka, bool laplace) {
              const auto data = load_subjects(subjects);
              return pmx::nlme::multi_ofv(
                  data, {cl, v, ka, f, tlag},
                  {sigma_prop, sigma_add, omega_cl, omega_v, omega_ka}, laplace);
          },
          py::arg("subjects"), py::arg("cl"), py::arg("v"), py::arg("ka") = 1.0,
          py::arg("f") = 1.0, py::arg("tlag") = 0.0, py::arg("sigma_prop") = 0.1,
          py::arg("sigma_add") = 0.0, py::arg("omega_cl") = 0.1, py::arg("omega_v") = 0.0,
          py::arg("omega_ka") = 0.0, py::arg("laplace") = false);

    m.def("nlme_multi_fit",
          [load_subjects](py::list subjects, double init_cl, double init_v, double init_ka,
                          double f, double tlag, double sigma_prop, double sigma_add,
                          double omega_cl, double omega_v, double omega_ka, double lower,
                          double upper, int max_iter, bool laplace) {
              const auto data = load_subjects(subjects);
              const auto r = pmx::nlme::fit_clvka_iiv(
                  data, {init_cl, init_v, init_ka, f, tlag},
                  {sigma_prop, sigma_add, omega_cl, omega_v, omega_ka}, lower, upper,
                  max_iter, 1e-8, laplace);
              py::dict out;
              out["cl"] = r.cl;
              out["v"] = r.v;
              out["ka"] = r.ka;
              out["ofv"] = r.ofv;
              out["converged"] = r.converged;
              out["all_inner_converged"] = r.all_inner_converged;
              return out;
          },
          py::arg("subjects"), py::arg("init_cl") = 3.0, py::arg("init_v") = 30.0,
          py::arg("init_ka") = 1.5, py::arg("f") = 1.0, py::arg("tlag") = 0.0,
          py::arg("sigma_prop") = 0.1, py::arg("sigma_add") = 0.0, py::arg("omega_cl") = 0.1,
          py::arg("omega_v") = 0.0, py::arg("omega_ka") = 0.0, py::arg("lower") = 0.1,
          py::arg("upper") = 100.0, py::arg("max_iter") = 400, py::arg("laplace") = false);

    m.def(
        "bench_decay",
        [](int steps) {
            const pmx::Derivative f = [](double, const pmx::State& y) {
                return pmx::State{-y[0]};
            };
            return to_dict(pmx::rk4(f, pmx::State{1.0}, 0.0, 100.0, 100.0 / steps));
        },
        py::arg("steps"));

    m.def(
        "implicit_trapezoid",
        [](const pmx::Derivative& f, const pmx::State& y0, double t0, double t1, double h,
           int max_iter) {
            return to_dict(pmx::implicit_trapezoid(f, y0, t0, t1, h, max_iter));
        },
        py::arg("f"), py::arg("y0"), py::arg("t0"), py::arg("t1"), py::arg("h"),
        py::arg("max_iter") = 50);
}
