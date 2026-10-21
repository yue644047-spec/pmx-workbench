# -*- coding: utf-8 -*-
"""初始化基线：把 P1 开工所必需的最小治理数据装进去。

装什么（依据技术方案 5.1/5.2/5.4）：
  * 两个账号：系统管理员（发起）+ 合规负责人（复核矩阵，保证四眼成立，编制≠复核）；
  * 权限矩阵 v1：只登记 P1 首批能力，其余能力**故意不登记**——白名单原则下会返回
    GOV.MATRIX_NOT_COVERED，这是预期行为，不是缺配置；
  * 矩阵走「起草 → 复核 → 生效」，起草人与复核人不同人。

用法：
    python -m pmx.bootstrap            # 用 PMX_DB_URL 指定的库（默认 DEV SQLite）
"""

from __future__ import annotations

from sqlalchemy import select

from .db import create_all, get_engine, session_scope
from .gov.models import PermissionEntry, User
from .gov.service import GovernanceService

ADMIN = "admin"
COMPLIANCE = "compliance.officer"

# P1 首批能力：能建账号、能授权、能查审计、能建项目
BASELINE_CAPABILITIES: tuple[tuple[str, str], ...] = (
    ("gov.user.create", "系统管理员"),
    # 用户名单与权限矩阵：能看名单的人少，改矩阵更要四眼（起草 / 复核 / 生效各一个能力位）
    ("gov.user.read", "系统管理员"),
    ("gov.user.read", "审计员"),
    ("gov.matrix.write", "系统管理员"),
    ("gov.matrix.review", "系统管理员"),
    ("gov.matrix.review", "审阅人"),
    ("gov.matrix.publish", "系统管理员"),
    ("gov.matrix.publish", "审阅人"),
    ("gov.role.grant", "系统管理员"),
    ("gov.audit.read", "系统管理员"),
    ("gov.audit.read", "审计员"),
    # 质量门与签署的读取权：审阅/批准/负责/审计需要看，只读访客按最小必要也给
    ("gov.gate.read", "系统管理员"),
    ("gov.gate.read", "项目负责人"),
    ("gov.gate.read", "审阅人"),
    ("gov.gate.read", "批准人"),
    ("gov.gate.read", "审计员"),
    ("gov.gate.read", "只读访客"),
    ("gov.gate.read", "建模科学家"),
    ("gov.gate.read", "数据管理员"),
    ("prj.project.create", "系统管理员"),
    ("prj.project.create", "项目负责人"),
    # 项目成员 / 配额 / 归档：看与改分开。项目负责人能管自己项目，
    # 审阅人只需要看（成员与状态是评审上下文的一部分）
    ("prj.project.read", "系统管理员"),
    ("prj.project.read", "项目负责人"),
    ("prj.project.read", "审阅人"),
    ("prj.project.manage", "系统管理员"),
    ("prj.project.manage", "项目负责人"),
    # 数据链（S1）：导入 → 质检 → 登记 → 锁库
    ("ext.import", "系统管理员"),
    ("ext.import", "数据管理员"),
    ("ext.qc.run", "系统管理员"),
    ("ext.qc.run", "数据管理员"),
    ("dat.dataset.register", "系统管理员"),
    ("dat.dataset.register", "数据管理员"),
    ("dat.dataset.read", "系统管理员"),
    ("dat.dataset.read", "数据管理员"),
    ("dat.dataset.read", "建模科学家"),
    ("dat.dataset.lock", "系统管理员"),
    ("dat.dataset.lock", "数据管理员"),
    # 逐人签署：项目负责人也必须能签自己那一步（11.200 要求每个签名人各自认证）
    ("dat.dataset.sign", "系统管理员"),
    ("dat.dataset.sign", "数据管理员"),
    ("dat.dataset.sign", "项目负责人"),
    ("ext.scan.submit", "系统管理员"),
    ("ext.scan.submit", "数据管理员"),
    ("ext.scan.review", "系统管理员"),
    ("ext.scan.review", "数据管理员"),
    ("ext.ner.extract", "系统管理员"),
    ("ext.ner.extract", "建模科学家"),
    # 导入映射（EXT-04）：起草 → 复核 → 生效，三道各一个能力位，
    # 这样「谁能改映射」和「谁能让它生效」可以分给不同的人，四眼才落得下来
    ("ext.mapping.write", "系统管理员"),
    ("ext.mapping.write", "数据管理员"),
    ("ext.mapping.review", "系统管理员"),
    ("ext.mapping.review", "审阅人"),
    ("ext.mapping.publish", "系统管理员"),
    ("ext.mapping.publish", "数据管理员"),
    ("mod.model.write", "系统管理员"),
    ("mod.model.write", "建模科学家"),
    ("mod.model.review", "系统管理员"),
    ("mod.model.review", "审阅人"),
    ("mod.param.write", "系统管理员"),
    ("mod.param.write", "建模科学家"),
    ("mod.param.read", "系统管理员"),
    ("mod.param.read", "建模科学家"),
    ("run.task.schedule", "系统管理员"),
    ("run.task.schedule", "项目负责人"),
    ("dat.dataset.admin", "系统管理员"),
    ("dat.dataset.admin", "系统管理员"),
    ("dat.dataset.export", "系统管理员"),
    ("dat.dataset.export", "数据管理员"),
    ("dat.lineage.read", "系统管理员"),
    ("dat.lineage.read", "建模科学家"),
    ("dat.lineage.read", "审计员"),
    # 运行与分析（S1）：引擎注册与验证、任务提交、探索与 NCA
    # 注意：core/QA 是智能体（开发分工），不是系统角色——角色只能是 V2.1 5.1.1 的八类
    ("run.engine.register", "系统管理员"),
    ("run.engine.verify", "系统管理员"),
    ("run.engine.verify", "批准人"),
    ("run.task.submit", "系统管理员"),
    ("run.task.submit", "建模科学家"),
    # 队列执行是系统动作，只给管理员：它会让任务真正开始算并写结果
    ("run.task.execute", "系统管理员"),
    ("run.task.read", "系统管理员"),
    ("run.task.read", "建模科学家"),
    ("ana.explore", "系统管理员"),
    ("ana.explore", "建模科学家"),
    ("ana.nca.run", "系统管理员"),
    ("ana.nca.run", "建模科学家"),
    ("ana.review.release", "系统管理员"),
    ("ana.review.release", "审阅人"),
    ("ana.review.plan", "系统管理员"),
    ("ana.review.plan", "建模科学家"),
    ("ana.review.submit", "系统管理员"),
    ("ana.review.submit", "建模科学家"),
    ("ana.review.read", "系统管理员"),
    ("ana.review.read", "建模科学家"),
    ("ana.review.read", "审阅人"),
    # 报告链（S1 收口）：成文 → 审批 → 归档
    ("rep.report.generate", "系统管理员"),
    ("rep.report.generate", "建模科学家"),
    ("rep.report.read", "系统管理员"),
    ("rep.report.read", "审阅人"),
    ("rep.report.approve", "系统管理员"),
    # 复核签署与批准分开：复核人只管“内容对不对”，批准人只管“放不放行”
    ("rep.report.review", "系统管理员"),
    ("rep.report.review", "审阅人"),
    # 批准权必须伴随阅读权：看不到内容就批准，等于盲签
    ("rep.report.read", "批准人"),
    ("rep.report.approve", "批准人"),
    ("rep.report.archive", "系统管理员"),
    ("rep.report.archive", "数据管理员"),
    # 报告模板（REP-01）：起草与复核分开，复核通过后才能生效；
    # 模板决定报告长什么样，所以不跟「能写报告」共用一个能力位
    ("rep.template.write", "系统管理员"),
    ("rep.template.write", "建模科学家"),
    ("rep.template.review", "系统管理员"),
    ("rep.template.review", "审阅人"),
    ("rep.template.publish", "系统管理员"),
    ("rep.template.publish", "审阅人"),
    # 注册申报（S2 收口）：ADaM 构建与申报包
    # 只给「建模科学家」和「系统管理员」构建权：申报包一旦流出，内容就代表公司口径
    ("reg.package.build", "系统管理员"),
    ("reg.package.build", "建模科学家"),
    ("reg.package.read", "系统管理员"),
    ("reg.package.read", "审阅人"),
    ("reg.package.read", "批准人"),
    ("reg.package.read", "数据管理员"),
)


def _baseline_entries() -> set[tuple[str, str, str]]:
    """基线能力位（去重后是 (角色, 能力, allow) 三元组）。"""
    return {(role, capability, "allow") for capability, role in BASELINE_CAPABILITIES}


def _upgrade_matrix(gov: GovernanceService, session, created: dict[str, object]) -> None:
    """把基线里新增的能力位补进已生效矩阵；已有条目一条不动。

    为什么需要这一步：矩阵是**全集**且只在「没有生效版本」时才初始化，
    所以代码里新增能力位后，老库不会自动拿到——界面会显示「权限矩阵未覆盖」。
    这里只在确实缺少基线条目时才走一次「起草 → 复核 → 生效」，
    并且是**合并**而不是替换，避免把机构自己改过的权限集冲掉。
    """
    active = gov.active_matrix()
    if active is None:
        version = gov.draft_matrix(author=ADMIN, entries=sorted(_baseline_entries()))
        gov.review_matrix(version=version.version, reviewer=COMPLIANCE)
        gov.publish_matrix(version=version.version, actor=COMPLIANCE)
        created["matrix_version"] = version.version
        return
    current = {(row.role, row.capability, row.effect) for row in session.execute(
        select(PermissionEntry).where(PermissionEntry.version == active.version)).scalars()}
    missing = sorted(_baseline_entries() - current)
    if not missing:
        return
    version = gov.draft_matrix(author=ADMIN, entries=sorted(current | set(missing)))
    gov.review_matrix(version=version.version, reviewer=COMPLIANCE)
    gov.publish_matrix(version=version.version, actor=COMPLIANCE)
    created["matrix_upgraded_to"] = version.version
    created["matrix_added"] = [f"{role}:{capability}" for role, capability, _ in missing]


def seed(session, *, seed_engines: bool = False) -> dict[str, object]:
    gov = GovernanceService(session)
    created: dict[str, object] = {}
    for user_id, dept in ((ADMIN, "平台研发"), (COMPLIANCE, "质量与合规")):
        if session.get(User, user_id) is None:
            gov.create_user(user_id=user_id, display_name=user_id, department=dept,
                            qualified=True, actor="bootstrap")
            created[user_id] = "created"
    gov.grant_role(user_id=ADMIN, role="系统管理员", actor="bootstrap")
    gov.grant_role(user_id=COMPLIANCE, role="审阅人", actor="bootstrap")
    _upgrade_matrix(gov, session, created)
    if seed_engines:
        _register_engines(session, created)
    return created


def _register_engines(session, created: dict[str, object]) -> None:
    """把内置引擎登记进引擎表并标为已验证。

    为什么放在启动里：引擎表为空时，界面上「提交运行」一律报「引擎不存在」，
    整条链路是断的。验证报告指向真实存在的内置基准测试；**外部对标仍未做**，
    这一句必须写进报告字段，不能让人误以为已经通过外部验证。
    """
    from sqlalchemy import select

    from .engine.registry import default_registry
    from .run.models import Engine
    from .run.service import RunService

    existing = {row.ref for row in session.execute(select(Engine)).scalars()}
    # 引擎注册表用小写代码，运行域的既有约定是大写（NCA/NLME/...）：固定映射一次
    run_engine_code = {"nca": "NCA", "nlme": "NLME", "pbpk": "PBPK", "pbbm": "PBBM",
                       "bayes": "BAYES", "qsp": "QSP", "optimize": "OPT", "model": "MODEL"}
    run = RunService(session)
    for manifest in default_registry().list():
        code, version = manifest.ref.split("@", 1)
        code = run_engine_code.get(code, code.upper())
        if f"{code}@{version}" in existing:
            continue
        run.register_engine(engine_code=code, version=version,
                            capability=dict(manifest.capability),
                            io_contract=dict(manifest.io_contract),
                            resource_profile={"cpu": 1, "note": "内置适配器，单进程执行"},
                            actor="bootstrap")
        run.verify_engine(
            engine_code=code, version=version, actor="bootstrap",
            report_ref=("内置基准：tests/test_engine_*.py、tests/test_nca_kernel.py、"
                        "tests/test_nlme_kernel.py；尚无外部参考实现对标"))
        created[f"{code}@{version}"] = "registered"


def main() -> None:  # pragma: no cover - 脚本入口
    engine = get_engine()
    create_all(engine)
    with session_scope(engine) as session:
        result = seed(session, seed_engines=True)
    print(f"基线装载完成：{result}")


if __name__ == "__main__":  # pragma: no cover
    main()
