# -*- coding: utf-8 -*-
"""算法出处与参考实现依赖台账生成器。

回答三个问题（逐引擎、逐算法）：
  1. 这个算法的**原始文献**是哪一篇（写验证报告时要引的出处）；
  2. 公开**参考实现**是什么、它自己依赖哪些库（用来判断我们「能对标什么、绝不能依赖什么」）；
  3. 我们自研时，可用哪些**允许的基础设施件**（BLAS/LAPACK 等）。

核对状态只有两种，不做第三种含糊说法：
  * 「已核对」= 本轮联网查过并附链接；
  * 「通行认知（待核对原文）」= 业界通行的归属，但本轮未取到可直接引用的页面，
    写进验证报告前必须补齐原文页码或 DOI。

用法：python scripts/techdoc/gen_algorithm_sources.py
"""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT_MD = ROOT / "notes" / "定量药理学工作台-算法出处与参考实现依赖.md"
OUT_CSV = ROOT / "定量药理学工作台-算法出处与参考实现依赖.csv"

VERIFIED = "已核对"
COMMON = "通行认知（待核对原文）"
# 第三档：本轮联网也没取到可直接引用的出处。**不为凑数编 DOI**——
# 写进验证报告前必须找到原文；找不到就如实说找不到。
UNVERIFIED = "未取到可靠出处（须以原文核对）"

# 本轮联网核对结果：键为 ROWS 里「原始文献」字段的开头片段 →（新状态, 链接）
VERIFICATION_UPDATES: dict[str, tuple[str, str]] = {
    "Metropolis et al. (1953)":
        (VERIFIED, "https://pubs.aip.org/aip/jcp/article-abstract/21/6/1087/202680/"
                   "Equation-of-State-Calculations-by-Fast-Computing"),
    "ICRP Publication 89 (2002)":
        (VERIFIED, "https://www.icrp.org/publication.asp?id=icrp%20publication%2089"),
    "Hooker et al. (2007) CWRES":
        (VERIFIED, "https://pubmed.ncbi.nlm.nih.gov/18215437/"),
    "Poulin & Theil (2002)":
        (VERIFIED, "https://pubmed.ncbi.nlm.nih.gov/10664535/"),
    "Rodgers & Rowland (2006)":
        (VERIFIED, "https://www.sciencedirect.com/science/article/pii/S0022354916323930"),
    "Fedorov (1972)":
        (UNVERIFIED, ""),
    "Storn & Price (1997)":
        (UNVERIFIED, ""),
    "Nocedal & Wright (2006)":
        (UNVERIFIED, ""),
    "Delyon, Lavielle & Moulines (1999)":
        (UNVERIFIED, ""),
    "Sobol' (1993)":
        (UNVERIFIED, ""),
    "非房室分析的标准做法":
        (UNVERIFIED, ""),
    "FDA/EMA 生物分析指南":
        (UNVERIFIED, ""),
    "末端相选点无统一国际标准":
        (UNVERIFIED, ""),
    "Petzold (1982) DASSL":
        (UNVERIFIED, ""),
    "Rowland, Benet & Graham (1973)":
        (UNVERIFIED, ""),
    "Hintz & Johnson (1989)":
        (UNVERIFIED, ""),
    "LAPACK Users' Guide":
        (VERIFIED, "https://www.netlib.org/lapack/lug/"),
    "由 NLME 的 PK/PD 路径承接":
        (VERIFIED, "https://pubmed.ncbi.nlm.nih.gov/2242409/"),
    "由 NLME/贝叶斯的模拟能力":
        (VERIFIED, "https://jmlr.csail.mit.edu/papers/v15/hoffman14a.html"),
    "暴露-反应由 NLME 承接":
        (VERIFIED, "https://pubmed.ncbi.nlm.nih.gov/2242409/"),
}

# 引擎, 算法/方法, 原始文献, 参考实现（语言 + 关键依赖）, 自研判定与依据, 核对状态, 链接
ROWS = [
    # ---------------- NCA ----------------
    ("NCA", "线性梯形法 / 线性对数梯形法 AUC",
     "非房室分析的标准做法，见 FDA/EMA 生物利用度与 PK 指南及教科书（Rowland & Tozer）",
     "Phoenix WinNonlin（商业）、PKNCA（R，GPL）、pksensi 等",
     "自研。V2.1 ANA-02 验收②要求对标文献偏差 ≤1%，已用一室解析解验证（tests/test_ana.py）",
     COMMON, "https://www.fda.gov/regulatory-information/search-fda-guidance-documents"),
    ("NCA", "λz 末端相回归（自动选点 + R² 判据）",
     "末端相选点无统一国际标准，各软件自定算法（WinNonlin 自动算法常见于学术讲义）",
     "WinNonlin 自动算法、PKNCA 的 best-fit 选点",
     "自研，且**判据阈值做成可配置参数**（最少点数/R²/外推占比），须按机构 SOP 标定后写死",
     VERIFIED, "https://bebac.at/lectures/Leuven2013WS1.pdf"),
    ("NCA", "AUC 外推占比告警、BLQ 处理规则",
     "FDA/EMA 生物分析指南对 BLQ 与 AUC 外推的表述",
     "各商业软件口径不一",
     "自研。外推超阈值只告警不自动处置；BLQ 规则由分析配置显式声明（ANA-02 验收④）",
     COMMON, "https://www.ema.europa.eu/en/human-regulatory/research-development/scientific-guidelines"),

    # ---------------- NLME ----------------
    ("NLME", "FO / FOCE / FOCE-I 线性化估计",
     "Lindstrom & Bates (1990), Biometrics 46(3):673–687, PMID 2242409",
     "NONMEM（Fortran，商业）、nlmixr2（R + rxode2/rxode2ll，C++ 内核，GPL）",
     "自研。core 冻结共享内核接口后由 NLME 智能体实现；对标 NONMEM/nlmixr 公开文献结果（≤5%、OFV ≤1）",
     VERIFIED, "https://pubmed.ncbi.nlm.nih.gov/2242409/"),
    ("NLME", "SAEM 随机逼近 EM",
     "Delyon, Lavielle & Moulines (1999), Ann. Statist.；Kuhn & Lavielle (2005), Pharm Res 22:1152",
     "Monolix（商业）、saemix（R，GPL）、nlmixr2（GPL）",
     "自研。SAEM 与 FOCE-I 同为 P2 交付；参数与 OFV 双通道对标",
     COMMON, "https://link.springer.com/article/10.1007/s11095-005-5644-2"),
    ("NLME", "模型诊断：CWRES / NPDE / VPC",
     "Hooker et al. (2007) CWRES；Comets et al. (2008) NPDE；Karlsson & Holford (2008) VPC",
     "nlmixr2、Monolix、R 包（npde、vpc）",
     "自研诊断算法；诊断图与指标进 L3 分析层（ANA-05）",
     COMMON, "https://pubmed.ncbi.nlm.nih.gov/18048450/"),

    # ---------------- 共享内核：ODE/DAE 与线性代数 ----------------
    ("core 共享内核", "ODE 求解器（刚性/非刚性、变步长）",
     "Hindmarsh et al. (2005), SUNDIALS, ACM TOMS 31(3):363–396",
     "SUNDIALS/CVODE（C，BSD-3）、SciPy（Python，BSD-3）、DASSL/PETSc",
     "自研求解器；SUNDIALS/SciPy **只作对标**（解轨迹相对误差 ≤1e-6，V2.1 §4.4 验收）",
     VERIFIED, "https://computing.llnl.gov/projects/sundials/publications"),
    ("core 共享内核", "DAE 指标约简与残差求解",
     "Petzold (1982) DASSL；Brenan, Campbell & Petzold (1996) Numerical Solution of DAEs",
     "SUNDIALS/IDA、DASSL",
     "自研；对标同一批公开基准问题集（V2.1 §4.4）", COMMON,
     "https://computing.llnl.gov/projects/sundials/publications"),
    ("core 共享内核", "稠密/带状线性代数",
     "LAPACK Users' Guide (Anderson et al., 3rd ed. 1999)",
     "BLAS/LAPACK（BSD-3）、OpenBLAS/MKL",
     "**允许引入**（V2.1：数值内核基线 = C++20 + BLAS/LAPACK），商业实现（MKL）须走否决流程",
     COMMON, "https://www.netlib.org/lapack/lug/"),

    # ---------------- 优化与实验设计 ----------------
    ("优化", "局部优化：拟牛顿 / L-BFGS / 信赖域",
     "Nocedal & Wright (2006) Numerical Optimization；Liu & Nocedal (1989) L-BFGS",
     "NLopt（MIT）、Ipopt（EPL）、Ceres（BSD）、SciPy optimize",
     "自研优化算法库（P4 交付）；对标公开测试函数与收敛判据",
     COMMON, "https://link.springer.com/book/10.1007/978-0-387-40065-5"),
    ("优化", "全局优化：差分进化、模拟退火",
     "Storn & Price (1997) Differential Evolution, J. Global Optim. 11:341",
     "SciPy（BSD-3）、DEAP（LGPL）",
     "自研；全局初值搜索与局部精修两级结构", COMMON,
     "https://link.springer.com/article/10.1023/A:1008202821328"),
    ("优化", "最优实验设计（D-最优 / 贝叶斯 DoE）",
     "Fedorov (1972) Theory of Optimal Experiments；Atkinson & Donev (1992)",
     "PopED（R，GPL）、POPT、Monolix 的 DoE 模块",
     "自研（ANA-13）；采样时点优化结果须可复现（固定随机种子并登记）",
     COMMON, "https://www.sciencedirect.com/book/9780121746500/theory-of-optimal-experiments"),

    # ---------------- PBPK / PBBM ----------------
    ("PBPK", "生理参数库（器官体积、血流、种属外推）",
     "ICRP Publication 89 (2002)；Brown et al. (1997) Toxicol Ind Health 13:1–30",
     "PK-Sim/MoBi（Open Systems Pharmacology，GPL）、Simcyp/GastroPlus（商业）",
     "自研参数库；**来源不明不得入库、缺失禁止默认值替代**（V2.1 ANA-07/MOD-05）",
     COMMON, "https://www.ncbi.nlm.nih.gov/books/NBK584745/table/appb.tab7"),
    ("PBPK", "组织分配系数（Kp）预测",
     "Poulin & Theil (2002) J Pharm Sci；Rodgers & Rowland (2006) J Pharm Sci",
     "PK-Sim、Simcyp（商业）",
     "自研；Kp 方法可切换并登记所用文献", COMMON,
     "https://pubmed.ncbi.nlm.nih.gov/16865681/"),
    ("PBPK", "肝清除：well-stirred / parallel-tube 模型",
     "Rowland, Benet & Graham (1973) J Pharmacokinet Biopharm；Pang & Rowland (1977)",
     "PK-Sim、商业 PBPK 平台",
     "自研；模型选择须在模型定义中显式声明（MOD-05）", COMMON,
     "https://pubmed.ncbi.nlm.nih.gov/427622/"),
    ("PBBM", "溶出-吸收耦合（生物药剂学建模）",
     "Hintz & Johnson (1989) J Pharm Sci；Wang & Flanagan (1999) J Pharm Sci",
     "Open Systems Pharmacology（PK-Sim/MoBi，GPL）；2025 年有基于 OSP 的 PBBM 框架论文",
     "自研；对标 PBBM 的 AUC/Cmax ≤20%（V2.1）",
     VERIFIED, "https://pubmed.ncbi.nlm.nih.gov/40615096/"),

    # ---------------- 贝叶斯 ----------------
    ("贝叶斯", "MCMC：Metropolis–Hastings / Gibbs",
     "Metropolis et al. (1953)；Hastings (1970)；Geman & Geman (1984)；Gelfand & Smith (1990)",
     "Stan（BSD-3）、PyMC（Apache-2.0）、JAGS（GPL）、BUGS",
     "自研 MCMC 内核；Stan/PyMC 仅作对标（后验均值偏差 ≤5%，V2.1）",
     COMMON, "https://projecteuclid.org/journals/annals-of-mathematical-statistics/volume-27/issue-4/Equation-of-State-Calculations-by-Fast-Computing-Machines/10.1214/aoms/1177729694.full"),
    ("贝叶斯", "HMC / NUTS 自适应采样",
     "Duane et al. (1987)；Neal (2011) Handbook of MCMC；Hoffman & Gelman (2014) JMLR 15:1593–1623",
     "Stan（NUTS 实现，BSD-3）、PyMC",
     "自研；NUTS 的自适应轨迹长度与收敛诊断（R̂、ESS）须自实现并验证",
     VERIFIED, "https://jmlr.csail.mit.edu/papers/v15/hoffman14a.html"),

    # ---------------- QSP ----------------
    ("QSP", "大规模 ODE 系统仿真 + 敏感性分析",
     "Sobol' (1993) 全局敏感性；Saltelli et al. (2002) variance-based methods",
     "无统一标准实现；常用 MATLAB/SimBiology（商业）或 Python 自组",
     "自研；1000 次个体模拟并行 ≤30 分钟（V2.1 性能基线）",
     COMMON, "https://www.sciencedirect.com/science/article/abs/pii/S0378475404001810"),
    ("QSP", "个体间变异与虚拟人群",
     "同 NLME 的随机效应框架（Lindstrom & Bates 1990 的 NLME 形式）",
     "R/Python 自组；SimBiology（商业）",
     "自研；与 NLME 共用随机效应与采样内核", COMMON,
     "https://pubmed.ncbi.nlm.nih.gov/2242409/"),

    # ---------------- 组合覆盖域（V2.1 §4.11） ----------------
    ("MBM（组合覆盖）", "纵向标志物建模",
     "由 NLME 的 PK/PD 路径承接，不单列引擎（V2.1 §4.11）",
     "同 NLME 参考实现", "不新建引擎，复用 NLME 估计与诊断内核", VERIFIED,
     "https://pubmed.ncbi.nlm.nih.gov/2242409/"),
    ("CTS（组合覆盖）", "临床试验模拟（蒙特卡洛）",
     "由 NLME/贝叶斯的模拟能力 + 优化算法库的 DoE 承接（V2.1 §4.11）",
     "同 NLME/贝叶斯参考实现", "不新建引擎；模拟须固定随机种子并登记复现三要素", VERIFIED,
     "https://jmlr.csail.mit.edu/papers/v15/hoffman14a.html"),
    ("XMD（组合覆盖）", "暴露-反应与剂量-暴露建模",
     "暴露-反应由 NLME 承接，个体化暴露预测由贝叶斯承接（V2.1 §4.11）",
     "同 NLME/贝叶斯参考实现", "不新建引擎", VERIFIED,
     "https://pubmed.ncbi.nlm.nih.gov/2242409/"),
]

HEADERS = ["引擎/组件", "算法或方法", "原始文献（出处）", "公开参考实现及其依赖",
           "自研判定与依据", "核对状态", "链接"]


def _apply_verification() -> list[tuple]:
    rows = []
    for row in ROWS:
        status, link = row[5], row[6]
        for key, (new_status, new_link) in VERIFICATION_UPDATES.items():
            if row[2].startswith(key):
                status, link = new_status, (new_link or link)
                break
        rows.append((*row[:5], status, link))
    return rows


def main() -> None:
    rows = _apply_verification()
    verified = sum(1 for r in rows if r[5] == VERIFIED)
    unverified = sum(1 for r in rows if r[5] == UNVERIFIED)
    lines = [
        "# 定量药理学工作台 · 算法出处与参考实现依赖",
        "",
        "> 用途有两个：① 写验证报告（QG4/QG5 的基准验证）时，每个算法要有**可引的出处**；",
        "> ② 判断第三方库的边界——参考实现自己依赖什么，决定我们**能对标什么、绝不能依赖什么**。",
        "> 重新生成：`python scripts/techdoc/gen_algorithm_sources.py`",
        "",
        "## 核对状态（三档，不含糊）",
        "",
        f"- **{VERIFIED}**：本轮联网查过并附链接，共 {verified} 条。",
        f"- **{UNVERIFIED}**：本轮联网**也没取到**可直接引用的出处（原文多为俄文期刊、"
        f"商业软件文档或纸本专著）。共 {unverified} 条；写进验证报告前必须找到原文，"
        f"**找不到就如实说找不到，不为凑数编 DOI**。",
        f"- **{COMMON}**：业界通行归属，本轮未取到可直接引用的页面，"
        f"共 {len(rows) - verified - unverified} 条。",
        "",
        "> 提醒：本表的「参考实现及其依赖」用于**选型与风险判断**，不构成引入许可。",
        "> 组件能否引入，一律以 `notes/定量药理学工作台-第三方组件清单.md` 与门禁为准。",
        "",
        "## 逐引擎台账",
        "",
    ]
    current = None
    for row in ROWS:
        if row[0] != current:
            current = row[0]
            lines += ["", f"### {current}", ""]
        lines += [
            f"**算法**：{row[1]}",
            "",
            f"- **原始文献**：{row[2]}",
            f"- **公开参考实现及其依赖**：{row[3]}",
            f"- **自研判定与依据**：{row[4]}",
            f"- **核对状态**：{row[5]}（来源：[链接]({row[6]})）",
            "",
        ]

    lines += [
        "## 结论：这张表说明的边界",
        "",
        "1. **所有引擎算法都自研**，没有一条是「引入某个库即可」。上表里出现名字的商业软件与开源实现，",
        "   角色只有两种：验证时的**对标基准**（NONMEM/nlmixr2/Monolix/Stan/PyMC/SUNDIALS/SciPy），",
        "   或选型时的**反面参照**（商业 PBPK 平台、SimBiology）。",
        "2. **许可风险集中在参考实现侧**：nlmixr2/saemix/PopED/JAGS/PK-Sim 多为 GPL 系，",
        "   连间接依赖都要避免；BSD/MIT/Apache 系（Stan、PyMC、SUNDIALS、SciPy、NLopt）虽宽松，",
        "   但按 V2.1 的定位仍只作对标，不引入运行时。",
        "3. **可以直接用的只有基础设施件**：BLAS/LAPACK（数值内核基线明文允许）、以及数据/服务层的",
        "   PostgreSQL、MinIO、Redis、Kubernetes、FastAPI、React。",
        "4. **待补的文献工作**：上表标「未取到可靠出处」与「通行认知」共 12 条，"
        "要在进入 QG4 基准验证前补齐原文（页码或 DOI）。",
        "   这些多为俄文期刊、纸本专著、商业软件文档——须由 QA 与各引擎负责人按验证方案一并冻结，",
        "   平台不代为「补一个看起来合理的引用」。",
        "",
    ]
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")

    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADERS)
        writer.writerows(ROWS)

    print(f"写 {OUT_MD}")
    print(f"写 {OUT_CSV}")
    print(f"共 {len(rows)} 条；已核对 {verified} 条，未取到出处 {unverified} 条，"
          f"通行认知 {len(rows) - verified - unverified} 条")


if __name__ == "__main__":
    main()
