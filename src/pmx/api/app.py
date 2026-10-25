# -*- coding: utf-8 -*-
"""应用服务层 HTTP 入口（API-01 网关契约 / API-02 接口分组 / API-03 认证授权与限流）。

网关口径（API-01 验收）：统一响应结构、统一错误模型（RFC 9457 `application/problem+json`）、
trace_id 贯通；本模块是**应用服务侧**的实现，生产部署时前面还有自研网关（OpenResty 扩展）
负责限流与鉴权插件；服务默认只信任网关注入的 `X-Trace-Id`（PMX_TRUST_GATEWAY_ONLY=1）。

接口分组按十域组织（API-02）：本文件先落地 治理（gov）与 项目（prj）两域，
其余域按同一分组前缀扩展（`/api/v1/<域>/...`），未登记在接口清单的端点不得对外发布。
"""

from __future__ import annotations

import os
import time
import uuid
from collections import defaultdict, deque
from typing import Any

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from ..audit import AuditTrail, flush_pending, read_events, verify_chain
from ..config import get_settings
from ..db import create_all, get_engine, session_scope
from ..ana.review import ReviewService
from ..ai.client import gateway_from_env
from ..ai.gateway import AiGateway
from ..ana.service import AnalysisService
from ..dat.service import DatasetService
from . import copy as console_copy
from .metrics import HttpMetrics, route_template
from ..errors import (AuthDenied, BusinessRule, EndpointNotRegistered, PlatformError,
                      RateLimited, Unauthenticated)
from ..errors import AuthDenied as Unauthorized
from ..dat.export import ExportService
from ..dat.lineage import LineageService
from ..dat.preview import PreviewService
from ..ext.ner import NerExtractor
from ..ext.scan import ExtractionService, PaddleOcrRecognizer
from ..ext.service import ImportService
from ..mod.library import ParameterLibrary
from ..mod.service import ModelService
from ..run.checkpoint import CheckpointService
from ..run.scheduler import Scheduler
from sqlalchemy import select
from ..dat.models import DatasetVersion
from ..rep.service import ReportService
from ..run.service import RunService
from ..storage import default_store
from ..gov.models import SYSTEM_ROLES, User
from ..gov.service import GovernanceService, describe_roles
from ..prj.service import ProjectService

API_VERSION = "v1"


class RateLimiter:
    """按调用方 + 服务维度的滑动窗口限流（API-03）。

    DEV 用进程内计数；生产把计数落 Redis（技术方案 3.3.3），阈值按服务配置
    （具体数值属部署期标定值，见技术方案 9.1）。
    """

    def __init__(self, limit_per_minute: int | None = None) -> None:
        self.limit = limit_per_minute or int(os.getenv("PMX_RATE_LIMIT_PER_MIN", "600"))
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        window = self.hits[key]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.limit:
            raise RateLimited("请求过于频繁，请稍后重试")
        window.append(now)


    def check(self, key: str) -> None:
        now = time.monotonic()
        window = self.hits[key]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.limit:
            raise RateLimited('请求过于频繁，请稍后重试')
        window.append(now)


def _trace_id(request: Request) -> str:
    """trace_id 来源：只有「信任网关」时才采信外部头，否则自己生成。

    早先写成 `(trust_gateway or True)`，开关永远为真，谁都能往日志里塞假 trace（P0-2）。
    """
    settings = get_settings()
    header = request.headers.get(settings.trace_header)
    if header and settings.trust_gateway_only:
        return header
    return uuid.uuid4().hex

def _audit_row(event) -> dict[str, Any]:
    """审计事件对外的形状（界面与导出口径一致，避免两边字段各说各话）。"""
    return {'seq': event.seq,
            'occurred_at': event.occurred_at_iso or event.occurred_at.isoformat(),
            'actor_id': event.actor_id, 'action': event.action,
            'object_type': event.object_type, 'object_id': event.object_id,
            'outcome': event.outcome, 'reason': event.reason,
            'trace_id': event.trace_id, 'chain_hash': event.chain_hash}


def create_app() -> FastAPI:
    app = FastAPI(title="PMX Workbench API", version="0.1.0",
                  description="定量药理学工作台 · 应用服务层（十域分组，接口定义即平台契约）")
    limiter = RateLimiter()
    metrics = HttpMetrics()

    @app.middleware("http")
    async def trace_and_rate(request: Request, call_next):
        request.state.trace_id = _trace_id(request)
        started = time.perf_counter()
        try:
            limiter.check(f"{request.client.host if request.client else 'local'}:{request.url.path}")
        except PlatformError as exc:
            exc.trace_id = request.state.trace_id
            return JSONResponse(status_code=exc.status, content=exc.to_problem(),
                                media_type="application/problem+json")
        response = await call_next(request)
        response.headers["X-Trace-Id"] = request.state.trace_id
        metrics.observe(request.method, route_template(request), response.status_code,
                        time.perf_counter() - started)
        return response

    @app.exception_handler(PlatformError)
    async def platform_error_handler(request: Request, exc: PlatformError):
        # 请求收尾：业务事务此时已回滚/关闭，把暂存的拒绝类审计补写进库
        # （DEV 的 SQLite 单写者限制下会走到暂存，PostgreSQL 上通常无待写项）
        flush_pending()
        exc.trace_id = getattr(request.state, "trace_id", "")
        exc.instance = str(request.url.path)
        return JSONResponse(status_code=exc.status, content=exc.to_problem(),
                            media_type="application/problem+json")

    @app.on_event("startup")
    def _startup() -> None:  # pragma: no cover - 启动钩子
        create_all(get_engine())

    # ---------------- 依赖 ----------------

    def session_dep():
        with session_scope() as session:
            yield session

    class Principal:
        def __init__(self, user_id: str, trace_id: str) -> None:
            self.user_id = user_id
            self.trace_id = trace_id

    def principal(request: Request, x_user_id: str | None = Header(default=None),
                  authorization: str | None = Header(default=None),
                  session=Depends(session_dep)) -> Principal:
        """凭据校验：缺失或无效一律 401；「有凭据但无权限」才是 403（API-01 验收①）。"""
        from ..gov.auth import STORE

        user_id = ""
        if authorization and authorization.lower().startswith("bearer "):
            try:
                token = STORE.verify(authorization.split(" ", 1)[1].strip())
            except PermissionError as exc:
                raise Unauthenticated(str(exc)) from exc
            user_id = token.user_id
            request.state.auth_source = token.source
            if getattr(token, "scope", "full") != "full":
                allowed = {f"/api/{API_VERSION}/auth/password",
                           f"/api/{API_VERSION}/auth/me",
                           f"/api/{API_VERSION}/auth/logout"}
                if request.url.path not in allowed:
                    raise Unauthorized("必须先修改初始口令后才能继续")
        elif x_user_id and get_settings().allow_dev_identity:
            # DEV 身份注入：仅开发/测试使用，trace 里标明来源便于审计区分
            user_id = x_user_id
            request.state.auth_source = "header-dev"
        elif x_user_id:
            # VAL/PROD 一律不认自报身份：这个头能伪造成任何账号（P0-2）
            raise Unauthenticated("当前环境不接受 X-User-Id，请使用 Bearer 令牌")
        else:
            raise Unauthenticated("缺少认证凭据")
        user = session.get(User, user_id)
        if user is None or not user.active:
            raise Unauthenticated("凭据无效或账号已停用")
        return Principal(user_id, getattr(request.state, "trace_id", ""))

    def require_project_member(gov, *, user_id: str, project_id: str, trace_id: str) -> None:
        """列表类接口的 fail-closed 闸门：调用方必须在该项目有角色（或持全局角色）。

        没有这个检查，非成员查别的项目会拿到 200 + 空列表——今天不泄露数据，
        但「查不到」与「无权」混在一起，界面上分不清，审计时也说不清。
        """
        roles = gov.effective_roles(user_id, project_id)
        if not roles:
            raise Unauthorized("无权访问该项目")

    # ---------------- 治理域 /api/v1/gov ----------------

    @app.get(f"/api/{API_VERSION}/gov/roles")
    def list_roles(p: Principal = Depends(principal)):
        return {"data": describe_roles(), "meta": {"system_roles": list(SYSTEM_ROLES)}}

    @app.post(f"/api/{API_VERSION}/gov/users", status_code=201)
    def create_user(body: dict[str, Any], session=Depends(session_dep),
                    p: Principal = Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability="gov.user.create", trace_id=p.trace_id)
        user = gov.create_user(user_id=body["user_id"], display_name=body.get("display_name", ""),
                               department=body.get("department", ""),
                               qualified=bool(body.get("qualified", False)), actor=p.user_id)
        password = str(body.get("password") or "")
        if password:
            from ..gov.passwords import PasswordService
            # 管理员设的初始口令必须首登修改
            PasswordService(session).set_password(user_id=user.id, password=password,
                                                  actor=p.user_id, must_change=True,
                                                  trace_id=p.trace_id)
        return {"data": {"user_id": user.id, "active": user.active,
                         "must_change_password": bool(password)}}

    @app.post(f"/api/{API_VERSION}/gov/users/{{user_id}}/password")
    def reset_password(user_id: str, body: dict[str, Any], session=Depends(session_dep),
                       p: Principal = Depends(principal)):
        '''管理员重置口令：强制对方下次登录先改口令。返回体不含口令与哈希。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability="gov.user.create", trace_id=p.trace_id)
        from ..gov.passwords import PasswordService
        PasswordService(session).set_password(
            user_id=user_id, password=str(body.get("password") or ""), actor=p.user_id,
            must_change=True, trace_id=p.trace_id)
        return {"data": {"user_id": user_id, "must_change_password": True}}

    @app.post(f"/api/{API_VERSION}/gov/users/{{user_id}}/totp/reset")
    def reset_totp(user_id: str, session=Depends(session_dep),
                   p: Principal = Depends(principal)):
        '''管理员重置二次认证：清除密钥，用户需重新绑定。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability="gov.user.create", trace_id=p.trace_id)
        from ..gov.second_factor import SecondFactorService
        SecondFactorService(session).reset(user_id=user_id, actor=p.user_id,
                                           trace_id=p.trace_id)
        return {"data": {"user_id": user_id, "totp_enabled": False}}

    @app.post(f"/api/{API_VERSION}/gov/users/{{user_id}}/roles", status_code=201)
    def grant_role(user_id: str, body: dict[str, Any], session=Depends(session_dep),
                   p: Principal = Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability="gov.role.grant", trace_id=p.trace_id)
        link = gov.grant_role(user_id=user_id, role=body["role"], actor=p.user_id,
                              scope=body.get("scope", "global"),
                              project_id=body.get("project_id", ""))
        return {"data": {"user_id": user_id, "role": link.role, "scope": link.scope}}

    @app.post(f'/api/{API_VERSION}/gov/users/{{user_id}}/disable')
    def disable_user(user_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        GovernanceService(session).disable_user(user_id=user_id, actor=p.user_id)
        return {'data': {'user_id': user_id, 'active': False}}

    @app.get(f'/api/{API_VERSION}/gov/users')
    def list_users(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''用户与角色一览：给「谁在这个平台上、各是什么角色」一个入口。

        以前加人、分配角色只能直接调接口，界面里看不到名单——
        合规检查第一件事就是问「现在谁能干什么」。
        '''
        from sqlalchemy import select as sa_select
        from ..gov.models import User, UserRole
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.user.read', trace_id=p.trace_id)
        roles: dict[str, list[dict]] = {}
        for link in session.execute(sa_select(UserRole)).scalars():
            if link.revoked_at is not None:
                continue                       # 回收是软删：只列还在生效的绑定
            roles.setdefault(link.user_id, []).append(
                {'role': link.role, 'scope': link.scope, 'project_id': link.project_id})
        users = session.execute(sa_select(User).order_by(User.id)).scalars()
        return {'data': [{'user_id': user.id, 'display_name': user.display_name,
                          'department': user.department, 'active': user.active,
                          'qualified': user.qualified, 'roles': roles.get(user.id, [])}
                         for user in users],
                'meta': {'count': len(roles), 'system_roles': list(SYSTEM_ROLES)}}

    @app.delete(f'/api/{API_VERSION}/gov/users/{{user_id}}/roles')
    def revoke_role(user_id: str, role: str=Query(...), project_id: str=Query(default=''),
                    session=Depends(session_dep), p: Principal=Depends(principal)):
        '''撤销角色。与授予共用 `gov.role.grant` 能力位——能发就得能收。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.role.grant', trace_id=p.trace_id)
        try:
            gov.revoke_role(user_id=user_id, role=role, actor=p.user_id, project_id=project_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'user_id': user_id, 'role': role, 'revoked': True}}

    # 权限矩阵的状态机在领域层是英文常量；界面要中文，翻译只放在这一处
    _MATRIX_STATUS_TEXT = {'draft': '草稿', 'reviewed': '已复核', 'approved': '已定稿'}

    @app.get(f'/api/{API_VERSION}/gov/matrix')
    def list_matrix(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''权限矩阵的版本与状态：改权限要走「起草 → 复核 → 生效」，这里能看见每一步。'''
        from sqlalchemy import select as sa_select
        from ..gov.models import MatrixVersion, PermissionEntry
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.matrix.write', trace_id=p.trace_id)
        versions = list(session.execute(
            sa_select(MatrixVersion).order_by(MatrixVersion.version.desc())).scalars())
        active = gov.active_matrix()
        entries = []
        if active is not None:
            entries = [{'role': row.role, 'capability': row.capability, 'effect': row.effect}
                       for row in session.execute(
                           sa_select(PermissionEntry).where(
                               PermissionEntry.version == active.version)).scalars()]
        return {'data': [{'version': row.version, 'status': row.status, 'status_text': _MATRIX_STATUS_TEXT.get(row.status, row.status),
                          'author': row.author_id, 'reviewer': row.reviewer_id,
                          'published_at': row.published_at.isoformat() if row.published_at else ''}
                         for row in versions],
                'meta': {'active': active.version if active else None,
                         'active_entries': entries}}

    @app.post(f'/api/{API_VERSION}/gov/matrix', status_code=201)
    def draft_matrix(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''起草权限矩阵版本。entries 每条是 {role, capability, effect}。'''
        from ..gov.models import SYSTEM_ROLES as _ROLES
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.matrix.write', trace_id=p.trace_id)
        raw = body.get('entries', [])
        if not raw:
            raise BusinessRule('矩阵不能为空：至少一条 {role, capability, effect}')
        entries: list[tuple[str, str, str]] = []
        for item in raw:
            role = str(item.get('role', '')).strip()
            capability = str(item.get('capability', '')).strip()
            effect = str(item.get('effect', 'allow')).strip()
            if not role or not capability:
                raise BusinessRule('每条权限项都要有 role 与 capability')
            if role not in _ROLES:
                raise BusinessRule(f'未知角色：{role}（只接受八类系统角色）')
            if effect not in ('allow', 'deny'):
                raise BusinessRule(f'effect 只能是 allow/deny：{effect}')
            entries.append((role, capability, effect))
        try:
            version = gov.draft_matrix(author=p.user_id, entries=entries)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'version': version.version, 'status': version.status, 'status_text': _MATRIX_STATUS_TEXT.get(version.status, version.status)}}

    @app.post(f'/api/{API_VERSION}/gov/matrix/{{version}}/review')
    def review_matrix(version: int, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''复核矩阵：起草人不得复核自己起草的版本（四眼）。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.matrix.review', trace_id=p.trace_id)
        try:
            row = gov.review_matrix(version=version, reviewer=p.user_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'version': row.version, 'status': row.status, 'status_text': _MATRIX_STATUS_TEXT.get(row.status, row.status)}}

    @app.post(f'/api/{API_VERSION}/gov/matrix/{{version}}/publish')
    def publish_matrix(version: int, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''生效：未经复核的版本一律拒绝（GOV-02 验收③）。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.matrix.publish', trace_id=p.trace_id)
        try:
            row = gov.publish_matrix(version=version, actor=p.user_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'version': row.version, 'status': row.status, 'status_text': _MATRIX_STATUS_TEXT.get(row.status, row.status)}}

    @app.post(f'/api/{API_VERSION}/gov/session/refresh')
    def refresh(session=Depends(session_dep), p: Principal=Depends(principal)):
        return {'data': GovernanceService(session).refresh_token(user_id=p.user_id)}

    @app.get(f'/api/{API_VERSION}/gov/audit')
    def audit_log(object_type: str | None=Query(default=None), object_id: str | None=Query(default=None),
                  actor_id: str | None=Query(default=None), action: str | None=Query(default=None),
                  since: str | None=Query(default=None), until: str | None=Query(default=None),
                  limit: int=Query(default=100, le=500), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''审计检索：按对象 / 操作人 / 动作 / 时间筛，并返回哈希链校验结果。

        合规第一问是「谁在什么时候改了哪个对象」，所以回答它的接口必须能筛，
        而且必须把**链是否完整**一起返回——只给一份列表，看不出它有没有被改过。
        '''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.audit.read', trace_id=p.trace_id)
        try:
            events = read_events(session, object_type=object_type, object_id=object_id,
                                 actor_id=actor_id, action=action, since=since, until=until,
                                 limit=limit)
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        AuditTrail(session).record(actor_id=p.user_id, action='read', object_type='audit_trail', object_id=object_id or object_type or '*', trace_id=p.trace_id)
        ok, broken = verify_chain(session)
        return {'data': [_audit_row(e) for e in events],
                'meta': {'chain_ok': ok, 'broken_seq': broken, 'count': len(events),
                         'filters': {'object_type': object_type or '', 'object_id': object_id or '',
                                     'actor_id': actor_id or '', 'action': action or '',
                                     'since': since or '', 'until': until or ''}}}

    @app.get(f'/api/{API_VERSION}/gov/audit/export')
    def audit_export(object_type: str | None=Query(default=None), object_id: str | None=Query(default=None),
                     actor_id: str | None=Query(default=None), action: str | None=Query(default=None),
                     since: str | None=Query(default=None), until: str | None=Query(default=None),
                     limit: int=Query(default=500, le=5000), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''导出审计记录（CSV）。导出本身也留痕——谁把审计导走了，同样是审计问题。'''

        import csv
        import io as _io
        from fastapi import Response
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.audit.read', trace_id=p.trace_id)
        try:
            events = read_events(session, object_type=object_type, object_id=object_id,
                                 actor_id=actor_id, action=action, since=since, until=until,
                                 limit=limit)
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        AuditTrail(session).record(actor_id=p.user_id, action='export', object_type='audit_trail',
                                   object_id=object_id or object_type or '*', trace_id=p.trace_id,
                                   after={'count': len(events), 'format': 'csv'})
        ok, broken = verify_chain(session)
        buffer = _io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=['seq', 'occurred_at', 'actor_id', 'action',
                                                    'object_type', 'object_id', 'outcome',
                                                    'reason', 'trace_id', 'chain_hash'],
                                lineterminator='\n')
        writer.writeheader()
        for event in events:
            row = _audit_row(event)
            writer.writerow({key: row.get(key, '') for key in writer.fieldnames})
        # 带 BOM：Excel 直接双击打开不会是乱码；内容仍是标准 CSV
        payload = '\ufeff' + buffer.getvalue()
        headers = {'X-Audit-Chain-Ok': 'true' if ok else 'false'}
        if broken is not None:
            headers['X-Audit-Broken-Seq'] = str(broken)
        return Response(content=payload, media_type='text/csv; charset=utf-8',
                        headers={**headers, 'Content-Disposition':
                                 'attachment; filename="audit-trail.csv"'})


    @app.post(f'/api/{API_VERSION}/gov/audit/checks')
    def run_audit_check(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''执行一次审计链例行校验并留痕。

        与 `GET /gov/audit` 的区别：那个接口只是「顺手算一下当前链」，不留检查记录；
        这里是一次**可追溯的例行检查**——谁查的、何时查的、查了多少条、结果如何。
        '''
        from ..gov.audit_check import run_check
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.audit.read', trace_id=p.trace_id)
        return {'data': run_check(session, actor=p.user_id, trace_id=p.trace_id)}

    @app.get(f'/api/{API_VERSION}/gov/audit/checks')
    def list_audit_checks(limit: int=Query(default=20, le=100),
                          session=Depends(session_dep), p: Principal=Depends(principal)):
        '''历史校验记录（时间倒序）。这个 GET 不触发校验，避免刷页面就多一条记录。'''
        from ..gov.audit_check import recent_checks
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.audit.read', trace_id=p.trace_id)
        rows = recent_checks(session, limit=limit)
        return {'data': rows,
                'meta': {'count': len(rows), 'latest': rows[0] if rows else None}}

    @app.post(f'/api/{API_VERSION}/prj/projects', status_code=201)
    def create_project(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        prj = ProjectService(session)
        project = prj.create_project(body, actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'project_id': project.id, 'code': project.code, 'qg0_state': project.qg0_state, 'state': project.state}}

    @app.get(f'/api/{API_VERSION}/prj/projects')
    def list_projects(session=Depends(session_dep), p: Principal=Depends(principal)):
        return {'data': [{'project_id': x.id, 'code': x.code, 'name': x.name, 'qg0_state': x.qg0_state, 'state': x.state} for x in ProjectService(session).list_projects()]}

    @app.post(f'/api/{API_VERSION}/prj/projects/{{project_id}}/qg0/approve')
    def approve_qg0(project_id: str, body: dict[str, Any] | None=None, session=Depends(session_dep), p: Principal=Depends(principal)):
        project = ProjectService(session).approve_qg0(project_id=project_id, approver=p.user_id, comment=(body or {}).get('comment', ''), trace_id=p.trace_id)
        return {'data': {'project_id': project.id, 'qg0_state': project.qg0_state}}

    @app.get(f'/api/{API_VERSION}/prj/projects/{{project_id}}/admin')
    def project_admin(project_id: str, session=Depends(session_dep),
                      p: Principal = Depends(principal)):
        '''项目成员、配额与状态：一屏需要的全部事实。

        读走 `prj.project.read`，写走 `prj.project.manage`——「能看成员」和「能换人」
        不该是同一个能力。候选成员只返回仍在岗的账号，停用的人不能再被分配角色。
        '''
        from sqlalchemy import select as sa_select
        from ..prj.models import STATE_TRANSITIONS
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='prj.project.read',
                  project_id=project_id, trace_id=p.trace_id)
        prj = ProjectService(session)
        project = prj.get(project_id)
        members = []
        for item in prj.members(project_id):
            user = session.get(User, item['user_id'])
            members.append({**item, 'display_name': (user.display_name if user else ''),
                            'active': bool(user.active) if user else False})
        candidates = [{'user_id': user.id, 'display_name': user.display_name,
                       'department': user.department}
                      for user in session.execute(
                          sa_select(User).where(User.active.is_(True)).order_by(User.id)).scalars()]
        return {'data': {
            'project_id': project.id, 'code': project.code, 'name': project.name,
            'indication': project.indication, 'region': project.region,
            'data_class': project.data_class, 'owner_id': project.owner_id,
            'compliance_owner_id': project.compliance_owner_id,
            'qg0_state': project.qg0_state, 'state': project.state,
            'read_only': project.read_only,
            'archived_at': project.archived_at.isoformat() if project.archived_at else '',
            'quota': Scheduler(session).quota_of(project_id),
            'members': members,
            'allowed_transitions': list(STATE_TRANSITIONS.get(project.state, ())),
            'can_manage': gov.is_allowed(user_id=p.user_id, capability='prj.project.manage',
                                         project_id=project_id),
        }, 'meta': {'candidates': candidates, 'system_roles': list(SYSTEM_ROLES)}}

    @app.post(f'/api/{API_VERSION}/prj/projects/{{project_id}}/members', status_code=201)
    def add_member(project_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='prj.project.manage',
                  project_id=project_id, trace_id=p.trace_id)
        try:
            member = ProjectService(session).add_member(project_id=project_id, user_id=body['user_id'], role=body['role'], actor=p.user_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'project_id': project_id, 'user_id': member['user_id'], 'role': member['role']}}

    @app.delete(f'/api/{API_VERSION}/prj/projects/{{project_id}}/members')
    def remove_member(project_id: str, user_id: str=Query(...), role: str=Query(...),
                      session=Depends(session_dep), p: Principal=Depends(principal)):
        '''撤销项目成员：与授予共用 `prj.project.manage`——能发就得能收。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='prj.project.manage',
                  project_id=project_id, trace_id=p.trace_id)
        try:
            ProjectService(session).revoke_member(project_id=project_id, user_id=user_id,
                                                  role=role, actor=p.user_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'project_id': project_id, 'user_id': user_id, 'role': role,
                         'revoked': True}}

    @app.post(f'/api/{API_VERSION}/prj/projects/{{project_id}}/transition')
    def transition_project(project_id: str, body: dict[str, Any],
                           session=Depends(session_dep), p: Principal=Depends(principal)):
        '''项目状态流转（PRJ-03）。归档必须写原因：归档后只读，且不能直接解冻。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='prj.project.manage',
                  project_id=project_id, trace_id=p.trace_id)
        try:
            project = ProjectService(session).transition(
                project_id=project_id, target=str(body.get('target', '')),
                actor=p.user_id, reason=str(body.get('reason', '')))
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'project_id': project.id, 'state': project.state}}

    @app.post(f'/api/{API_VERSION}/prj/projects/{{project_id}}/datasets', status_code=201)
    def create_dataset(project_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''数据集登记的准入闸门：未过 QG0 的项目一律 403（PRJ-01 验收②）。

        真正的数据集登记由数据域（EXT/DAT）实现，本端点先落准入判定，
        避免下游域各自重复实现这道门。
        '''

        project = ProjectService(session).assert_can_create_controlled_entity(project_id=project_id, actor=p.user_id, kind='数据集', trace_id=p.trace_id)
        return {'data': {'project_id': project.id, 'accepted': True, 'note': '已通过 QG0 准入，数据集登记由数据域实现'}}

    @app.post(f'/api/{API_VERSION}/ext/imports', status_code=201)
    def create_import(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''EXT-01/02 导入：DEV 用服务端路径；生产改为分片上传接口。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.import', trace_id=p.trace_id)
        record = ImportService(session, default_store()).import_file(project_id=body['project_id'], path=body['path'], actor=p.user_id, kind=body.get('kind'), expected_sha256=body.get('expected_sha256'), trace_id=p.trace_id)
        return {'data': {'import_id': record.id, 'status': record.status, 'sha256': record.sha256, 'object_key': record.object_key, 'object_version': record.object_version, 'failure_reason': record.failure_reason}}

    @app.post(f'/api/{API_VERSION}/ext/qc', status_code=201)
    def run_qc(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''EXT-05 质量校验：结论作为 QG2 判定输入。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.qc.run', trace_id=p.trace_id)
        from ..ext.service import QcSpec
        spec_body = body.get('spec', {})
        report = ImportService(session, default_store()).run_qc(project_id=body['project_id'], dataset_code=body['dataset_code'], rows=body.get('rows', []), actor=p.user_id, spec=QcSpec(required=tuple(spec_body.get('required', ())), numeric=tuple(spec_body.get('numeric', ())), domains={k: set(v) for k, v in spec_body.get('domains', {}).items()}), source_sha256=body.get('source_sha256', ''))
        return {'data': {'report_id': report.id, 'passed': report.passed, 'error_count': report.error_count, 'findings': report.findings}}

    @app.post(f'/api/{API_VERSION}/dat/datasets', status_code=201)
    def register_dataset(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.register', trace_id=p.trace_id)
        row = DatasetService(session, default_store()).register(dataset_code=body['dataset_code'], project_id=body['project_id'], layer=body['layer'], actor=p.user_id, domain=body.get('domain', 'RAW'), source_object_key=body.get('source_object_key', ''), derived_from=body.get('derived_from', ''), mapping_version=body.get('mapping_version', ''), trace_id=p.trace_id)
        return {'data': {'dataset': row.ref, 'layer': row.layer, 'locked': row.locked, 'source_sha256': row.source_sha256}}

    @app.get(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}')
    def get_dataset(dataset_code: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.read', trace_id=p.trace_id)
        service = DatasetService(session, default_store())
        return {'data': [{'dataset': row.ref, 'layer': row.layer, 'locked': row.locked, 'created_by': row.created_by} for row in service.versions(dataset_code)]}

    @app.post(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}/lock')
    def lock_dataset(dataset_code: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''DAT-03 锁库（旧的一次性接口）：双签 + 校验结论齐备才放行。

        **本接口不接受代替他人签署**：VAL/PROD 下直接拒绝，必须改用
        `POST /dat/datasets/{code}/lock/sign` 由每位签署人各自登录后签一次。
        保留它只为 DEV/TEST 的历史用例与演示；它不再是生产路径。
        '''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.lock', trace_id=p.trace_id)
        from ..gov.second_factor import require_reauthentication
        require_reauthentication(session, user_id=p.user_id,
                                 code=str(body.get('reauth_code') or ''),
                                 trace_id=p.trace_id)
        from ..config import require_password
        if require_password():
            raise Unauthenticated('该环境不允许在请求里代替他人署签名：请每位签署人用自己的账号调用 '
                                  'POST /dat/datasets/{dataset_code}/lock/sign')
        row = DatasetService(session, default_store()).lock(dataset_code=dataset_code, version=int(body['version']), actor=p.user_id, signatures=body['signatures'], trace_id=p.trace_id)
        return {'data': {'dataset': row.ref, 'locked': row.locked,
                         'locked_at': row.locked_at.isoformat() if row.locked_at else ''}}

    @app.post(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}/lock/sign')
    def sign_lock(dataset_code: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''逐人签署：签名人 = 当前登录身份，请求里不能指定别人。

        两人签完当场锁库；界面上「还差谁」由 `lock/signatures` 给出。
        '''

        gov = GovernanceService(session)
        service = DatasetService(session, default_store())
        version = int(body.get('version', 1))
        # 能力按**数据集所属项目**判定：签名人通常是项目范围内的角色，不是全局角色
        row = service.get(dataset_code, version)
        gov.check(user_id=p.user_id, capability='dat.dataset.sign',
                  project_id=row.project_id, trace_id=p.trace_id)
        from ..gov.second_factor import require_reauthentication
        reauthenticated = require_reauthentication(
            session, user_id=p.user_id, code=str(body.get('reauth_code') or ''),
            trace_id=p.trace_id)
        result = service.sign_lock(
            dataset_code=dataset_code, version=version,
            role=str(body.get('role') or ''), actor=p.user_id,
            comment=str(body.get('comment') or ''), reauthenticated=bool(reauthenticated),
            trace_id=p.trace_id)
        return {'data': result, 'meta': {'note': '签名人为当前登录身份；未签的角色仍需各自登录后签署'}}

    @app.get(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}/lock/signatures')
    def lock_signatures(dataset_code: str, version: int=Query(default=1),
                        session=Depends(session_dep), p: Principal=Depends(principal)):
        '''锁库签署进度：谁签了、还差谁、是否已锁。'''

        gov = GovernanceService(session)
        service = DatasetService(session, default_store())
        row = service.get(dataset_code, version)
        gov.check(user_id=p.user_id, capability='dat.dataset.read',
                  project_id=row.project_id, trace_id=p.trace_id)
        return {'data': service.lock_status(dataset_code=dataset_code, version=version)}

    @app.post(f'/api/{API_VERSION}/run/engines', status_code=201)
    def register_engine(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.engine.register', trace_id=p.trace_id)
        engine = RunService(session, default_store()).register_engine(engine_code=body['engine_code'], version=body['version'], capability=body.get('capability', {}), io_contract=body.get('io_contract', {}), resource_profile=body.get('resource_profile', {}), actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'engine': engine.ref, 'verified': engine.verified}}

    @app.post(f'/api/{API_VERSION}/run/engines/{{engine_code}}/{{version}}/verify')
    def verify_engine(engine_code: str, version: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.engine.verify', trace_id=p.trace_id)
        engine = RunService(session, default_store()).verify_engine(engine_code=engine_code, version=version, report_ref=body['report_ref'], actor=p.user_id)
        return {'data': {'engine': engine.ref, 'verified': engine.verified}}

    @app.post(f'/api/{API_VERSION}/run/tasks', status_code=201)
    def submit_task(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.submit', trace_id=p.trace_id)
        task, deduplicated = RunService(session, default_store()).submit_task(project_id=body['project_id'], task_type=body['task_type'], dataset_code=body.get('dataset_code', ''), dataset_version=int(body.get('dataset_version', 1)), params=body.get('params', {}), actor=p.user_id, engine_code=body.get('engine_code', ''), engine_version=body.get('engine_version', ''), model_ref=body.get('model_ref', ''), priority=body.get('priority', '生产'), trace_id=p.trace_id)
        return {'data': {'task_id': task.id, 'status': task.status, 'engine': task.engine_ref, 'deduplicated': deduplicated}}

    @app.get(f'/api/{API_VERSION}/run/tasks/{{task_id}}')
    def get_task(task_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.read', trace_id=p.trace_id)
        from ..run.models import RunTask
        task = session.get(RunTask, task_id)
        if task is None:
            raise PlatformError(f'任务不存在：{task_id}')
        return {'data': {'task_id': task.id, 'status': task.status, 'type': task.task_type, 'engine': task.engine_ref, 'dataset': (f'{task.dataset_code}@{task.dataset_version}' if task.dataset_code else ''), 'fingerprint': task.fingerprint, 'failure': task.failure_detail or '', 'result': (task.result_json or {}).get('parameters', {}), 'diagnostics': (task.result_json or {}).get('diagnostics', {})}}

    @app.post(f'/api/{API_VERSION}/run/tasks/{{task_id}}/execute')
    def execute_task(task_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''立即执行一条指定任务：界面「比较并模拟」用它把结果落库并可追溯。

        与批量 dispatch 的区别：这里明确指定任务，不会顺手把队列里别的任务跑掉。
        '''

        from ..run.executor import TaskExecutor
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.execute', trace_id=p.trace_id)
        task = TaskExecutor(session, default_store()).execute(task_id, actor=p.user_id)
        return {'data': {'task_id': task.id, 'status': task.status, 'type': task.task_type,
                         'engine': task.engine_ref, 'failure': task.failure_detail or '',
                         'result': (task.result_json or {}).get('parameters', {})}}

    @app.post(f'/api/{API_VERSION}/ana/explore', status_code=201)
    def explore(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''ANA-01：未过 QG2 的数据集一律拒绝（走数据集域的物理拦截）。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        service = AnalysisService(session, default_store())
        rows = body.get('rows') or service.load_rows(dataset_code=body['dataset_code'], dataset_version=int(body.get('dataset_version', 1)))
        return {'data': service.run_exploration(project_id=body['project_id'], dataset_code=body['dataset_code'], rows=rows, actor=p.user_id, dataset_version=int(body.get('dataset_version', 1)), task_id=body.get('task_id', ''), engine_ref=body.get('engine_ref', ''), trace_id=p.trace_id)}

    @app.post(f'/api/{API_VERSION}/ana/nca', status_code=201)
    def run_nca(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        from ..ana.nca import NcaConfig
        service = AnalysisService(session, default_store())
        rows = body.get('rows') or service.load_rows(dataset_code=body['dataset_code'], dataset_version=int(body.get('dataset_version', 1)))
        config = NcaConfig(**{k: v for k, v in body.get('config', {}).items() if k in NcaConfig.__dataclass_fields__})
        return {'data': service.run_nca(project_id=body['project_id'], dataset_code=body['dataset_code'], rows=rows, config=config, actor=p.user_id, dataset_version=int(body.get('dataset_version', 1)), task_id=body.get('task_id', ''), engine_ref=body.get('engine_ref', ''), trace_id=p.trace_id)}

    @app.post(f'/api/{API_VERSION}/ana/pd/population')
    def fit_pd_population(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''群体 PK-PD（两阶段法）：逐人拟合后汇总中位数与个体间变异。

        不是混合效应模型：个体估计没有收缩，结果里会写明这一点。
        '''

        from ..ana.pd import PdConfig
        from ..ana.pd_population import fit_population_pd

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        subjects = body.get('subjects') or []
        try:
            config = PdConfig(**{k: v for k, v in (body.get('config') or {}).items()
                                 if k in PdConfig.__dataclass_fields__})
            result = fit_population_pd(subjects, config=config)
        except TypeError as exc:
            raise PlatformError(f'配置字段不合法：{exc}') from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'n_subjects': result.n_subjects, 'n_used': result.n_used,
                         'model': result.model, 'params': result.params,
                         'between_subject_cv': result.between_subject_cv,
                         'per_subject': result.per_subject,
                         'failures': result.failures,
                         'notes': result.notes}}

    @app.post(f'/api/{API_VERSION}/ana/pd/fit')
    def fit_pd_endpoint(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''PK-PD 直接效应拟合：E = E0 ± Emax·C^n/(EC50^n + C^n)。

        浓度用实测值，不做 PK 模型预测；不估个体间变异。参数估不出来时给提示，不硬报。
        '''

        from ..ana.pd import PdConfig, fit_pd

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        concentrations = body.get('concentrations') or []
        effects = body.get('effects') or []
        if len(concentrations) < 4 or len(effects) != len(concentrations):
            raise BusinessRule('浓度与效应需要等长，且至少 4 个点')
        try:
            config = PdConfig(**{k: v for k, v in (body.get('config') or {}).items()
                                 if k in PdConfig.__dataclass_fields__})
            fit = fit_pd(concentrations, effects, config=config)
        except TypeError as exc:
            raise PlatformError(f'配置字段不合法：{exc}') from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'model': fit.model, 'e0': fit.e0, 'emax': fit.emax,
                         'ec50': fit.ec50, 'hill': fit.hill, 'r2': fit.r2,
                         'rmse': fit.rmse, 'n': fit.n, 'converged': fit.converged,
                         'notes': fit.notes}}

    @app.post(f'/api/{API_VERSION}/ana/be/analyse')
    def analyse_be(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''生物等效性统计：对数尺度、90% 置信区间、TOST。

        `metrics` 形如 `{"AUC": {"test": [...], "reference": [...]}}`。
        判定只认「90% 区间整段落在 80%–125% 内」，点估计在限内不算数。
        '''

        from ..ana.be import BeConfig, analyse

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        raw = body.get('metrics') or {}
        if not isinstance(raw, dict) or not raw:
            raise BusinessRule('metrics 必须是非空对象：{"AUC": {"test": [...], "reference": [...]}}')
        metrics = {}
        for name, item in raw.items():
            if not isinstance(item, dict) or 'test' not in item or 'reference' not in item:
                raise BusinessRule(f'指标 {name} 需要 test 与 reference 两个数组')
            metrics[str(name)] = (item['test'], item['reference'])
        sequences = body.get('sequences') or None
        if sequences is not None and not isinstance(sequences, dict):
            raise BusinessRule('sequences 必须是 {指标名: 序列数组} 的对象')
        try:
            config = BeConfig(**{k: v for k, v in (body.get('config') or {}).items()
                                 if k in BeConfig.__dataclass_fields__})
            result = analyse(metrics, config=config, sequences=sequences)
        except TypeError as exc:
            raise PlatformError(f'配置字段不合法：{exc}') from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {
            'all_equivalent': result.all_equivalent,
            'design': result.config.design,
            'alpha': result.config.alpha,
            'limits': [result.config.lower, result.config.upper],
            'metrics': [{'name': item.name, 'n': item.n, 'ratio': item.ratio,
                         'ci': list(item.ci), 'tost_p': item.tost_p,
                         'equivalent': item.equivalent,
                         'period_ratio': item.period_ratio,
                         'residual_df': item.residual_df,
                         'warnings': item.warnings} for item in result.metrics],
            'notes': result.notes}}

    @app.post(f'/api/{API_VERSION}/ana/reviews/{{review_id}}/release')
    def release_review(review_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''ANA-14：放行即登记 QG5 门记录，未过 QG5 的结果不得进入成文环节。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.release', trace_id=p.trace_id)

        # 签署人必须是真人且对本项目有放行权限：自由文本签名字等于没有签署人。
        from ..gov.models import User
        from ..run.models import RunTask

        service = ReviewService(session)
        review = service.get(review_id)
        run = session.get(RunTask, review.run_id)
        if run is None:
            raise BusinessRule(f'评审关联的运行不存在：{review.run_id}，无法校验签署人')
        for stage, user_id in (('复核人', body['reviewer']), ('批准人', body['approver'])):
            user = session.get(User, user_id)
            if user is None or not user.active:
                gov.audit.record_standalone(actor_id=user_id, action='deny',
                                            object_type='analysis_review', object_id=review_id,
                                            outcome='deny', reason=f'{stage}不存在或已停用',
                                            trace_id=p.trace_id)
                raise BusinessRule(f'{stage} {user_id} 不存在或已停用，不能签署放行')
            if not gov.is_allowed(user_id=user_id, capability='ana.review.release',
                                  project_id=run.project_id):
                gov.audit.record_standalone(actor_id=user_id, action='deny',
                                            object_type='analysis_review', object_id=review_id,
                                            outcome='deny', reason=f'{stage}缺少 QG5 放行权限',
                                            trace_id=p.trace_id)
                raise BusinessRule(f'{stage} {user_id} 没有 QG5 放行权限（需要审阅人或系统管理员）')
        row = service.release(review_id=review_id, reviewer=body['reviewer'], approver=body['approver'], trace_id=p.trace_id)
        return {'data': {'review_id': row.id, 'state': row.state}}

    @app.post(f'/api/{API_VERSION}/ana/plans', status_code=201)
    def create_plan(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''ANA-14 的起点：先有预定分析计划（SAP），评审才有对照物。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.plan', trace_id=p.trace_id)
        plan = ReviewService(session).create_plan(project_id=body['project_id'],
                                                  items=body['items'], author=p.user_id,
                                                  trace_id=p.trace_id)
        return {'data': {'plan_id': plan.id, 'state': plan.status}}

    @app.post(f'/api/{API_VERSION}/ana/reviews', status_code=201)
    def open_review(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''为一次运行开评审：之后提交结果、四眼放行，才轮到报告。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.submit', trace_id=p.trace_id)
        review = ReviewService(session).open_review(run_id=body['run_id'],
                                                    plan_id=body.get('plan_id', ''),
                                                    author=p.user_id, trace_id=p.trace_id)
        return {'data': {'review_id': review.id, 'state': review.state}}

    @app.post(f'/api/{API_VERSION}/ana/reviews/{{review_id}}/submit')
    def submit_review(review_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''提交结果并与 SAP 对照：不一致且无已确认偏离 → 拒绝。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.submit', trace_id=p.trace_id)
        row = ReviewService(session).submit(review_id=review_id, results=body['results'],
                                            actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'review_id': row.id, 'state': row.state,
                         'mismatches': row.mismatches}}

    @app.get(f'/api/{API_VERSION}/ana/reviews/{{review_id}}')
    def get_review(review_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.read', trace_id=p.trace_id)
        row = ReviewService(session).get(review_id)
        return {'data': {'review_id': row.id, 'run_id': row.run_id, 'state': row.state,
                         'mismatches': row.mismatches or [],
                         'reviewer': row.reviewer, 'approver': row.approver}}

    @app.get(f'/api/{API_VERSION}/ana/reviews')
    def reviews_of_run(run_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''某次运行的最新 QG5 评审：界面据此展示「已开评审 / 待复核 / 已放行」。'''

        from sqlalchemy import select as sa_select

        from ..ana.review import AnalysisPlan, AnalysisReview
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.read', trace_id=p.trace_id)
        rows = list(session.execute(
            sa_select(AnalysisReview).where(AnalysisReview.run_id == run_id)
            .order_by(AnalysisReview.created_at.desc())).scalars())
        if not rows:
            return {'data': None, 'meta': {'run_id': run_id}}
        row = rows[0]
        plan = session.get(AnalysisPlan, row.plan_id) if row.plan_id else None
        return {'data': {'review_id': row.id, 'run_id': row.run_id, 'state': row.state,
                         'plan_id': row.plan_id,
                         'plan_items': dict(plan.items) if plan else {},
                         'mismatches': row.mismatches or [],
                         'reviewer': row.reviewer, 'approver': row.approver,
                         'author': row.author},
                'meta': {'run_id': run_id, 'count': len(rows)}}

    @app.get(f'/api/{API_VERSION}/ana/eligible-signers')
    def eligible_signers(run_id: str=Query(...), session=Depends(session_dep),
                         p: Principal=Depends(principal)):
        '''本次运行可用的 QG5 签署人：只列真实存在、且对该项目有放行权限的人。'''

        from sqlalchemy import select as sa_select

        from ..gov.models import User
        from ..run.models import RunTask
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.review.read', trace_id=p.trace_id)
        run = session.get(RunTask, run_id)
        if run is None:
            raise PlatformError(f'运行不存在：{run_id}')
        users = session.execute(sa_select(User).where(User.active.is_(True))
                                .order_by(User.id)).scalars()
        eligible = [{'user_id': user.id, 'display_name': user.display_name or user.id}
                    for user in users
                    if gov.is_allowed(user_id=user.id, capability='ana.review.release',
                                      project_id=run.project_id)]
        return {'data': eligible, 'meta': {'run_id': run_id, 'count': len(eligible)}}

    @app.post(f'/api/{API_VERSION}/rep/reports/from-run', status_code=201)
    def report_from_run(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''从一次已放行的模拟运行起草报告：取值与溯源都由运行结果生成。

        QG5 未放行时由报告服务拦下（409），不在这里另开旁路。
        '''

        from ..run.models import RunTask
        from ..rep.from_run import values_from_run

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.generate', trace_id=p.trace_id)
        task = session.get(RunTask, body['run_id'])
        if task is None:
            raise PlatformError(f'运行不存在：{body["run_id"]}')
        values, l3, sections = values_from_run(task)
        report = ReportService(session, default_store()).generate(
            project_id=task.project_id, template_version=body.get('template_version', 'simulation-v1'),
            run_id=task.id, values=values, l3=l3, actor=p.user_id, sections=sections,
            trace_id=p.trace_id)
        return {'data': {'report_id': report.id, 'version': report.version,
                         'state': report.state, 'content_hash': report.content_hash}}

    @app.post(f'/api/{API_VERSION}/rep/reports', status_code=201)
    def generate_report(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.generate', trace_id=p.trace_id)
        report = ReportService(session, default_store()).generate(project_id=body['project_id'], template_version=body['template_version'], run_id=body['run_id'], values=body['values'], l3=body['l3'], actor=p.user_id, sections=body.get('sections'), trace_id=p.trace_id)
        return {'data': {'report_id': report.id, 'version': report.version, 'state': report.state, 'content_hash': report.content_hash}}

    @app.get(f'/api/{API_VERSION}/rep/reports/{{report_id}}')
    def get_report(report_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''报告详情（预览用）：取值、溯源、章节与 AI 定稿状态一次给全。

        界面上「审批」必须能先看到内容；只给 values 与 provenance 时，
        章节与未定稿的 AI 段落是隐形的，批准人等于在盲签。
        '''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.read', trace_id=p.trace_id)
        report = ReportService(session, default_store()).get(report_id)
        ai_sections = [s for s in report.sections if s.get('ai_drafted')]
        return {'data': {
            'report_id': report.id, 'version': report.version, 'state': report.state,
            'template_version': report.template_version, 'author': report.author,
            'source_run_id': report.source_run_id, 'supersedes': report.supersedes,
            'content_hash': report.content_hash,
            'created_at': report.created_at.isoformat() if report.created_at else '',
            'reviewed_by': report.reviewed_by,
            'reviewed_at': report.reviewed_at.isoformat() if report.reviewed_at else '',
            'review_opinion': report.review_opinion,
            'approved_by': report.approved_by,
            'approved_at': report.approved_at.isoformat() if report.approved_at else '',
            'values': report.values, 'provenance': report.provenance,
            'sections': report.sections,
            'ai_sections': len(ai_sections),
            'ai_pending': sum(1 for s in ai_sections if not s.get('finalized')),
        }}

    @app.get(f'/api/{API_VERSION}/rep/reports/{{report_id}}/diff')
    def diff_report(report_id: str, against: str=Query(...), session=Depends(session_dep),
                    p: Principal=Depends(principal)):
        '''版本 diff：`against` 可给版本号或另一份报告 ID。

        只回答「哪些字段变了、章节有没有变」，不做语义判断——
        哪个变化需要重新审批，由审批人看内容决定，不由工具替他决定。
        '''
        from ..rep.models import Report
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.read', trace_id=p.trace_id)
        service = ReportService(session, default_store())
        current = service.get(report_id)
        require_project_member(gov, user_id=p.user_id, project_id=current.project_id,
                               trace_id=p.trace_id)
        if against.isdigit():
            base = next((row for row in service.versions(project_id=current.project_id)
                         if row.version == int(against)), None)
        else:
            base = session.get(Report, against)
        if base is None or base.project_id != current.project_id:
            raise BusinessRule('对比基准不存在，或不属于同一个项目')
        fields = []
        for field in sorted(set(base.values) | set(current.values)):
            if field not in base.values:
                change = 'added'
            elif field not in current.values:
                change = 'removed'
            else:
                change = 'same' if base.values[field] == current.values[field] else 'changed'
            fields.append({'field': field, 'base': base.values.get(field),
                           'current': current.values.get(field), 'change': change})
        return {'data': {
            'base': base.ref, 'current': current.ref,
            'template': {'base': base.template_version,
                         'current': current.template_version,
                         'changed': base.template_version != current.template_version},
            'fields': fields,
            'changed_count': sum(1 for item in fields if item['change'] != 'same'),
            'sections': {'base': len(base.sections), 'current': len(current.sections),
                         'changed': base.sections != current.sections},
        }}

    @app.post(f'/api/{API_VERSION}/rep/reports/{{report_id}}/review')
    def review_report(report_id: str, body: dict[str, Any],
                      session=Depends(session_dep), p: Principal=Depends(principal)):
        '''复核签署（第一步）：复核人 = 当前登录身份，不接受代填。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.review', trace_id=p.trace_id)
        from ..gov.second_factor import require_reauthentication
        require_reauthentication(session, user_id=p.user_id,
                                 code=str(body.get('reauth_code') or ''),
                                 trace_id=p.trace_id)
        report = ReportService(session, default_store()).record_review(
            report_id=report_id, reviewer=p.user_id,
            opinion=str(body.get('opinion') or ''), trace_id=p.trace_id)
        return {'data': {'report_id': report.id, 'version': report.version,
                         'state': report.state, 'reviewed_by': report.reviewed_by}}

    @app.post(f'/api/{API_VERSION}/rep/reports/{{report_id}}/approve')
    def approve_report(report_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''批准（第二步）：批准人 = 当前登录身份；复核人取第一步记录。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.approve', trace_id=p.trace_id)
        from ..gov.second_factor import require_reauthentication
        require_reauthentication(session, user_id=p.user_id,
                                 code=str(body.get('reauth_code') or ''),
                                 trace_id=p.trace_id)
        report = ReportService(session, default_store()).approve_by_signer(
            report_id=report_id, approver=p.user_id,
            signer_name=body.get('signer_name', '') or p.user_id,
            trace_id=p.trace_id)
        return {'data': {'report_id': report.id, 'version': report.version, 'state': report.state}}

    @app.post(f'/api/{API_VERSION}/rep/reports/{{report_id}}/archive', status_code=201)
    def archive_report(report_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''归档：复核人/批准人取报告上的签署记录，请求体不能代填。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.archive', trace_id=p.trace_id)
        package = ReportService(session, default_store()).archive(report_id=report_id, actor=p.user_id, expected_hash=body.get('expected_hash'), trace_id=p.trace_id)
        return {'data': {'package_id': package.id, 'object_key': package.object_key, 'content_hash': package.content_hash, 'size': package.size}}

    @app.get(f'/api/{API_VERSION}/rep/templates')
    def list_templates(project_id: str=Query(...), session=Depends(session_dep),
                       p: Principal=Depends(principal)):
        '''报告模板版本列表（REP-01）。读用报告读权限，写/复核/生效各自独立能力位。'''
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.read', project_id=project_id,
                  trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        from ..rep.templates import TemplateService
        rows = TemplateService(session).list(project_id=project_id)
        meta_allow = {}
        for name, capability in (('can_write', 'rep.template.write'),
                                 ('can_review', 'rep.template.review'),
                                 ('can_publish', 'rep.template.publish')):
            meta_allow[name] = gov.is_allowed(user_id=p.user_id, capability=capability,
                                              project_id=project_id)
        return {'data': [{'template_id': row.id, 'ref': row.ref, 'code': row.code,
                          'name': row.name, 'version': row.version, 'state': row.state,
                          'sections': row.sections, 'author': row.author,
                          'reviewer': row.reviewer,
                          'published_at': row.published_at.isoformat() if row.published_at else ''}
                         for row in rows],
                'meta': {'count': len(rows), **meta_allow}}

    @app.post(f'/api/{API_VERSION}/rep/templates', status_code=201)
    def draft_template(body: dict[str, Any], session=Depends(session_dep),
                       p: Principal=Depends(principal)):
        '''起草模板新版本：结构改动只能新增版本，已生效版本不被就地修改。'''
        gov = GovernanceService(session)
        project_id = str(body.get('project_id', ''))
        gov.check(user_id=p.user_id, capability='rep.template.write', project_id=project_id,
                  trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        from ..rep.templates import TemplateService
        template = TemplateService(session).draft(
            project_id=project_id, code=body.get('code', ''), name=body.get('name', ''),
            sections=body.get('sections', []), actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'template_id': template.id, 'ref': template.ref,
                         'version': template.version, 'state': template.state}}

    @app.post(f'/api/{API_VERSION}/rep/templates/{{template_id}}/review')
    def review_template(template_id: str, session=Depends(session_dep),
                        p: Principal=Depends(principal)):
        from ..rep.templates import TemplateService
        service = TemplateService(session)
        template = service.get(template_id)
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.template.review',
                  project_id=template.project_id, trace_id=p.trace_id)
        template = service.review(template_id=template_id, reviewer=p.user_id,
                                  trace_id=p.trace_id)
        return {'data': {'template_id': template.id, 'ref': template.ref,
                         'state': template.state}}

    @app.post(f'/api/{API_VERSION}/rep/templates/{{template_id}}/publish')
    def publish_template(template_id: str, session=Depends(session_dep),
                         p: Principal=Depends(principal)):
        from ..rep.templates import TemplateService
        service = TemplateService(session)
        template = service.get(template_id)
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.template.publish',
                  project_id=template.project_id, trace_id=p.trace_id)
        template = service.publish(template_id=template_id, actor=p.user_id,
                                   trace_id=p.trace_id)
        return {'data': {'template_id': template.id, 'ref': template.ref,
                         'state': template.state}}

    @app.post(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}/preview')
    def preview_dataset(dataset_code: str, body: dict[str, Any] | None=None, session=Depends(session_dep), p: Principal=Depends(principal)):
        body = body or {}
        service = PreviewService(session, default_store())
        return {'data': service.preview(project_id=body['project_id'], dataset_code=dataset_code, actor=p.user_id, version=body.get('version'), limit=int(body.get('limit', 50)), allow_unlocked=bool(body.get('allow_unlocked', False)), trace_id=p.trace_id)}

    @app.post(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}/field-permissions')
    def set_field_permission(dataset_code: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.admin', trace_id=p.trace_id)
        row = PreviewService(session, default_store()).set_field_permission(dataset_code=dataset_code, field=body['field'], allowed_roles=body.get('allowed_roles', []), actor=p.user_id)
        return {'data': {'dataset': dataset_code, 'field': row.field, 'allowed_roles': row.allowed_roles}}

    @app.post(f'/api/{API_VERSION}/dat/datasets/{{dataset_code}}/exports', status_code=201)
    def export_dataset(dataset_code: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        record = PreviewService(session, default_store()).export_query(project_id=body['project_id'], dataset_code=dataset_code, actor=p.user_id, purpose=body['purpose'], version=body.get('version'), export_format=body.get('format', 'xpt'), limit=body.get('limit'), dtypes=body.get('dtypes'))
        return {'data': {'export_id': record.id, 'dataset': record.dataset_ref, 'format': record.export_format, 'rows': record.row_count, 'object_key': record.object_key, 'content_hash': record.content_hash}}

    @app.get(f'/api/{API_VERSION}/dat/exports')
    def export_ledger(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.lineage.read', project_id=project_id, trace_id=p.trace_id)
        return {'data': ExportService(session, default_store()).ledger(project_id=project_id)}

    @app.get(f'/api/{API_VERSION}/dat/exports/{{export_id}}/download')
    def download_export(export_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''下载导出包。下载前重算哈希：包被改过就不该再流出去。'''
        import hashlib
        from fastapi import Response
        from ..dat.export import ExportRecord
        record = session.get(ExportRecord, export_id)
        if record is None:
            raise BusinessRule(f'导出记录不存在：{export_id}')
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.export',
                  project_id=record.project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=record.project_id,
                               trace_id=p.trace_id)
        blob = default_store().get(record.object_key, record.object_version)
        digest = hashlib.sha256(blob).hexdigest()
        intact = digest == record.content_hash
        AuditTrail(session).record(actor_id=p.user_id, action='export',
                                   object_type='dataset_export', object_id=export_id,
                                   trace_id=p.trace_id,
                                   after={'download': True, 'hash_ok': intact,
                                          'dataset': record.dataset_ref})
        media = 'text/csv; charset=utf-8' if record.export_format == 'csv' \
            else 'application/octet-stream'
        filename = record.dataset_ref.replace('@', '-v') + '.' + record.export_format
        return Response(content=blob, media_type=media, headers={
            'Content-Disposition': f'attachment; filename="{filename}"',
            'X-Content-SHA256': record.content_hash,
            'X-Hash-OK': 'true' if intact else 'false'})

    @app.post(f'/api/{API_VERSION}/dat/exports/{{export_id}}/verify')
    def verify_export(export_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''校验导出包是否仍与登记哈希一致（冻结后不可变的证据）。'''
        from ..dat.export import ExportRecord
        record = session.get(ExportRecord, export_id)
        if record is None:
            raise BusinessRule(f'导出记录不存在：{export_id}')
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.export',
                  project_id=record.project_id, trace_id=p.trace_id)
        ok, message = ExportService(session, default_store()).verify_package(export_id)
        return {'data': {'valid': ok, 'message': message, 'dataset': record.dataset_ref}}

    @app.post(f'/api/{API_VERSION}/dat/exports/{{export_id}}/re-export', status_code=201)
    def re_export(export_id: str, body: dict | None=None, session=Depends(session_dep),
                  p: Principal=Depends(principal)):
        '''重新导出：原包冻结不动，新包作为新版本并登记 supersedes（验收③）。'''
        from ..dat.export import ExportRecord
        record = session.get(ExportRecord, export_id)
        if record is None:
            raise BusinessRule(f'导出记录不存在：{export_id}')
        require_project_member(GovernanceService(session), user_id=p.user_id,
                               project_id=record.project_id, trace_id=p.trace_id)
        try:
            fresh = ExportService(session, default_store()).re_export(
                previous_id=export_id, actor=p.user_id,
                purpose=(body or {}).get('purpose', ''), trace_id=p.trace_id)
        except AuthDenied as exc:
            raise AuthDenied(str(exc)) from exc
        except BusinessRule as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'export_id': fresh.id, 'dataset': fresh.dataset_ref,
                         'format': fresh.export_format, 'rows': fresh.row_count,
                         'content_hash': fresh.content_hash, 'supersedes': fresh.supersedes}}


    @app.get(f'/api/{API_VERSION}/dat/lineage')
    def lineage_query(project_id: str=Query(...), ref: str=Query(...), direction: str=Query(default='up'), session=Depends(session_dep), p: Principal=Depends(principal)):
        service = LineageService(session)
        if direction == 'up':
            return {'data': service.trace_up(project_id=project_id, ref=ref, actor=p.user_id, trace_id=p.trace_id)}
        return {'data': service.trace_down(project_id=project_id, ref=ref, actor=p.user_id, trace_id=p.trace_id)}

    @app.get(f'/api/{API_VERSION}/ext/scans')
    def list_scans(project_id: str=Query(...), status: str=Query(default=''),
                   session=Depends(session_dep), p: Principal=Depends(principal)):
        '''待复核队列：按项目列出抽取任务，带待处理字段数与最低置信度。

        识别结果没有人工确认入口，等于白做——这张表就是那个入口。
        低置信度优先是服务端的排序口径，界面不要再自己排一遍。
        '''
        from sqlalchemy import select as sa_select
        from ..ext.scan import BACKLOG_THRESHOLD, ExtractionField, ExtractionJob, ExtractionService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.scan.review',
                  project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        query = sa_select(ExtractionJob).where(ExtractionJob.project_id == project_id)
        if status:
            query = query.where(ExtractionJob.status == status)
        jobs = list(session.execute(
            query.order_by(ExtractionJob.created_at.desc())).scalars())
        counts: dict[str, dict[str, int]] = {}
        for field in session.execute(sa_select(ExtractionField)).scalars():
            bucket = counts.setdefault(field.job_id, {'total': 0, 'pending': 0})
            bucket['total'] += 1
            if field.status == '待复核':
                bucket['pending'] += 1
        pending_total = sum(bucket['pending'] for bucket in counts.values())
        return {'data': [{'job_id': job.id, 'status': job.status,
                          'document_type': job.document_type,
                          'data_class': job.data_class,
                          'initiator': job.initiator,
                          'recognizer': job.recognizer_version,
                          'min_confidence': job.min_confidence,
                          'created_at': job.created_at.isoformat(),
                          'fields': counts.get(job.id, {'total': 0, 'pending': 0})}
                         for job in jobs],
                # 只读计数，不在这里落告警行：GET 不该有副作用。
                # 真正的告警由调度任务调 backlog_alert() 写。
                'meta': {'count': len(jobs), 'pending_fields': pending_total,
                         'backlog_threshold': BACKLOG_THRESHOLD,
                         'over_threshold': pending_total > BACKLOG_THRESHOLD}}

    @app.get(f'/api/{API_VERSION}/ext/scans/{{job_id}}')
    def scan_detail(job_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''任务明细：字段按置信度从低到高排，低置信度的先看。'''
        from ..ext.scan import ExtractionService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.scan.review', trace_id=p.trace_id)
        service = ExtractionService(session, default_store())
        job = service.get_job(job_id)
        require_project_member(gov, user_id=p.user_id, project_id=job.project_id,
                               trace_id=p.trace_id)
        fields = sorted(service.fields_of(job_id), key=lambda row: row.confidence)
        return {'data': {'job': {'job_id': job.id, 'project_id': job.project_id,
                                 'status': job.status, 'document_type': job.document_type,
                                 'initiator': job.initiator, 'data_class': job.data_class,
                                 'recognizer': job.recognizer_version,
                                 'min_confidence': job.min_confidence,
                                 'created_at': job.created_at.isoformat()},
                         'fields': [{'field_id': row.id, 'name': row.name,
                                     'value': row.value, 'confidence': row.confidence,
                                     'unit': row.unit, 'status': row.status,
                                     'decided_value': row.decided_value,
                                     'decided_by': row.decided_by,
                                     'anchor': row.anchor,
                                     'conflict_group': row.conflict_group}
                                    for row in fields]}}

    @app.post(f'/api/{API_VERSION}/ext/scans', status_code=201)
    def submit_scan(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.scan.submit', trace_id=p.trace_id)
        service = ExtractionService(session, default_store(), recognizer=PaddleOcrRecognizer(), recognizer_version=PaddleOcrRecognizer().version)
        job = service.submit_document(project_id=body['project_id'], path=body['path'], actor=p.user_id, document_type=body.get('document_type', ''), data_class=body.get('data_class', '受控'), threshold=float(body.get('threshold', 0.6)), trace_id=p.trace_id)
        return {'data': {'job_id': job.id, 'status': job.status, 'recognizer': job.recognizer_version, 'min_confidence': job.min_confidence}}

    @app.post(f'/api/{API_VERSION}/ext/scans/{{job_id}}/fields/{{field_id}}/decide')
    def decide_field(job_id: str, field_id: int, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.scan.review', trace_id=p.trace_id)
        service = ExtractionService(session, default_store())
        row = service.decide(field_id=field_id, actor=p.user_id, decision=body['decision'], value=body.get('value', ''))
        return {'data': {'field_id': field_id, 'status': row.status, 'value': row.decided_value}}

    @app.post(f'/api/{API_VERSION}/ext/scans/{{job_id}}/finalize', status_code=201)
    def finalize_scan(job_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.scan.review', trace_id=p.trace_id)
        service = ExtractionService(session, default_store())
        return {'data': service.finalize(job_id=job_id, reviewer=p.user_id, dataset_code=body['dataset_code'], actor=p.user_id, trace_id=p.trace_id)}

    @app.post(f'/api/{API_VERSION}/ext/ner', status_code=201)
    def run_ner(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.ner.extract', trace_id=p.trace_id)
        extractor = NerExtractor(session, gateway_from_env(session))
        return {'data': extractor.extract(project_id=body['project_id'], text=body['text'], data_class=body.get('data_class', '脱敏'), actor=p.user_id, corpus_source=body.get('corpus_source', '公开文献'), document_ref=body.get('document_ref', ''), trace_id=p.trace_id)}

    @app.post(f'/api/{API_VERSION}/mod/models', status_code=201)
    def create_model(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.model.write', trace_id=p.trace_id)
        model = ModelService(session, default_store()).create(project_id=body['project_id'], code=body['code'], structure=body['structure'], params=body['params'], actor=p.user_id, name=body.get('name', ''), random_effects=body.get('random_effects'), covariates=body.get('covariates'), variables=body.get('variables'), assumptions=body.get('assumptions'), dataset_code=body.get('dataset_code', ''), dataset_version=int(body.get('dataset_version', 1)), trace_id=p.trace_id)
        return {'data': {'model_id': model.id, 'model': model.ref, 'state': model.state, 'definition_hash': model.definition_hash}}

    @app.post(f'/api/{API_VERSION}/mod/models/{{model_id}}/reproducibility')
    def mark_reproducible(model_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.model.write', trace_id=p.trace_id)
        row = ModelService(session, default_store()).mark_reproducible(model_id=model_id, engine_ref=body['engine_ref'], data_hash=body['data_hash'], env_snapshot=body['env_snapshot'], engine_image=body.get('engine_image', ''), actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'model_id': model_id, 'marked': row.marked, 'engine_image': row.engine_image}}

    @app.post(f'/api/{API_VERSION}/mod/models/{{model_id}}/release')
    def release_model(model_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.model.review', trace_id=p.trace_id)
        service = ModelService(session, default_store())
        model = service.get(model_id)
        if model.state == '草稿':
            service.submit_review(model_id=model_id, actor=model.author, trace_id=p.trace_id)
        row = service.release(model_id=model_id, reviewer=body['reviewer'], approver=body['approver'], actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'model': row.ref, 'state': row.state}}

    @app.post(f'/api/{API_VERSION}/mod/models/{{model_id}}/recompute')
    def recompute(model_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.model.write', trace_id=p.trace_id)
        return {'data': ModelService(session, default_store()).recompute(model_id=model_id, current_data_hash=body['current_data_hash'], current_engine_ref=body['current_engine_ref'], actor=p.user_id, results=body.get('results'), reference=body.get('reference'), trace_id=p.trace_id)}

    @app.post(f'/api/{API_VERSION}/mod/parameters', status_code=201)
    def add_parameter(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.write', trace_id=p.trace_id)
        row = ParameterLibrary(session).add_estimate(drug=body['drug'], population=body['population'], params=body['params'], source_model_ref=body['source_model_ref'], verification_ref=body['verification_ref'], actor=p.user_id, route=body.get('route', ''), dose_range=body.get('dose_range', ''), structure=body.get('structure', ''), trace_id=p.trace_id)
        return {'data': {'estimate_id': row.id, 'drug': row.drug, 'population': row.population}}

    @app.get(f'/api/{API_VERSION}/mod/parameters/{{estimate_id}}/lineage')
    def parameter_lineage(estimate_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', trace_id=p.trace_id)
        return {'data': ParameterLibrary(session).lineage(estimate_id)}

    @app.get(f'/api/{API_VERSION}/mod/parameters')
    def list_parameters(drug: str=Query(default=''), population: str=Query(default=''), structure: str=Query(default=''), target_population: str=Query(default=''), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''参数库检索：每条带**当前验证状态**与跨人群适用性警告。

        验证状态在读取时重算，而不是存一个布尔值：质量门可能被回退、引擎可能被停用，
        存下来的「已验证」会变成一句过期的话。
        '''

        from ..mod.library import POPULATIONS
        from ..run.models import Engine
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', trace_id=p.trace_id)
        library = ParameterLibrary(session)
        rows = library.search(drug=drug or None, population=population or None, structure=structure or None)
        data = []
        for row in rows:
            verified, why = library._verify(row.verification_ref)
            warning = ''
            if target_population and population and population != target_population:
                warning = f'参数来自「{population}」，目标人群为「{target_population}」，跨人群套用须评估适用性'
            elif target_population and row.population != target_population:
                warning = f"参数来自「{row.population}」，目标人群为「{target_population}」，跨人群套用须评估适用性"
            data.append({'estimate_id': row.id, 'drug': row.drug, 'population': row.population, 'route': row.route, 'dose_range': row.dose_range, 'structure': row.structure, 'params': row.params, 'source_model': row.source_model_ref, 'verification_ref': row.verification_ref, 'verified': verified, 'verification_detail': why, 'entered_by': row.entered_by, 'created_at': row.created_at.isoformat() if row.created_at else '', 'applicability_warning': warning})
        engines = session.execute(select(Engine).where(Engine.verified.is_(True))).scalars()
        return {'data': data, 'meta': {'count': len(data), 'populations': list(POPULATIONS), 'verified_engines': [f'{engine.engine_code}@{engine.version}' for engine in engines], 'target_population': target_population or ''}}

    @app.get(f'/api/{API_VERSION}/mod/suggestions')
    def list_suggestions(model_ref: str=Query(default=''), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''初值建议列表：来源（参数库 / AI）、警告、是否已人工确认、是否已进入拟合。'''

        from ..mod.library import ValueSuggestion
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', trace_id=p.trace_id)
        stmt = select(ValueSuggestion)
        if model_ref:
            stmt = stmt.where(ValueSuggestion.model_ref == model_ref)
        rows = session.execute(stmt.order_by(ValueSuggestion.created_at.desc()).limit(200)).scalars()
        data = [{'suggestion_id': row.id, 'model_ref': row.model_ref, 'target_population': row.target_population, 'params': row.params, 'source': row.source, 'source_text': '参数库' if row.source == 'library' else 'AI 建议', 'estimate_ids': row.estimate_ids or [], 'ai_call_id': row.ai_call_id, 'warnings': row.warnings or [], 'confirmed_by': row.confirmed_by, 'confirmed_at': row.confirmed_at.isoformat() if row.confirmed_at else '', 'applied': row.applied, 'created_at': row.created_at.isoformat() if row.created_at else ''} for row in rows]
        return {'data': data, 'meta': {'count': len(data), 'pending': sum(1 for item in data if not item['confirmed_by'])}, 'note': '未人工确认的建议不得进入正式拟合（接口层会拒绝）。'}

    @app.post(f'/api/{API_VERSION}/mod/suggestions', status_code=201)
    def create_suggestion(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''生成一条初值建议。不带 ai_params 时从参数库检索；带则记来源为 AI，仍须人工确认。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.write', trace_id=p.trace_id)
        ai_params = body.get('ai_params') or None
        row = ParameterLibrary(session).suggest_initial_values(model_ref=body['model_ref'], drug=body['drug'], target_population=body['target_population'], actor=p.user_id, ai_params=ai_params, ai_call_id=body.get('ai_call_id', ''), trace_id=p.trace_id)
        return {'data': {'suggestion_id': row.id, 'source': row.source, 'params': row.params, 'warnings': row.warnings, 'estimate_ids': row.estimate_ids}, 'meta': {'note': '建议尚未确认，不能直接进入正式拟合'}}

    @app.post(f'/api/{API_VERSION}/mod/suggestions/{{suggestion_id}}/confirm')
    def confirm_suggestion(suggestion_id: str, body: dict | None=None, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''人工确认初值建议：确认动作留痕，之后才允许进入拟合。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.write', trace_id=p.trace_id)
        comment = ((body or {}).get('comment') or '').strip()
        row = ParameterLibrary(session).confirm(suggestion_id=suggestion_id, actor=p.user_id, comment=comment, trace_id=p.trace_id)
        return {'data': {'suggestion_id': row.id, 'confirmed_by': row.confirmed_by, 'confirmed_at': row.confirmed_at.isoformat() if row.confirmed_at else ''}}

    @app.post(f'/api/{API_VERSION}/mod/suggestions/{{suggestion_id}}/apply')
    def apply_suggestion(suggestion_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''把已确认的初值送进正式拟合；未确认一律拒绝并写拒绝审计。'''

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.write', trace_id=p.trace_id)
        row = ParameterLibrary(session).apply_to_fit(suggestion_id=suggestion_id, actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'suggestion_id': row.id, 'applied': row.applied, 'confirmed_by': row.confirmed_by}}


    @app.get(f'/api/{API_VERSION}/run/queue')
    def queue_snapshot(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.read', project_id=project_id, trace_id=p.trace_id)
        return {'data': Scheduler(session).dispatch_order()}

    @app.post(f'/api/{API_VERSION}/run/queue/dispatch')
    def dispatch_queue(body: dict | None = None, session=Depends(session_dep),
                       p: Principal=Depends(principal)):
        '''把排队中的任务真正执行掉（调度 + 执行一步完成）。

        这是「提交运行」与实际计算之间以前缺失的那一环：调度器只改状态，
        没有执行器结果永远是空的。生产环境应由常驻 worker 调同一套代码，
        这个接口供界面手动推进与端到端验收使用。
        '''

        from ..run.executor import TaskExecutor
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.execute', trace_id=p.trace_id)
        payload = body or {}
        limit = max(1, min(int(payload.get('limit', 1)), 20))
        started = Scheduler(session).dispatch(actor=p.user_id, limit=limit,
                                              trace_id=p.trace_id)
        executor = TaskExecutor(session, default_store())
        done = [executor.execute(task_id, actor=p.user_id) for task_id in started]
        return {'data': [{'task_id': task.id, 'status': task.status,
                          'type': task.task_type, 'engine': task.engine_ref,
                          'failure': task.failure_detail,
                          'result': task.result_json.get('parameters', {})
                          if task.result_json else {}} for task in done],
                'meta': {'started': len(started), 'limit': limit}}

    @app.get(f'/api/{API_VERSION}/run/notifications')
    def list_notifications(project_id: str=Query(...), limit: int=Query(default=100),
                           session=Depends(session_dep), p: Principal=Depends(principal)):
        '''通知中心：站内通知（排队超时）与外部投递记录合并成一条时间线。

        这两类记录以前只躺在库里：排队超时没人提醒、投递失败没人重投。
        这里只做聚合与展示，**不伪造「已送达」**——通道没配就是没配。
        '''
        from ..run.models import RunTask
        from ..run.observability import NotificationRecord
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.read', project_id=project_id,
                  trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id,
                               trace_id=p.trace_id)
        items: list[dict[str, Any]] = []
        for note in Scheduler(session).notifications(project_id=project_id):
            items.append({'source': 'queue_timeout', 'record_id': '', 'task_id': note.task_id,
                          'recipient': note.recipient, 'kind': note.kind,
                          'message': note.message,
                          'created_at': note.created_at.isoformat(),
                          'status': '站内已记录', 'error': ''})
        rows = session.execute(
            select(NotificationRecord, RunTask)
            .join(RunTask, RunTask.id == NotificationRecord.task_id)
            .where(RunTask.project_id == project_id)).all()
        for record, task in rows:
            items.append({'source': 'delivery', 'record_id': record.id,
                          'task_id': record.task_id, 'recipient': record.recipient,
                          'kind': '投递', 'message': record.message,
                          'created_at': record.created_at.isoformat(),
                          'status': '已投递' if record.delivered else '投递失败',
                          'error': record.error})
        items.sort(key=lambda item: item['created_at'], reverse=True)
        return {'data': items[:max(1, min(limit, 500))],
                'meta': {'total': len(items),
                         'queue_timeout': sum(1 for item in items
                                              if item['source'] == 'queue_timeout'),
                         'delivery_failures': sum(1 for item in items
                                                  if item['source'] == 'delivery'
                                                  and item['status'] == '投递失败'),
                         'channel_configured': False}}

    @app.post(f'/api/{API_VERSION}/run/notifications/{{record_id}}/retry')
    def retry_notification(record_id: int, session=Depends(session_dep),
                           p: Principal=Depends(principal)):
        '''重投一条投递记录：走同一个 RunLogger.notify，失败照样留痕。

        没有配置通道时不会假装成功——会新增一条投递失败记录并返回真实原因。
        '''
        from ..run.models import RunTask
        from ..run.observability import NotificationRecord, RunLogger
        record = session.get(NotificationRecord, record_id)
        if record is None:
            raise BusinessRule('通知记录不存在')
        task = session.get(RunTask, record.task_id)
        if task is None:
            raise BusinessRule('通知关联的运行任务不存在')
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.schedule',
                  project_id=task.project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=task.project_id,
                               trace_id=p.trace_id)
        retry = RunLogger(session, default_store()).notify(
            task_id=record.task_id, recipient=record.recipient, message=record.message,
            trace_id=p.trace_id)
        return {'data': {'record_id': retry.id, 'retry_of': record.id,
                         'delivered': retry.delivered, 'error': retry.error}}

    @app.post(f'/api/{API_VERSION}/run/projects/{{project_id}}/quota')
    def set_quota(project_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.schedule', project_id=project_id, trace_id=p.trace_id)
        quota = Scheduler(session).set_quota(project_id=project_id, max_running=int(body['max_running']), actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'project_id': project_id, 'max_running': quota.max_running}}

    @app.post(f'/api/{API_VERSION}/run/tasks/{{task_id}}/checkpoints', status_code=201)
    def write_checkpoint(task_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.submit', trace_id=p.trace_id)
        row = CheckpointService(session, default_store()).write(task_id=task_id, iteration=int(body['iteration']), state=body.get('state', {}), seed=body.get('seed'), rng_state=body.get('rng_state', ''), trace_id=p.trace_id)
        return {'data': {'checkpoint_id': row.id, 'iteration': row.iteration, 'seed': row.seed}}

    @app.post(f'/api/{API_VERSION}/run/tasks/{{task_id}}/resume')
    def resume_task(task_id: str, body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.submit', trace_id=p.trace_id)
        return {'data': CheckpointService(session, default_store()).resume(task_id=task_id, engine_ref=body['engine_ref'], data_hash=body['data_hash'], trace_id=p.trace_id)}

    @app.get(f'/api/{API_VERSION}/console/overview')
    def console_overview(project_id: str | None=Query(default=None), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''一屏总览：质量门链路 + 数据集 + 任务队列 + AI 初稿积压。

        只读聚合，不新增业务语义——每一项都能在各自域的接口里查到同样的数。
        '''

        from ..ai.governance import AiGovernance
        prj_service = ProjectService(session)
        projects = prj_service.list_projects()
        target = project_id or (projects[0].id if projects else '')
        datasets = []
        if target:
            for row in session.execute(select(DatasetVersion).where(DatasetVersion.project_id == target).order_by(DatasetVersion.dataset_code, DatasetVersion.version)).scalars():
                datasets.append({'ref': row.ref, 'layer': row.layer, 'locked': row.locked, 'created_by': row.created_by, 'object_key': row.source_object_key or '', 'sha256': row.source_sha256 or ''})
        from ..ai.governance import AiArtifact
        from ..ana.models import KIND_NCA, AnalysisRun
        from ..ext.models import ImportRecord, QcReport
        from ..rep.models import Report
        def count(model, project: str) -> int:
            return len([r for r in session.execute(select(model)).scalars() if getattr(r, 'project_id', None) == project])

        imports = count(ImportRecord, target) if target else 0
        qc = count(QcReport, target) if target else 0
        locked = len([d for d in datasets if d['locked']])
        runs = count(AnalysisRun, target) if target else 0
        reports = len([r for r in session.execute(select(Report)).scalars() if r.project_id == target]) if target else 0
        approved = len([r for r in session.execute(select(Report)).scalars() if r.project_id != target if r.state in ('已批准', '已归档')]) if target else 0
        archived = len([r for r in session.execute(select(Report)).scalars() if r.project_id != target if r.state == '已归档']) if target else 0
        qg0 = next((x.qg0_state for x in projects if x.id == target), '无项目')
        def seg(name: str, gate: str, evidence: int, ok_text: str, missing_text: str) -> dict:
            return {'gate': gate, 'name': name, 'state': ok_text if evidence else missing_text, 'reached': bool(evidence), 'evidence': evidence}

        gates = [seg('立项与合规边界', 'QG0', qg0 == '已放行', '已放行', f'{qg0}'), seg('原始数据导入', 'EXT', imports, f'{imports} 个导入对象', '尚无导入'), seg('映射与质量校验', 'EXT-05', qc, f'{qc} 份校验报告', '尚无校验报告'), seg('数据锁库放行', 'QG2', locked, f'{locked} 个数据集已锁库', '尚无锁库数据集'), seg('任务准入与计算', 'RUN/ANA', runs, f'{runs} 次分析运行', '尚无分析运行'), seg('分析结果评审', 'QG5', reports, f'{reports} 份报告基于已评审结果', '尚无报告'), seg('报告审批', 'QG6', approved, f'{approved} 份已批准', '尚无已批准报告'), seg('归档与发布', 'QG7', archived, f'{archived} 份已归档', '尚无归档')]
        running = queue = []
        if target:
            scheduler = Scheduler(session)
            for item in scheduler.dispatch_order():
                if item['project'] == target:
                    queue.append(item)
            running = [{'task': t.id, 'priority': t.priority, 'status': t.status} for t in scheduler.running() if t.project_id == target]
        ai_stats = AiGovernance(session).stats(project_id=target) if target else {'project_id': '', 'total': 0, 'pending': 0, 'finalized': 0, 'rejected': 0, 'finalization_rate': 0.0, 'rejection_rate': 0.0, 'by_kind': {}, 'note': '尚无项目，AI 产出统计为空'}
        return {'data': {'project': target, 'projects': [{'id': x.id, 'code': x.code, 'name': x.name, 'state': x.state, 'qg0': x.qg0_state} for x in projects], 'chain': gates, 'datasets': datasets, 'queue': queue, 'running': running, 'ai': ai_stats}}

    @app.get(f'/api/{API_VERSION}/mod/models')
    def list_models(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        from ..mod.models import ModelDefinition, Reproducibility
        from sqlalchemy import select as sa_select
        rows = list(session.execute(sa_select(ModelDefinition).where(ModelDefinition.project_id == project_id).order_by(ModelDefinition.code, ModelDefinition.version)).scalars())
        data = []
        for row in rows:
            triple = session.get(Reproducibility, row.id)
            data.append({'model_id': row.id, 'model': row.ref, 'code': row.code, 'version': row.version, 'state': row.state, 'dataset': f'{row.dataset_code}@{row.dataset_version}', 'definition_hash': row.definition_hash, 'reproducible': bool(triple and triple.marked), 'engine_ref': triple.engine_ref if triple else '', 'engine_image': triple.engine_image if triple else '', 'has_env_snapshot': bool(triple and triple.env_snapshot)})
        return {'data': data}

    @app.post(f'/api/{API_VERSION}/mod/compare')
    def compare_models(body: dict[str, Any], session=Depends(session_dep),
                       p: Principal=Depends(principal)):
        '''模型比较（MOD-04 最小版）：并列定义、参数、复现状态与关联运行。

        **不做统计判定**：OFV/AIC/BIC 与嵌套检验需要先持久化每次拟合的
        目标函数值与参数个数，本版运行记录里没有这些字段。
        因此这里只回答「两个模型哪里不一样」，不回答「哪个更好」。
        '''
        import json

        from ..mod.fits import FitResultService
        from ..mod.models import ModelDefinition, Reproducibility
        from ..run.models import RunTask

        project_id = str(body.get('project_id', ''))
        refs = body.get('models') or []
        if not isinstance(refs, list) or not 2 <= len(refs) <= 4:
            raise BusinessRule('模型比较需要选择 2–4 个模型')
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', project_id=project_id,
                  trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id,
                               trace_id=p.trace_id)

        models = []
        for ref in refs:
            row = session.get(ModelDefinition, str(ref))
            if row is None:
                code, _, version = str(ref).partition('@')
                try:
                    number = int(version)
                except ValueError:
                    number = 0
                row = session.execute(select(ModelDefinition).where(
                    ModelDefinition.project_id == project_id,
                    ModelDefinition.code == code,
                    ModelDefinition.version == number)).scalar_one_or_none()
            if row is None or row.project_id != project_id:
                raise BusinessRule(f'模型不存在或不属于该项目：{ref}')
            triple = session.get(Reproducibility, row.id)
            runs = list(session.execute(select(RunTask).where(
                RunTask.project_id == project_id,
                RunTask.model_ref == row.ref)).scalars())
            latest = FitResultService(session).latest(project_id=project_id, model_id=row.id)
            fit_statistics = {'available': latest is not None}
            if latest is not None:
                fit_statistics.update({
                    'fit_id': latest.id, 'ofv': latest.ofv,
                    'n_params': latest.n_params, 'n_obs': latest.n_obs,
                    'method': latest.method, 'engine_ref': latest.engine_ref,
                    'dataset': f'{latest.dataset_code}@{latest.dataset_version}',
                    'converged': latest.converged,
                    'experimental': latest.experimental,
                    'recorded_at': latest.created_at.isoformat() if latest.created_at else ''})
            models.append({
                'model_id': row.id, 'model': row.ref, 'name': row.name,
                'state': row.state, 'author': row.author,
                'created_at': row.created_at.isoformat() if row.created_at else '',
                'dataset': f'{row.dataset_code}@{row.dataset_version}',
                'definition_hash': row.definition_hash,
                'structure': row.structure, 'params': row.params,
                'random_effects': row.random_effects, 'covariates': row.covariates,
                'variables': row.variables, 'assumptions': row.assumptions,
                'reproducible': bool(triple and triple.marked),
                'missing': list(triple.missing) if triple else [],
                'engine_ref': triple.engine_ref if triple else '',
                'has_env_snapshot': bool(triple and triple.env_snapshot),
                'run_count': len(runs),
                'fit_statistics': fit_statistics})

        def _canonical(value: Any) -> str:
            return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)

        parameters = []
        for name in sorted({key for model in models for key in model['params']}):
            values = [model['params'].get(name) for model in models]
            present = [value for value in values if value is not None]
            parameters.append({'name': name, 'values': values,
                               'changed': len({_canonical(value) for value in present}) > 1})

        fitted = [model for model in models if model['fit_statistics']['available']]
        fit_available = bool(fitted)
        comparable = False
        delta_ofv: list[dict[str, Any]] = []
        if not fit_available:
            fit_note = ('未登记拟合结果（OFV / 参数个数 / 观测数）；'
                        '本屏只并列定义与复现状态，不做模型优劣判定')
        else:
            keys = {(item['fit_statistics']['dataset'], item['fit_statistics']['engine_ref'],
                     item['fit_statistics']['method']) for item in fitted}
            comparable = (len(fitted) >= 2 and len(keys) == 1
                          and all(item['fit_statistics']['converged'] for item in fitted))
            reference = fitted[0]
            for item in models:
                stats = item['fit_statistics']
                if not stats['available']:
                    delta_ofv.append({'model': item['model'], 'delta': None,
                                      'reason': '未登记拟合结果'})
                elif not stats['converged']:
                    delta_ofv.append({'model': item['model'], 'delta': None,
                                      'reason': '拟合未收敛'})
                elif not comparable:
                    delta_ofv.append({'model': item['model'], 'delta': None,
                                      'reason': '数据集/引擎/方法不一致'})
                else:
                    delta_ofv.append({'model': item['model'],
                                      'delta': round(stats['ofv']
                                                     - reference['fit_statistics']['ofv'], 6)})
            if len(fitted) < 2:
                fit_note = '只有一个模型登记了拟合结果，无法并列比较'
            elif not comparable:
                fit_note = '数据集、引擎或拟合方法不一致（或有未收敛结果），OFV 不可直接相减'
            else:
                fit_note = ('ΔOFV 以第一个有结果的模型为基准；'
                            '本版不做显著性判定（未确认似然口径）')
        return {'data': {
            'models': models,
            'parameters': parameters,
            'comparison': {
                'structure_changed': len({_canonical(m['structure']) for m in models}) > 1,
                'dataset_changed': len({m['dataset'] for m in models}) > 1,
                'covariates_changed': len({_canonical(m['covariates']) for m in models}) > 1,
                'variables_changed': len({_canonical(m['variables']) for m in models}) > 1,
                'fit_statistics_available': fit_available,
                'fit_comparable': comparable,
                'delta_ofv': delta_ofv,
            },
        }, 'meta': {'model_count': len(models),
                    'fit_statistics_available': fit_available,
                    'fit_comparable': comparable,
                    'fit_statistics_note': fit_note}}

    @app.post(f'/api/{API_VERSION}/mod/fits', status_code=201)
    def record_fit(body: dict[str, Any], session=Depends(session_dep),
                   p: Principal=Depends(principal)):
        '''登记一次拟合结果（MOD-04 的数据基础）。

        只收结构化事实：目标函数值、参数个数、观测数、方法、引擎与数据集。
        数据集与引擎取自模型与请求，比较时据此判断能不能直接相减。
        '''
        from ..mod.fits import FitResultService

        project_id = str(body.get('project_id', ''))
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.model.write', project_id=project_id,
                  trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id,
                               trace_id=p.trace_id)
        try:
            fit = FitResultService(session).record(
                project_id=project_id, model=str(body.get('model') or body.get('model_id') or ''),
                ofv=body.get('ofv'), n_params=body.get('n_params', 0),
                n_obs=body.get('n_obs', 0), actor=p.user_id,
                method=body.get('method', 'FO'), engine_ref=body.get('engine_ref', ''),
                converged=bool(body.get('converged', True)),
                experimental=bool(body.get('experimental', False)),
                source_task_id=body.get('source_task_id', ''), note=body.get('note', ''),
                dataset_code=body.get('dataset_code'),
                dataset_version=body.get('dataset_version'),
                trace_id=p.trace_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'fit_id': fit.id, 'model': fit.model_ref, 'ofv': fit.ofv,
                         'n_params': fit.n_params, 'n_obs': fit.n_obs,
                         'method': fit.method, 'dataset': f'{fit.dataset_code}@{fit.dataset_version}',
                         'engine_ref': fit.engine_ref, 'converged': fit.converged}}

    @app.get(f'/api/{API_VERSION}/mod/fits')
    def list_fits(project_id: str=Query(...), model_id: str=Query(default=''),
                  session=Depends(session_dep), p: Principal=Depends(principal)):
        '''拟合结果列表：按时间倒序，可按模型过滤。'''
        from ..mod.fits import FitResultService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', project_id=project_id,
                  trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id,
                               trace_id=p.trace_id)
        rows = FitResultService(session).list(project_id=project_id, model_id=model_id)
        return {'data': [{'fit_id': row.id, 'model': row.model_ref, 'model_id': row.model_id,
                          'ofv': row.ofv, 'n_params': row.n_params, 'n_obs': row.n_obs,
                          'method': row.method, 'engine_ref': row.engine_ref,
                          'dataset': f'{row.dataset_code}@{row.dataset_version}',
                          'converged': row.converged, 'experimental': row.experimental,
                          'note': row.note, 'created_by': row.created_by,
                          'created_at': row.created_at.isoformat() if row.created_at else ''}
                         for row in rows],
                'meta': {'count': len(rows)}}

    @app.get(f'/api/{API_VERSION}/rep/reports')
    def list_reports(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='rep.report.read', project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        from ..rep.models import Report
        from sqlalchemy import select as sa_select
        rows = list(session.execute(sa_select(Report).where(Report.project_id == project_id).order_by(Report.version)).scalars())
        # 早先这里的 fields / ai_sections 是常量 0（空集合与空列表各算了一遍），
        # 界面上「AI 起草段落」永远显示 0——审批人因此看不到未定稿的段落。
        # 另外不要再按「有 values 且有 sections」过滤：没有章节的报告也是合法报告。
        return {'data': [{'report_id': r.id, 'version': r.version, 'state': r.state,
                          'content_hash': r.content_hash, 'supersedes': r.supersedes,
                          'template_version': r.template_version, 'author': r.author,
                          'source_run_id': r.source_run_id,
                          'created_at': r.created_at.isoformat() if r.created_at else '',
                          'approved_at': r.approved_at.isoformat() if r.approved_at else '',
                          'fields': len(r.values),
                          'ai_sections': sum(1 for s in r.sections if s.get('ai_drafted')),
                          'ai_pending': sum(1 for s in r.sections
                                            if s.get('ai_drafted') and not s.get('finalized'))}
                         for r in rows]}

    @app.post(f'/api/{API_VERSION}/ana/nlme/fit')
    def nlme_fit(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''用 C++ 内核拟合群体清除率 CL。

        默认 FO 口径（恢复性研究：偏差 +1.00%、RMSE 10.3%、±20% 内 96%）。
        FOCE（Laplace）尚未与外部参考实现对照，**默认拒绝**，须显式 allow_experimental_foce；内部恢复性研究偏差 +0.77%、与 FO 相当。

        可选自动登记：请求带 `project_id` 与 `model`（ID 或 CODE@VERSION）时，
        拟合成功后把 OFV/参数个数/观测数写入 mod_fit_result，供模型比较直接使用。
        登记失败不会吞掉拟合结果——返回 `fit_recorded=false` 与原因。
        '''

        from ..ana.nlme import KERNEL_ACTIVE, NlmeConfig, fit_cl
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        project_id = str(body.get('project_id', ''))
        model_ref = str(body.get('model') or body.get('model_id') or '')
        if model_ref:
            if not project_id:
                raise BusinessRule('自动登记拟合结果需要同时提供 project_id 与模型')
            gov.check(user_id=p.user_id, capability='mod.model.write', project_id=project_id,
                      trace_id=p.trace_id)
        try:
            config = NlmeConfig(**body.get('config', {}))
        except TypeError as exc:
            raise PlatformError(f'拟合配置字段不合法：{exc}') from exc
        try:
            result = fit_cl(body.get('subjects', []), config, laplace=bool(body.get('laplace', False)), allow_experimental_foce=bool(body.get('allow_experimental_foce', False)))
        except PermissionError as exc:
            raise BusinessRule(str(exc)) from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        data = {'cl': result.cl, 'ofv': result.ofv, 'iterations': result.iterations, 'converged': result.converged, 'all_inner_converged': result.all_inner_converged, 'experimental': result.experimental, 'subjects': result.subjects, 'notes': result.notes,
                'cl_se': result.cl_se, 'cl_rse': result.cl_rse}
        # 残差逐点给：这一屏要能画「残差 vs 时间 / vs 预测」，只给汇总数字画不出来
        try:
            from ..ana.nlme_residuals import cwres_for_cl_fit
            residual = cwres_for_cl_fit(body.get('subjects', []), config, result,
                                        laplace=bool(body.get('laplace', False)))
            data['residuals'] = {
                'available': True, 'mean': residual.cwres_mean, 'sd': residual.cwres_sd,
                'n_obs': residual.n_obs, 'n_subjects': residual.n_subjects,
                'n_outliers': residual.n_outliers,
                'points': [{'time': item.time, 'obs': item.obs,
                            'pred': item.pred_individual,
                            'pred_population': item.pred_population,
                            'cwres': item.cwres} for item in residual.points[:2000]],
                'notes': residual.notes}
        except (ValueError, PermissionError) as exc:
            data['residuals'] = {'available': False, 'points': [], 'notes': [str(exc)]}
        if model_ref:
            from ..mod.fits import FitResultService
            subjects = body.get('subjects', [])
            n_obs = sum(len(item.get('obs') or item.get('times') or [])
                        for item in subjects if isinstance(item, dict))
            try:
                fit = FitResultService(session).record(
                    project_id=project_id, model=model_ref, ofv=result.ofv,
                    n_params=1,     # 本版内核只估 CL 一个参数
                    n_obs=n_obs, actor=p.user_id,
                    method='FOCE' if body.get('laplace') else 'FO',
                    engine_ref='nlme@1.0.0', converged=result.converged,
                    experimental=result.experimental,
                    source_task_id=str(body.get('task_id', '')),
                    note=(f'由 /ana/nlme/fit 自动登记；内核 '
                          f'{"可用" if KERNEL_ACTIVE else "不可用"}；个体数 {len(subjects)}'),
                    dataset_code=body.get('dataset_code'),
                    dataset_version=body.get('dataset_version'),
                    trace_id=p.trace_id)
                data['fit_id'] = fit.id
                data['fit_recorded'] = True
            except PlatformError as exc:
                # 拟合已经跑完：登记失败只标注，不把结果丢掉
                data['fit_recorded'] = False
                data['fit_error'] = str(exc)
        return {'data': data}

    @app.post(f'/api/{API_VERSION}/ana/nlme/diagnostics')
    def nlme_diagnostics(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''先做多参数拟合，再给 bootstrap 置信区间与 VPC 预测检查。

        为什么单开一个端点：点估计回答不了「这个 CL 有多不确定」「模型预测包不包得住实测」。
        两个诊断都要重算很多次，调用方需要能限次，所以次数上限写在这里（bandwidth 也是成本）。
        '''

        from ..ana.nlme import NlmeMultiConfig, fit_clvka
        from ..ana.nlme_diagnostics import (BootstrapConfig, VpcConfig, bootstrap_ci,
                                            clamp_bootstrap_replicates, clamp_vpc_simulations,
                                            vpc)
        from ..ana.nlme_standard_errors import standard_errors
        from ..ana.nlme_residuals import cwres as compute_cwres

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        subjects = body.get('subjects', [])
        try:
            config = NlmeMultiConfig(**body.get('config', {}))
        except TypeError as exc:
            raise PlatformError(f'拟合配置字段不合法：{exc}') from exc
        boot = body.get('bootstrap', {}) or {}
        vpc_cfg = body.get('vpc', {}) or {}
        replicates = clamp_bootstrap_replicates(boot.get('replicates', 100))
        n_sim = clamp_vpc_simulations(vpc_cfg.get('n_sim', 300))
        try:
            fit = fit_clvka(subjects, config)
            interval = bootstrap_ci(subjects, config,
                                    boot=BootstrapConfig(replicates=replicates,
                                                         seed=int(boot.get('seed', 20261019))),
                                    base_fit=fit)
            check = vpc(subjects, fit, config,
                        vpc_config=VpcConfig(n_sim=n_sim, seed=int(vpc_cfg.get('seed', 20261019))))
        except PermissionError as exc:
            raise BusinessRule(str(exc)) from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc

        # 标准误单独兜：算不出来不该拖垮区间与预测检查，但要如实说明为什么没有
        try:
            errors = standard_errors(subjects, config, fit=fit)
            se_block = {'available': errors.usable,
                        'se': errors.se, 'rse': errors.rse,
                        'step': errors.step, 'notes': errors.notes}
        except (ValueError, PermissionError) as exc:
            se_block = {'available': False, 'se': {}, 'rse': {}, 'notes': [str(exc)]}

        # 残差同样单独兜：它回答「哪几个点不对」，失败不该让区间也拿不到
        try:
            residual = compute_cwres(subjects, config, fit=fit, laplace=bool(body.get('laplace', False)),
                                     allow_experimental_foce=bool(body.get('allow_experimental_foce', False)))
            points = residual.points[:2000]
            residual_block = {'available': True, 'mean': residual.cwres_mean,
                              'sd': residual.cwres_sd, 'n_obs': residual.n_obs,
                              'n_subjects': residual.n_subjects,
                              'n_outliers': residual.n_outliers,
                              'truncated': len(residual.points) > len(points),
                              'points': [{'subject': item.subject, 'time': item.time,
                                          'obs': item.obs, 'pred': item.pred_individual,
                                          'pred_population': item.pred_population,
                                          'cwres': item.cwres, 'iwres': item.iwres}
                                         for item in points],
                              'notes': residual.notes}
        except (ValueError, PermissionError) as exc:
            residual_block = {'available': False, 'points': [], 'notes': [str(exc)]}
        return {'data': {
            'fit': {'cl': fit.cl, 'v': fit.v, 'ka': fit.ka, 'ofv': fit.ofv,
                    'converged': fit.converged, 'estimated': list(fit.estimated)},
            'standard_errors': se_block,
            'residuals': residual_block,
            'bootstrap': {'estimates': interval.estimates,
                          'ci': {name: list(bounds) for name, bounds in interval.ci.items()},
                          'replicates': interval.replicates, 'n_success': interval.n_success,
                          'n_failed': interval.n_failed, 'notes': interval.notes},
            'vpc': {'overall_coverage': check.overall_coverage, 'n_sim': check.n_sim,
                    'pi': check.pi,
                    'bins': [{'label': item.label, 'n_observed': item.n_observed,
                              'observed': item.observed, 'simulated': item.simulated,
                              'coverage': item.coverage} for item in check.bins],
                    'notes': check.notes}}}

    @app.post(f'/api/{API_VERSION}/ana/nlme/covariates')
    def nlme_covariates(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''协变量筛查：一次只加一个，按 OFV 降幅排序，给幂次与 p 值。

        为什么单开端点：筛查要跑多次拟合，和区间/预测检查不是一回事；
        放在诊断里会把「只想看残差」的调用拖慢，也不方便只筛一部分候选。
        '''

        from ..ana.nlme import NlmeMultiConfig
        from ..ana.nlme_covariates import screen_covariates

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        subjects = body.get('subjects', [])
        try:
            config = NlmeMultiConfig(**body.get('config', {}))
        except TypeError as exc:
            raise PlatformError(f'拟合配置字段不合法：{exc}') from exc
        names = body.get('covariates')
        if names is not None and not isinstance(names, list):
            raise BusinessRule('covariates 必须是协变量名数组')
        try:
            result = screen_covariates(
                subjects, config, names=names,
                laplace=bool(body.get('laplace', False)),
                allow_experimental_foce=bool(body.get('allow_experimental_foce', False)))
        except PermissionError as exc:
            raise BusinessRule(str(exc)) from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {
            'base_ofv': result.base_ofv, 'n_subjects': result.n_subjects,
            'alpha': result.alpha,
            'candidates': [{'name': item.name, 'exponent': item.exponent,
                            'delta_ofv': item.delta_ofv, 'p_value': item.p_value,
                            'significant': item.significant,
                            'significant_bonferroni': item.significant_bonferroni,
                            'direction': item.direction} for item in result.candidates],
            'skipped': result.skipped, 'notes': result.notes}}

    @app.post(f'/api/{API_VERSION}/ana/nlme/npde')
    def nlme_npde(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''NPDE：按模拟分布给每个观测点打分（含个体内去相关）。

        与 CWRES 的区别：CWRES 走线性化近似，NPDE 直接比模拟分布；
        代价是要模拟很多次，所以次数上限写在这里（与诊断端点的做法一致）。
        '''

        from ..ana.nlme import NlmeMultiConfig
        from ..ana.nlme_npde import npde as compute_npde

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        subjects = body.get('subjects', [])
        try:
            config = NlmeMultiConfig(**body.get('config', {}))
        except TypeError as exc:
            raise PlatformError(f'拟合配置字段不合法：{exc}') from exc
        n_sim = max(50, min(int(body.get('n_sim', 200)), 2000))
        try:
            result = compute_npde(subjects, config, n_sim=n_sim,
                                  seed=int(body.get('seed', 20261025)),
                                  laplace=bool(body.get('laplace', False)),
                                  allow_experimental_foce=bool(body.get('allow_experimental_foce', False)))
        except PermissionError as exc:
            raise BusinessRule(str(exc)) from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {
            'mean': result.mean, 'variance': result.variance,
            'n_obs': result.n_obs, 'n_subjects': result.n_subjects,
            'n_sim': result.n_sim, 'outliers': result.outliers,
            'within_subject_correlation': result.within_subject_correlation,
            'points': [{'subject': item.subject, 'time': item.time, 'obs': item.obs,
                        'pred': item.pred, 'pd': item.pd, 'npde': item.npde}
                       for item in result.points[:2000]],
            'truncated': len(result.points) > 2000,
            'notes': result.notes}}

    @app.get(f'/api/{API_VERSION}/gov/quality/overview')
    def quality_overview(project_id: str=Query(...), session=Depends(session_dep),
                         p: Principal=Depends(principal)):
        '''每道质量门：判据、当前状态、缺什么、最近一次动作。

        链路条只回答「到没到」，卡住的人真正想知道的是「缺哪一条证据、谁退回来的」。
        这里一次把八道门摊开，空的门也列出来——看不见的门会被忘掉。
        '''
        from sqlalchemy import select as sa_select
        from ..dat.models import DatasetVersion
        from ..gov.quality import GATES, GateRecord
        from ..rep.models import Report

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.gate.read',
                  project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)

        object_ids = {project_id}
        object_ids.update(row.ref for row in session.execute(
            sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id)).scalars())
        object_ids.update(row.ref for row in session.execute(
            sa_select(Report).where(Report.project_id == project_id)).scalars())

        records = list(session.execute(
            sa_select(GateRecord).where(GateRecord.object_id.in_(object_ids))).scalars())
        by_gate: dict[str, list] = {}
        for record in records:
            by_gate.setdefault(record.gate, []).append(record)

        data = []
        for gate, meta in GATES.items():
            rows = sorted(by_gate.get(gate, []),
                          key=lambda row: row.updated_at or row.created_at, reverse=True)
            released = [row for row in rows if row.state == '已放行']
            latest = rows[0] if rows else None
            data.append({
                'gate': gate,
                'name': meta['name'],
                'criteria': list(meta['criteria']),
                'state': '已放行' if released else (latest.state if latest else '未开始'),
                'released': len(released),
                'records': len(rows),
                'missing': list(latest.missing) if latest else [],
                'evidence': dict(latest.evidence) if latest else {},
                'history': list(latest.opinions[-5:]) if latest else [],
                'object': (f'{latest.object_type}:{latest.object_id}@{latest.object_version}'
                           if latest else ''),
                'updated_at': latest.updated_at.isoformat() if latest and latest.updated_at else '',
            })
        return {'data': data,
                'meta': {'project_id': project_id, 'total': len(data),
                         'released': sum(1 for item in data if item['state'] == '已放行')}}

    @app.get(f'/api/{API_VERSION}/gov/quality/records')
    def quality_records(project_id: str=Query(...), gate: str=Query(default=''), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''返回该项目的质量门记录与对应签署，供「四眼与签署」一屏展示。

        签署的四个要素必须能看到：身份（signer）、时间戳（signed_at）、
        内容哈希（content_hash）、意图（meaning）。缺任何一项，签署在法律意义上都不成立。
        '''

        from ..gov.quality import GateRecord, Signature
        from sqlalchemy import select as sa_select
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.gate.read', project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        from ..dat.models import DatasetVersion
        dataset_refs = [row.ref for row in session.execute(sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id)).scalars()]
        object_ids = [project_id, *dataset_refs]
        query = sa_select(GateRecord).where(GateRecord.object_id.in_(object_ids))
        if gate:
            query = query.where(GateRecord.gate == gate)
        records = list(session.execute(query.order_by(GateRecord.gate, GateRecord.updated_at)).scalars())

        from ..gov.quality import content_hash

        data = []
        for record in records:
            signatures = list(session.execute(sa_select(Signature).where(Signature.object_type == record.object_type, Signature.object_id == record.object_id, Signature.gate == record.gate) if hasattr(Signature, 'gate') else sa_select(Signature).where(Signature.object_type == record.object_type, Signature.object_id == record.object_id)).scalars())
            # 有效性必须重算，不能只看 revoked（P0-4）。
            # 签署绑的是 {"gate","entity_hash","evidence"}；门记录内容一改，哈希就对不上，
            # 此时界面若还显示「有效」，等于把「签的是旧版本」说成「现在仍然算数」。
            expected = content_hash({'gate': record.gate, 'entity_hash': record.entity_hash,
                                     'evidence': record.evidence})
            seals = []
            for s in signatures:
                if s.revoked:
                    validity, invalid_reason = '已撤销', '签署已被撤销'
                elif s.content_hash != expected:
                    validity = '内容已变更'
                    invalid_reason = '门记录内容在签署后被修改，此签署绑定的是旧版本'
                else:
                    validity, invalid_reason = '有效', ''
                seals.append({'signer': s.signer_id, 'name': s.signer_name, 'meaning': s.meaning,
                              'signed_at': s.signed_at.isoformat() if s.signed_at else '',
                              'content_hash': s.content_hash, 'revoked': bool(s.revoked),
                              'reason': s.reason, 'valid': validity == '有效',
                              'validity': validity, 'invalid_reason': invalid_reason})
            data.append({'gate': record.gate, 'state': record.state, 'object': f'{record.object_type}:{record.object_id}@{record.object_version}', 'author': record.author, 'reviewer': record.reviewer, 'approver': record.approver, 'opinions': record.opinions, 'entity_hash': record.entity_hash, 'missing': record.missing, 'updated_at': record.updated_at.isoformat() if record.updated_at else '', 'released_at': record.released_at.isoformat() if record.released_at else '', 'signatures': seals})
            continue
        return {'data': data, 'meta': {'count': len(data), 'gate_filter': gate}}

    @app.get(f'/api/{API_VERSION}/engine/catalog')
    def engine_catalog(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''已注册引擎的目录（含能力声明与验证状态）。需要 run.task.read。'''

        from ..engine.registry import default_registry
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.read', trace_id=p.trace_id)
        registry = default_registry()
        entries = []
        for ref, entry in sorted(registry._entries.items()):
            entries.append({'engine': ref, 'engine_code': entry.manifest.engine_code, 'version': entry.manifest.version, 'task_types': list(entry.manifest.supported_task_types), 'capability': entry.manifest.capability, 'kernel_build': entry.manifest.kernel_build, 'resource': entry.manifest.resource_profile, 'verified': entry.verified, 'disabled': entry.disabled})
        return {'data': entries, 'meta': {'count': len(entries)}}

    @app.post(f'/api/{API_VERSION}/engine/tasks')
    def engine_dispatch(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''按统一任务接口调度一次引擎任务。需要 run.task.submit。

        调度会写一条审计（engine.dispatch）。失败不外抛：返回结构化 TaskResult。
        '''

        from ..engine.contracts import ContractError, TaskSpec
        from ..engine.registry import default_registry
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.submit', trace_id=p.trace_id)
        try:
            task = TaskSpec(task_id=body.get('task_id', ''), task_type=body.get('task_type', ''), engine_ref=body.get('engine_ref', ''), dataset_ref=body.get('dataset_ref', 'adhoc'), params=body.get('params', {}) or {}, seed=body.get('seed'), priority=body.get('priority', '生产'))
            task.validate()
        except ContractError as exc:
            raise BusinessRule(str(exc)) from exc
        registry = default_registry()
        try:
            result = registry.dispatch(task, session=session, actor=p.user_id)
        except ContractError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'task_id': result.task_id, 'status': result.status,
                         'parameters': result.parameters, 'diagnostics': result.diagnostics,
                         'warnings': result.warnings,
                         'reproducibility': result.reproducibility.as_dict() if result.reproducibility else None}}

    @app.get(f'/api/{API_VERSION}/dat/datasets')
    def list_datasets(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''列出项目下的数据集版本（控制台需要枚举，不能把数据集代码写死在界面里）。'''

        from ..dat.models import DatasetVersion
        from sqlalchemy import select as sa_select
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='dat.dataset.read', project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        rows = session.execute(sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id).order_by(DatasetVersion.dataset_code, DatasetVersion.version)).scalars()
        return {'data': [{'dataset': row.ref, 'code': row.dataset_code, 'version': row.version, 'layer': row.layer, 'locked': row.locked, 'created_by': row.created_by, 'object_key': '', 'sha256': '', 'mapping_version': ''} for row in rows if row.source_object_key and row.source_sha256 and row.mapping_version]}

    # ---------------- 导入映射向导 /api/v1/ext/mapping ----------------

    # 状态机在领域层是英文常量；界面要中文。翻译放在接口层这一处，
    # 免得到时候前端各写各的对照表，两边慢慢对不上。
    _MAPPING_STATUS_TEXT = {'draft': '草稿', 'reviewed': '已复核', 'effective': '生效'}

    def _mapping_status(status: str) -> str:
        return _MAPPING_STATUS_TEXT.get(status, status)


    @app.get(f'/api/{API_VERSION}/ext/mapping/catalog')
    def mapping_catalog(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''目标变量目录与受控术语集：界面要靠它做下拉，不能把变量名写死在前端。'''
        from ..ext.mapping import CONTROLLED_TERM_REQUIRED, VARIABLE_CATALOG, term_sets
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.write', trace_id=p.trace_id)
        return {'data': {'variables': [{'name': name, 'label': meta.get('label', ''),
                                        'requires_terms': name in CONTROLLED_TERM_REQUIRED}
                                       for name, meta in VARIABLE_CATALOG.items()],
                         'term_sets': term_sets()}}

    @app.get(f'/api/{API_VERSION}/ext/mapping/candidates')
    def mapping_candidates(columns: str=Query(...), target_standard: str=Query(default='SDTM'),
                           session=Depends(session_dep), p: Principal=Depends(principal)):
        '''按源列名给候选映射与依据（columns 用逗号分隔）。

        真实数据的列名不会刚好叫 TIME/CONC，没有这一步就只能用演示数据。
        '''
        from ..ext.mapping import MappingService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.write', trace_id=p.trace_id)
        names = [item.strip() for item in columns.split(',') if item.strip()]
        if not names:
            raise BusinessRule('columns 不能为空')
        try:
            suggestions = MappingService.suggest_candidates(names, target_standard)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': suggestions, 'meta': {'target_standard': target_standard,
                                              'count': len(suggestions)}}

    @app.get(f'/api/{API_VERSION}/ext/mapping/rulesets')
    def mapping_rulesets(project_id: str=Query(...), target_standard: str=Query(default='SDTM'),
                         session=Depends(session_dep), p: Principal=Depends(principal)):
        '''列出该项目的映射版本，并指出当前生效的是哪一版。'''
        from sqlalchemy import select as sa_select
        from ..ext.mapping import MappingRuleSet, MappingService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.write', trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        service = MappingService(session)
        rows = list(session.execute(
            sa_select(MappingRuleSet).where(MappingRuleSet.project_id == project_id,
                                            MappingRuleSet.target_standard == target_standard)
            .order_by(MappingRuleSet.version.desc())).scalars())
        effective = service.effective(project_id=project_id, target_standard=target_standard)
        return {'data': [{'id': row.id, 'ref': row.ref, 'version': row.version,
                          'status': row.status, 'author': row.author,
                          'reviewer': row.reviewer, 'status_text': _mapping_status(row.status)} for row in rows],
                'meta': {'effective': effective.ref if effective else '',
                         'count': len(rows)}}

    @app.post(f'/api/{API_VERSION}/ext/mapping/rulesets', status_code=201)
    def mapping_draft(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''起草映射规则集。受控术语必须绑定；一源多目标必须逐条写 justification。'''
        from ..ext.mapping import MappingService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.write', trace_id=p.trace_id)
        project_id = str(body.get('project_id', '')).strip()
        if not project_id:
            raise BusinessRule('需要 project_id')
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        try:
            ruleset = MappingService(session).draft(
                project_id=project_id,
                target_standard=str(body.get('target_standard', 'SDTM')),
                rules=body.get('rules', []),
                author=p.user_id, trace_id=p.trace_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'id': ruleset.id, 'ref': ruleset.ref, 'version': ruleset.version,
                         'status': ruleset.status, 'status_text': _mapping_status(ruleset.status)}}

    @app.post(f'/api/{API_VERSION}/ext/mapping/rulesets/{{ruleset_id}}/review')
    def mapping_review(ruleset_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''复核：编制人不得复核自己起草的规则（四眼）。'''
        from ..ext.mapping import MappingService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.review', trace_id=p.trace_id)
        try:
            ruleset = MappingService(session).review(ruleset_id=ruleset_id, reviewer=p.user_id,
                                                     trace_id=p.trace_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'id': ruleset.id, 'ref': ruleset.ref, 'status': ruleset.status, 'status_text': _mapping_status(ruleset.status)}}

    @app.post(f'/api/{API_VERSION}/ext/mapping/rulesets/{{ruleset_id}}/publish')
    def mapping_publish(ruleset_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''生效：未经复核一律拒绝（验收②）。'''
        from ..ext.mapping import MappingService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.publish', trace_id=p.trace_id)
        try:
            ruleset = MappingService(session).publish(ruleset_id=ruleset_id, actor=p.user_id,
                                                      trace_id=p.trace_id)
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': {'id': ruleset.id, 'ref': ruleset.ref, 'status': ruleset.status, 'status_text': _mapping_status(ruleset.status)}}

    @app.post(f'/api/{API_VERSION}/ext/mapping/rulesets/{{ruleset_id}}/preview')
    def mapping_preview(ruleset_id: str, body: dict, session=Depends(session_dep),
                        p: Principal=Depends(principal)):
        '''拿几行真实数据试映射：返回目标形状、未映射列与受控术语违规。'''
        from ..ext.mapping import MappingService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.mapping.write', trace_id=p.trace_id)
        rows = body.get('rows', [])
        if not isinstance(rows, list) or not rows:
            raise BusinessRule('需要至少一行数据做预览')
        try:
            outcome = MappingService(session).preview(ruleset_id=ruleset_id, rows=rows,
                                                      limit=int(body.get('limit', 5)))
        except PlatformError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': outcome}

    @app.post(f'/api/{API_VERSION}/ext/imports/upload', status_code=201)
    def upload_import(body: dict[str, Any], session=Depends(session_dep), p: Principal=Depends(principal)):
        '''浏览器上传入口：base64 内容 → 落盘 → 走既有导入服务。

        为什么需要它：`POST /ext/imports` 只接受**服务端路径**，浏览器给不了；
        这里把内容落到服务端暂存目录再调用同一个导入服务，保证导入逻辑只有一份。
        文件名只取基名，防止路径穿越；内容按 sha256 校验（导入服务会再算一次）。
        '''

        import base64
        import binascii
        from pathlib import Path as _Path
        from ..ext.service import ImportService
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ext.import', trace_id=p.trace_id)
        filename = str(body.get('filename', '')).strip()
        content = body.get('content_base64', '')
        if not filename or not content:
            raise BusinessRule('上传需要 filename 与 content_base64')
        safe_name = _Path(filename).name
        if not safe_name or safe_name in ('.', '..'):
            raise BusinessRule('文件名不合法')
        try:
            raw = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise BusinessRule(f'内容不是合法的 base64：{exc}') from exc
        if not raw:
            raise BusinessRule('上传内容为空')
        if len(raw) > 67108864:
            raise BusinessRule('单个文件上限 64MB')
        inbox = _Path('.data') / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        target = inbox / f'{p.user_id}-{safe_name}'
        target.write_bytes(raw)
        record = ImportService(session, default_store()).import_file(project_id=body['project_id'], path=str(target), actor=p.user_id, kind=body.get('kind'), trace_id=p.trace_id)
        return {'data': {'import_id': record.id, 'status': record.status, 'sha256': record.sha256, 'object_key': record.object_key, 'object_version': record.object_version, 'filename': safe_name, 'bytes': len(raw)}}

    @app.get(f'/api/{API_VERSION}/rep/reports/{{report_id}}/signatures')
    def report_signatures(report_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''报告上的电子签名及其**当前有效性**。

        有效性不是"有没有记录"，而是"签名时绑定的内容哈希，是否仍等于此刻的内容哈希"。
        内容改过（含更正版本、Run 结果更新）→ 签名失效（§11.70）。这一点必须由服务端算，
        不能让界面自己猜。
        '''

        from ..gov.quality import QualityGateService, Signature
        from ..rep.models import Report
        from sqlalchemy import select as sa_select
        gov = GovernanceService(session)
        report = session.get(Report, report_id)
        if report is None:
            raise BusinessRule(f'报告不存在：{report_id}')
        gov.check(user_id=p.user_id, capability='rep.report.read', project_id=report.project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=report.project_id, trace_id=p.trace_id)
        current_hash = report.content_hash
        signed_content = {'values': report.values, 'sections': report.sections, 'template': report.template_version, 'version': report.version}
        service = QualityGateService(session)
        rows = session.execute(sa_select(Signature).where(Signature.object_type == 'report', Signature.object_id == report_id)).scalars()
        from ..gov.quality import GateRecord
        data = []
        gate_records = {gr.gate: gr for gr in session.execute(sa_select(GateRecord).where(GateRecord.object_type == 'report', GateRecord.object_id == report_id)).scalars()}
        for sig in rows:
            if '双签' in (sig.meaning or ''):
                gate_code = next((code for code in gate_records if sig.meaning or sig.meaning in ''), '')
                record = gate_records.get(gate_code)
                content = {'gate': record.gate, 'entity_hash': record.entity_hash, 'evidence': record.evidence} if record else signed_content
            else:
                content = signed_content
            valid, reason = service.verify(sig.id, content=content)
            data.append({'signature_id': sig.id, 'signer': sig.signer_id, 'name': sig.signer_name, 'meaning': sig.meaning, 'signed_at': sig.signed_at.isoformat() if sig.signed_at else '', 'content_hash': sig.content_hash, 'revoked': bool(sig.revoked), 'valid': bool(valid), 'invalid_reason': '' if valid else reason, 'scope': 'gate' if '双签' in (sig.meaning or '') else 'report'})
            continue
        return {'data': data, 'meta': {'report_id': report_id, 'current_hash': current_hash, 'state': report.state, 'version': report.version}}

    @app.post(f'/api/{API_VERSION}/ai/reproduce/extract')
    def reproduce_extract(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''从论文文本抽取算法/数据源/报告指标。抽不到的一律进 missing，不编造。'''

        from ..ai.reproduce import extract_paper
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        try:
            paper = extract_paper(body.get('text', ''))
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': paper.as_dict()}

    @app.post(f'/api/{API_VERSION}/ai/reproduce/compare')
    def reproduce_compare(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''把论文报告值与本次计算值并列；超容差就判未复现并给原因。

        **不联网下载数据集**：数据来源由调用方通过正规导入流程落库后，把哈希传进来即可。
        这样"复现"这件事不会顺手把任意 URL 拉进受控环境。
        '''

        from ..ai.reproduce import PaperRecord, compare_and_record
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        reported = body.get('reported') or {}
        if not reported:
            raise BusinessRule('缺少论文报告值：没有比对基准就无法判定复现')
        paper = PaperRecord(algorithms=list(body.get('algorithms', [])), reported={k: float(v) for k, v in reported.items()})
        record = compare_and_record(paper=paper, computed={k: float(v) for k, v in (body.get('computed') or {}).items()}, engine_ref=body.get('engine_ref', ''), kernel_build=body.get('kernel_build', ''), dataset_hash=body.get('dataset_hash', ''), seed=body.get('seed'), tolerance=float(body.get('tolerance', 0.1)))
        return {'data': {'reproduced': record.reproduced, 'deviations': record.deviations, 'reasons': record.reasons, 'algorithm': record.algorithm, 'fingerprint': record.fingerprint, 'engine_ref': record.engine_ref, 'kernel_build': record.kernel_build, 'dataset_hash': record.dataset_hash}}

    @app.post(f'/api/{API_VERSION}/ai/reproduce/extract-llm')
    def reproduce_extract_llm(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''规则抽取 + LLM 补缺。LLM 不可用或输出不合规时**明确失败**，不静默退回规则。

        项目上下文用于 AI 调用留痕（ai_call）与出站策略判定。
        '''

        from ..ai.gateway import AiGateway
        from ..ai.reproduce import LlmExtractionError, extract_paper_with_llm
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        project_id = body.get('project_id', '')
        if not project_id:
            raise BusinessRule('缺少 project_id：AI 调用必须能追溯到项目')
        gateway = AiGateway(session)
        try:
            paper = extract_paper_with_llm(body.get('text', ''), gateway=gateway, project_id=project_id, caller=p.user_id, model_id=body.get('model_id', 'deepseek-chat'), data_class=body.get('data_class', '公开'), trace_id=p.trace_id)
        except LlmExtractionError as exc:
            raise BusinessRule(f'LLM 抽取失败：{exc}（如需可改用规则抽取接口）') from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': paper.as_dict()}

    @app.post(f'/api/{API_VERSION}/ai/reproduce/run')
    def reproduce_run(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''一条龙复现：论文文本 → 引擎调度 → 指标对齐 → 比对 → 指纹。

        rows 必须来自已落库数据（界面从预览接口取），**接口不下载任何 URL**。
        '''

        from ..ai.reproduce import run_reproduction
        from ..engine.registry import default_registry
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        rows = body.get('rows') or []
        if not rows:
            raise BusinessRule('缺少数据行：复现必须基于已落库的数据，接口不会去下载')
        try:
            outcome = run_reproduction(text=body.get('text', ''), rows=rows, engine_ref=body.get('engine_ref', 'nca@1.0.0'), registry=default_registry(), project_id=p.user_id, dataset_ref=body.get('dataset_ref', ''), dataset_hash=body.get('dataset_hash', ''), seed=body.get('seed'), tolerance=float(body.get('tolerance', 0.1)))
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        return {'data': outcome}

    @app.post(f'/api/{API_VERSION}/ai/reproduce/auto')
    def reproduce_auto(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''一份报告进，剩下的自动跑：抽字段 → 认表取数 → 调引擎 → 比对 → 结论与缺口。

        与 `/ai/reproduce/run` 的区别：那边要调用方先把 rows 准备好，这边连表都自己认。
        认不出来就停在「数据」这一步并说明还差什么，不硬凑结果。
        '''

        import base64
        from ..ai.auto import auto_reproduce, summarise
        from ..ai.pdf import PdfExtractionError, extract_text
        from ..engine.registry import default_registry

        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        text = str(body.get('text') or '')
        if body.get('content_base64'):
            try:
                raw = base64.b64decode(body['content_base64'])
                text = extract_text(raw)
            except (PdfExtractionError, ValueError) as exc:
                raise BusinessRule(f'PDF 抽取失败：{exc}') from exc
        if not text.strip():
            raise BusinessRule('缺少报告文本：给 text 或 content_base64')
        try:
            outcome = auto_reproduce(text=text, registry=default_registry(),
                                     project_id=p.user_id,
                                     engine_ref=body.get('engine_ref', 'nca@1.0.0'),
                                     dataset_ref=body.get('dataset_ref', ''),
                                     tolerance=float(body.get('tolerance', 0.1)),
                                     seed=body.get('seed'))
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        from ..ai.reproduce_record import record_reproduction, to_markdown
        record_reproduction(gov.audit, outcome, actor=p.user_id, trace_id=p.trace_id)
        payload = {**outcome, 'summary': summarise(outcome),
                   'record_markdown': to_markdown(outcome)}

        # 自动化的边界在这儿：能替你把材料备齐，不能替你签字。
        if body.get('open_gate'):
            from ..gov.quality import QualityGateService
            from ..rep.from_reproduction import fingerprint_of
            fingerprint = fingerprint_of(outcome)
            gates = QualityGateService(session)
            record = gates.open_gate(
                gate='QG5', object_type='paper_reproduction', object_id=fingerprint,
                author=p.user_id,
                evidence={'对照 SAP 的结论': summarise(outcome),
                          '偏离清单': '、'.join(
                              f'{name} {100 * value:+.1f}%'
                              for name, value in (outcome.get('reproduction') or {}
                                                  ).get('deviations', {}).items()) or '无'},
                trace_id=p.trace_id)
            payload['gate'] = {'id': record.id, 'ref': record.ref,
                               'state': record.state,
                               'note': '已开 QG5：复核签署需人工填写后提交放行'}
        if body.get('file_report'):
            from ..rep.service import ReportService
            try:
                report = ReportService(session).generate_reproduction(
                    project_id=body['project_id'], template_version='REPRO-1',
                    outcome=outcome, actor=p.user_id, trace_id=p.trace_id)
            except Exception as exc:                    # noqa: BLE001 未放行是预期分支
                raise BusinessRule(f'报告未生成：{exc}') from exc
            payload['report'] = {'id': report.id, 'ref': report.ref,
                                 'version': report.version,
                                 'content_hash': report.content_hash}
        return {'data': payload}

    @app.get(f'/api/{API_VERSION}/system/database')
    def system_database(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''运行环境：数据库后端信息（**脱敏，不含凭据**）。

        为什么要脱敏：连接串里的用户名/密码一旦进浏览器就等于泄露，
        而运维与审计真正需要的是「连的是哪个后端、哪个库、什么版本、通不通」。
        因此这里返回 host/port/dbname/version 与实时探测结果，**不返回 DSN 原文**。
        '''

        import time
        from sqlalchemy import text as sa_text
        from ..config import get_settings
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='gov.audit.read', trace_id=p.trace_id)
        raw = get_settings().db_url
        backend = 'sqlite' if raw.startswith('sqlite') else 'postgresql'
        info = {'backend': backend, 'credentials_included': False}
        if backend == 'sqlite':
            path = raw.split('///')[-1].split('///')[0] if '///' in raw else raw
            info['path'] = path
            info['note'] = 'DEV 适配：SQLite 仅用于本地与测试；TEST/VAL/PROD 必须是 PostgreSQL'
        else:
            tail = raw.split('@')[-1]
            host_port, _, dbname = tail.partition('/')
            host, _, port = host_port.partition(':')
            info.update({'host': host, 'port': port or '5432', 'database': dbname.split('?')[0]})
        started = time.perf_counter()
        try:
            session.execute(sa_text('SELECT 1')).scalar_one()
            info['status'] = 'connected'
        except Exception as exc:
            info['status'] = 'error'
            info['error'] = f'{type(exc).__name__}: {exc}'[:200]
        info['latency_ms'] = round((time.perf_counter() - started) * 1000, 2)
        try:
            if backend == 'postgresql':
                info['server_version'] = session.execute(sa_text('SHOW server_version')).scalar_one()
                info['table_count'] = session.execute(sa_text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")).scalar_one()
                info['rls_policy_count'] = session.execute(sa_text("SELECT count(*) FROM pg_policies WHERE schemaname='public'")).scalar_one()
                return {'data': info}
        except Exception as exc:
            info['stats_error'] = f'{type(exc).__name__}: {exc}'[:200]
            return {'data': info}
        try:
            info['server_version'] = session.execute(sa_text('SELECT sqlite_version()')).scalar_one()
            info['table_count'] = session.execute(sa_text("SELECT count(*) FROM sqlite_master WHERE type='table'")).scalar_one()
        except Exception as exc:
            info['stats_error'] = f'{type(exc).__name__}: {exc}'[:200]
            return {'data': info}
        return {'data': info}

    @app.get(f"/api/{API_VERSION}/console/inbox")
    def console_inbox(project_id: str = Query(...), session=Depends(session_dep),
                      p: Principal = Depends(principal)):
        """「待我处理」：从各域真实状态推导出**需要人动作**的事项。

        只收真正等人动手的：未锁库的数据集、待审批的报告、待复核/待批准的质量门。
        已完成的、只读的不进来——收件箱一进就满，等于没有。
        """
        from ..dat.models import DatasetVersion
        from ..gov.quality import GateRecord
        from ..rep.models import Report
        from sqlalchemy import select as sa_select

        gov = GovernanceService(session)
        # 不按单一能力拦：待办是跨域的，谁有哪一项就给他哪一类。
        # 早先硬要求 dat.dataset.read，导致批准人（只有 rep.report.read）连自己待批的报告都看不到。
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        can_read_data = gov.is_allowed(user_id=p.user_id, capability="dat.dataset.read",
                                       project_id=project_id)
        can_read_report = gov.is_allowed(user_id=p.user_id, capability="rep.report.read",
                                         project_id=project_id)
        can_read_gate = gov.is_allowed(user_id=p.user_id, capability="gov.gate.read",
                                       project_id=project_id)

        items: list[dict[str, Any]] = []
        unlocked = session.execute(
            sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id,
                                            DatasetVersion.locked.is_(False))).scalars() \
            if can_read_data else []
        for row in unlocked:
            items.append({"kind": "dataset_lock", "target": "datasets",
                          "title": console_copy.INBOX_LOCK_TITLE.format(ref=row.ref),
                          "hint": console_copy.INBOX_LOCK_HINT,
                          "ref": row.ref})
        pending_reports = session.execute(
            sa_select(Report).where(Report.project_id == project_id,
                                    Report.state.in_(("待复核", "待批准")))).scalars() \
            if can_read_report else []
        for report in pending_reports:
            title = (console_copy.INBOX_REPORT_REVIEW_TITLE
                     if report.state == "待复核" else console_copy.INBOX_REPORT_APPROVE_TITLE)
            items.append({"kind": "report_approve", "target": "report",
                          "title": title.format(ref=report.ref),
                          "hint": console_copy.INBOX_REPORT_HINT, "ref": report.ref})
        # 门记录没有 project_id，只能用「本项目的对象集合」过滤：
        # 项目自身 + 它的数据集版本 + 它的报告。不过滤就会把别的项目的门混进来。
        object_ids = {project_id}
        object_ids.update(row.ref for row in session.execute(
            sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id)).scalars())
        object_ids.update(row.ref for row in session.execute(
            sa_select(Report).where(Report.project_id == project_id)).scalars())
        pending_gates = session.execute(
            sa_select(GateRecord).where(GateRecord.state.in_(("待复核", "复核通过", "待批准")),
                                        GateRecord.object_id.in_(object_ids))).scalars() \
            if can_read_gate else []
        for gate in pending_gates:
            items.append({"kind": "gate_action", "target": "quality",
                          "title": console_copy.INBOX_GATE_TITLE.format(gate=gate.gate,
                                                                        state=gate.state),
                          "hint": console_copy.INBOX_GATE_HINT, "ref": gate.ref})
        return {"data": items, "meta": {"count": len(items)}}

    @app.post(f'/api/{API_VERSION}/intake')
    def intake_create(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''收一份文档：抽取能抽的，立刻返回「我理解到了什么」和「第一个要问你的问题」。'''

        from ..ai.intake import create_session, view
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        text = body.get('text', '')
        content = body.get('content_base64', '')
        if not text:
            if content:
                import base64
                import binascii
                from ..ai.pdf import PdfExtractionError, extract_text
                try:
                    raw = base64.b64decode(content, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise BusinessRule(f'内容不是合法的 base64：{exc}') from exc
                try:
                    text = extract_text(raw)
                except PdfExtractionError as exc:
                    if 'OCR' not in str(exc) or not body.get('allow_ocr'):
                        raise BusinessRule(str(exc)) from exc
                    from ..ai.ocr_pdf import OcrUnavailable, ocr_text
                    try:
                        text, ocr_meta = ocr_text(raw)
                    except OcrUnavailable as ocr_exc:
                        raise BusinessRule(f'OCR 失败：{ocr_exc}') from ocr_exc
                    ocr_applied = ocr_meta
        try:
            intake = create_session(filename=body.get('filename', '未命名文档'), text=text)
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        payload = view(intake)
        if 'ocr_applied' in dir():
            payload['ocr'] = ocr_applied
        return {'data': payload}

    @app.post(f'/api/{API_VERSION}/intake/{{session_id}}/answer')
    def intake_answer(session_id: str, body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''回答一个问题；返回下一个问题或「可以自动执行」的计划。'''

        from ..ai.intake import answer, view
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        try:
            intake = answer(session_id, key=body.get('key', ''), value=body.get('value', ''))
        except KeyError as exc:
            raise BusinessRule(str(exc)) from exc
        except ValueError as exc:
            raise BusinessRule(str(exc)) from exc
        payload = view(intake)
        if 'ocr_applied' in dir():
            payload['ocr'] = ocr_applied
        return {'data': payload}

    @app.get(f'/api/{API_VERSION}/intake/{{session_id}}')
    def intake_get(session_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        from ..ai.intake import get_session, view
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.explore', trace_id=p.trace_id)
        try:
            return {'data': view(get_session(session_id))}
        except KeyError as exc:
            raise BusinessRule(str(exc)) from exc

    @app.post(f'/api/{API_VERSION}/intake/{{session_id}}/execute')
    def intake_execute(session_id: str, body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''按计划执行：导入 → 质检 → 跑算法 → 对比，然后**停下等锁库决策**。

        导入与质检用真实服务（与手工走一遍同一套逻辑）；失败即停并说明原因。
        '''

        from ..ai.intake_exec import execute_plan
        from ..dat.service import DatasetService
        from ..engine.registry import default_registry
        from ..ext.service import ImportService, QcSpec
        from ..storage import default_store
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='ana.nca.run', trace_id=p.trace_id)
        project_id = body.get('project_id', '')
        dataset_code = body.get('dataset_code', '')
        rows = body.get('rows') or []
        if not project_id or not dataset_code:
            raise BusinessRule('需要 project_id 与 dataset_code')
        store = default_store()
        importer_service = ImportService(session, store)
        def importer(*, project_id: str, rows: list, dataset_code: str):
            '''把行数据写成 CSV 落盘后走同一个导入服务（不另写一套导入逻辑）。'''

            import base64
            from pathlib import Path as _Path
            header = ','.join(rows[0].keys())
            body_csv = '\n'.join(','.join(str(row.get(k, '')) for k in rows[0].keys())
                                 for row in rows)
            inbox = _Path('.data') / 'inbox'
            inbox.mkdir(parents=True, exist_ok=True)
            target = inbox / f'{p.user_id}-{dataset_code}.csv'
            target.write_text(f'{header}\n{body_csv}\n', encoding='utf-8')
            record = importer_service.import_file(project_id=project_id, path=str(target), actor=p.user_id, kind='csv')
            DatasetService(session, store).register(dataset_code=dataset_code, project_id=project_id, layer='L0', domain='RAW', source_object_key=record.object_key, actor=p.user_id)
            return record

        def qc_runner(*, project_id: str, dataset_code: str, rows: list):
            return importer_service.run_qc(project_id=project_id, dataset_code=dataset_code, rows=rows, actor=p.user_id, spec=QcSpec(required=('USUBJID', 'TIME', 'CONC')))

        try:
            outcome = execute_plan(session_id=session_id, project_id=project_id, dataset_code=dataset_code, rows=rows, registry=default_registry(), importer=importer, qc_runner=qc_runner)
        except KeyError as exc:
            raise BusinessRule(str(exc)) from exc
        run_step = next((step for step in outcome.get('steps', []) if step.get('step') == 'run' or step.get('status') == 'ok'), None)
        compare_step = next((step for step in outcome.get('steps', []) if step.get('step') == 'compare'), None)
        if run_step and compare_step:
            from ..run.recorder import record_run
            computed = compare_step.get('computed') or {}
            if not computed:
                computed = {}
            task = record_run(session, project_id=project_id, dataset_code=dataset_code, dataset_version=1, engine_ref=run_step.get('engine_ref', ''), task_type='NCA', rows=rows, computed=computed, submitted_by=p.user_id)
            outcome['run_task_id'] = task.id
            outcome['diagnostics_note'] = (task.params or {}).get('diagnostics_note', '')
        return {'data': outcome}

    @app.post(f'/api/{API_VERSION}/auth/login')
    def auth_login(body: dict, session=Depends(session_dep)):
        '''口令登录。

        - 账号已设置口令：必须校验，失败 5 次锁定 15 分钟；
        - 账号未设口令：DEV/TEST 仍按账号发令牌（演示路径）；
          VAL/PROD（或 `PMX_REQUIRE_PASSWORD=1`）直接拒绝；
        - 管理员设置的初始口令登录后只能改口令（受限令牌）。
        '''

        from ..gov.auth import STORE
        from ..gov.passwords import PasswordService
        user_id = (body.get('user_id') or '').strip()
        if not user_id:
            raise BusinessRule('缺少 user_id')
        user = PasswordService(session).authenticate(
            user_id=user_id, password=str(body.get('password') or ''))
        scope = 'password_change' if user.must_change_password else 'full'
        token = STORE.issue(user_id, scope=scope)
        return {'data': {'token': token.value, 'user_id': user_id,
                         'expires_at': token.expires_at, 'scope': scope,
                         'must_change_password': user.must_change_password,
                         'note': ('必须先修改初始口令' if user.must_change_password
                                  else '口令登录' if user.password_hash
                                  else '本账号未设置口令（仅 DEV/TEST 演示）')}}

    @app.post(f'/api/{API_VERSION}/auth/password')
    def auth_change_password(body: dict, session=Depends(session_dep),
                             p: Principal=Depends(principal)):
        '''修改自己的口令；成功后换发全权令牌。'''
        from ..gov.auth import STORE
        from ..gov.passwords import PasswordService
        PasswordService(session).change_password(
            user_id=p.user_id, old_password=str(body.get('old_password') or ''),
            new_password=str(body.get('new_password') or ''), trace_id=p.trace_id)
        token = STORE.issue(p.user_id)
        return {'data': {'token': token.value, 'expires_at': token.expires_at,
                         'user_id': p.user_id, 'must_change_password': False}}

    @app.post(f'/api/{API_VERSION}/auth/totp/enroll')
    def totp_enroll(session=Depends(session_dep), p: Principal=Depends(principal)):
        '''生成 TOTP 密钥（尚未启用）；需先设置登录口令。返回密钥与 otpauth URI。'''
        from ..gov.second_factor import SecondFactorService
        secret, uri = SecondFactorService(session).enroll(user_id=p.user_id,
                                                          trace_id=p.trace_id)
        return {'data': {'secret': secret, 'otpauth_uri': uri,
                         'note': '输入一次正确动态码后才会启用；密钥请自行保管'}}

    @app.post(f'/api/{API_VERSION}/auth/totp/activate')
    def totp_activate(body: dict, session=Depends(session_dep),
                      p: Principal=Depends(principal)):
        '''用当前动态码激活二次认证。'''
        from ..gov.second_factor import SecondFactorService
        SecondFactorService(session).activate(user_id=p.user_id,
                                              code=str(body.get('code') or ''),
                                              trace_id=p.trace_id)
        return {'data': {'user_id': p.user_id, 'totp_enabled': True}}

    @app.get(f'/api/{API_VERSION}/auth/me')
    def auth_me(request: Request, session=Depends(session_dep), p: Principal=Depends(principal)):
        gov = GovernanceService(session)
        user = session.get(User, p.user_id)
        return {'data': {'user_id': p.user_id, 'auth_source': getattr(request.state, 'auth_source', ''), 'roles': gov.effective_roles(p.user_id, ''), 'totp_enabled': bool(user and user.totp_enabled)}}

    @app.post(f'/api/{API_VERSION}/auth/logout')
    def auth_logout(authorization: str | None=Header(default=None)):
        from ..gov.auth import STORE
        if not authorization or not authorization.lower().startswith('bearer '):
            raise BusinessRule('没有可登出的令牌（DEV 头模式无需登出）')
        if not STORE.revoke(authorization.split(' ', 1)[1].strip()):
            raise Unauthenticated('令牌无效或已登出')
        return {'data': {'logged_out': True}}

    MODULE_CAPABILITIES = {'intake': 'ana.explore', 'chain': 'dat.dataset.read', 'datasets': 'dat.dataset.read', 'mapping': 'ext.mapping.write', 'ocr': 'ext.scan.review', 'nlme': 'ana.nca.run', 'runs': 'run.task.read', 'models': 'mod.param.read', 'compare': 'mod.param.read', 'params': 'mod.param.read', 'report': 'rep.report.read', 'gates': 'gov.gate.read', 'export': 'dat.dataset.export', 'reproduce': 'ana.explore', 'quality': 'gov.gate.read', 'audit': 'gov.audit.read', 'notifications': 'run.task.read', 'users': 'gov.user.read', 'project': 'prj.project.read', 'engine': 'run.task.read', 'simulate': 'run.task.submit'}
    @app.get(f'/api/{API_VERSION}/console/navigation')
    def console_navigation(project_id: str=Query(default=''), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''告诉前端「这个人能看到哪些入口」。

        为什么放服务端：前端藏按钮只是体验，**能不能进是权限**。这里按能力矩阵逐项判定，
        前端只负责照单渲染；将来加模块只需在映射里加一行。
        '''

        gov = GovernanceService(session)
        if project_id:
            candidates = [project_id]
        else:
            from ..prj.service import ProjectService
            candidates = [item.id for item in ProjectService(session).list_projects()] or ['']
        modules = []
        for key, capability in MODULE_CAPABILITIES.items():
            allowed = any((gov.is_allowed(user_id=p.user_id, capability=capability, project_id=candidate) for candidate in candidates))
            modules.append({'key': key, 'allowed': allowed, 'reason': '' if allowed else '权限矩阵未覆盖该能力', 'capability': capability})
        return {'data': modules, 'meta': {'user_id': p.user_id, 'allowed_count': sum((1 for item in modules if item['allowed']))}}

    @app.get(f'/api/{API_VERSION}/run/runs')
    def list_runs(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''该项目的分析运行列表：状态、引擎、数据集、用时、指纹。

        专业软件里「运行列表」是主界面之一：建模的人按运行翻结果，而不是按功能翻。
        '''

        from ..run.models import RunTask
        from ..gov.models import utcnow as now_utc
        from sqlalchemy import select as sa_select
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='run.task.read', project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        rows = session.execute(sa_select(RunTask).where(RunTask.project_id == project_id).order_by(RunTask.created_at.desc()).limit(200)).scalars()
        data = []
        queue_rank = 0
        for row in rows:
            elapsed = None
            if row.started_at:
                end = row.finished_at or now_utc()
                elapsed = round((end - row.started_at).total_seconds(), 1)
            position = None
            if row.status == '排队中':
                queue_rank += 1
                position = queue_rank
            data.append({'task_id': row.id, 'task_type': row.task_type, 'engine': f'{row.engine_code}@{row.engine_version}', 'dataset': (f'{row.dataset_code}@{row.dataset_version}' if row.dataset_code else ''), 'status': row.status, 'priority': row.priority, 'submitted_by': row.submitted_by, 'created_at': row.created_at.isoformat() if row.created_at else '', 'fingerprint': row.fingerprint or '', 'attempt': row.attempt or 1, 'retry_of': row.retry_of or '', 'cancel_reason': row.cancel_reason or '', 'started_at': row.started_at.isoformat() if row.started_at else '', 'finished_at': row.finished_at.isoformat() if row.finished_at else '', 'elapsed_seconds': elapsed, 'queue_position': position, 'failure': row.failure_detail or '', 'result': (row.result_json or {}).get('parameters', {})})
        return {'data': data, 'meta': {'count': len(data), 'queued': sum(1 for item in data if item['status'] == '排队中'), 'running': sum(1 for item in data if item['status'] == '运行中')}}

    @app.post(f'/api/{API_VERSION}/run/tasks/{{task_id}}/cancel')
    def cancel_run(task_id: str, body: dict | None=None, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''取消一次运行。可取消的只有排队中与运行中，理由必填。

        口径：本版取消 = 标记终态 + 释放并发配额，**不会中止外部进程**
        （引擎任务在提交时同步执行，没有可杀的长驻进程）。这句话也写进审计，
        免得有人以为「点了取消就真的停住了计算」。
        '''

        from ..run.service import RunService
        gov = GovernanceService(session)
        task = RunService(session, default_store()).task_of(task_id)
        gov.check(user_id=p.user_id, capability='run.task.submit', project_id=task.project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=task.project_id, trace_id=p.trace_id)
        reason = ((body or {}).get('reason') or '').strip()
        if not reason:
            raise BusinessRule('取消运行必须填写原因（审计里要能回答「谁为什么停的」）')
        task = RunService(session, default_store()).cancel_task(task_id=task_id, actor=p.user_id, reason=reason, trace_id=p.trace_id)
        return {'data': {'task_id': task.id, 'status': task.status, 'cancel_reason': task.cancel_reason, 'note': '已标记终态并释放配额；未中止外部进程'}}

    @app.post(f'/api/{API_VERSION}/run/tasks/{{task_id}}/retry', status_code=201)
    def retry_run(task_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''按原参数重跑：新建一次尝试，原记录原样保留。'''

        from ..run.service import RunService
        gov = GovernanceService(session)
        service = RunService(session, default_store())
        parent = service.task_of(task_id)
        gov.check(user_id=p.user_id, capability='run.task.submit', project_id=parent.project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=parent.project_id, trace_id=p.trace_id)
        task, reused = service.retry_task(task_id=task_id, actor=p.user_id, trace_id=p.trace_id)
        return {'data': {'task_id': task.id, 'status': task.status, 'attempt': task.attempt, 'retry_of': task.retry_of, 'reused': reused}}

    @app.get(f'/api/{API_VERSION}/run/tasks/{{task_id}}/events')
    def run_events(task_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''运行日志：按任务取完整事件链（已脱敏）。空日志返回空列表并说明原因。'''

        from ..run.service import RunService
        gov = GovernanceService(session)
        task = RunService(session, default_store()).task_of(task_id)
        gov.check(user_id=p.user_id, capability='run.task.read', project_id=task.project_id, trace_id=p.trace_id)
        events = RunService(session, default_store()).events_of(task_id=task_id)
        meta = {'count': len(events), 'status': task.status, 'current_stage': events[-1]['stage'] if events else ''}
        if not events:
            meta['reason'] = '这次运行还没有日志事件（提交、入队、取消、重跑都会写入；引擎侧未接入则只有平台事件）'
        return {'data': events, 'meta': meta}

    @app.get(f'/api/{API_VERSION}/run/tasks/{{task_id}}/diagnostics')
    def run_diagnostics(task_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''运行的诊断数据（观测 vs 预测、残差），供 GOF 图使用。

        **没有真实结果就返回空点集并说明原因**——不编造散点让图看起来漂亮。
        '''

        from ..run.models import RunTask
        gov = GovernanceService(session)
        task = session.get(RunTask, task_id)
        if task is None:
            raise BusinessRule(f'运行不存在：{task_id}')
        gov.check(user_id=p.user_id, capability='run.task.read', project_id=task.project_id, trace_id=p.trace_id)
        params = task.params or {}
        points = params.get('diagnostics') or params.get('gof') or []
        if not points:
            return {'data': {'points': [], 'metric': 'DV vs PRED'}, 'meta': {'reason': '该运行没有保存诊断点集（当前引擎未回传 GOF 数据）', 'status': task.status, 'engine': f'{task.engine_code}@{task.engine_version}'}}
        return {'data': {'points': points, 'metric': 'DV vs PRED'}, 'meta': {'status': task.status, 'engine': f'{task.engine_code}@{task.engine_version}'}}

    @app.put(f'/api/{API_VERSION}/mod/models/{{model_id}}/ctl')
    def save_ctl(model_id: str, body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''保存控制流文本。写入内容哈希，供"结果是否过期"判断用。

        为什么单独存哈希：模型改一个字，之前跑出来的结果就不再对应这份模型，
        必须能被识别为「来源已变」，而不是继续挂在旧结论上。
        '''

        import hashlib
        from ..mod.models import ModelDefinition
        gov = GovernanceService(session)
        model = session.get(ModelDefinition, model_id)
        if model is None:
            raise BusinessRule(f'模型不存在：{model_id}')
        gov.check(user_id=p.user_id, capability='mod.model.write', project_id=model.project_id, trace_id=p.trace_id)
        text = body.get('text', '')
        if not text.strip():
            raise BusinessRule('控制流内容为空')
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        params = dict(model.params or {})
        params['ctl'] = text
        params['ctl_hash'] = digest
        model.params = params
        session.flush()
        return {'data': {'model': model.ref if hasattr(model, 'ref') else model.id, 'ctl_hash': digest, 'chars': len(text)}}

    @app.get(f'/api/{API_VERSION}/mod/models/{{model_id}}/ctl')
    def get_ctl(model_id: str, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''读控制流，并告诉调用方「这份控制流与模型定义是否仍然一致」。'''

        import hashlib
        from ..mod.models import ModelDefinition
        gov = GovernanceService(session)
        model = session.get(ModelDefinition, model_id)
        if model is None:
            raise BusinessRule(f'模型不存在：{model_id}')
        gov.check(user_id=p.user_id, capability='mod.param.read', project_id=model.project_id, trace_id=p.trace_id)
        params = model.params or {}
        text = params.get('ctl', '')
        ctl_hash = params.get('ctl_hash', '')
        current = hashlib.sha256(text.encode('utf-8')).hexdigest() if text else ''
        return {'data': {'text': text, 'ctl_hash': ctl_hash, 'current_hash': current, 'stale': bool(ctl_hash and ctl_hash != current), 'definition_hash': model.definition_hash or ''}}

    @app.get(f'/api/{API_VERSION}/mod/library')
    def model_library(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''模型库：列出模型、版本、状态、是否有控制流、是否可复现。'''

        from ..mod.models import ModelDefinition, Reproducibility
        from sqlalchemy import select as sa_select
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='mod.param.read', project_id=project_id, trace_id=p.trace_id)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        rows = session.execute(sa_select(ModelDefinition).where(ModelDefinition.project_id == project_id).order_by(ModelDefinition.code, ModelDefinition.version)).scalars()
        data = []
        for row in rows:
            triple = session.get(Reproducibility, row.id)
            params = row.params or {}
            data.append({'model': f'{row.code}@{row.version}', 'model_id': row.id, 'name': row.name, 'state': row.state, 'dataset': f'{row.dataset_code}@{row.dataset_version}', 'has_ctl': bool(params.get('ctl')), 'ctl_hash': params.get('ctl_hash', ''), 'reproducible': bool(triple and triple.marked), 'definition_hash': row.definition_hash or ''})
        return {'data': data, 'meta': {'count': len(data)}}

    @app.get(f'/api/{API_VERSION}/console/next-steps')
    def console_next_steps(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''「现在该做什么」：从项目真实状态推出下一步，附原因与入口。

        只给**能立刻做**的动作，按必要顺序排；做完一条自动消失。
        不做"千人一面"的欢迎语——那对已经上手的人只是噪音。
        '''

        from ..dat.models import DatasetVersion
        from ..rep.models import Report
        from ..run.models import RunTask
        from sqlalchemy import select as sa_select

        gov = GovernanceService(session)
        require_project_member(gov, user_id=p.user_id, project_id=project_id,
                               trace_id=p.trace_id)

        datasets = list(session.execute(
            sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id)).scalars())
        runs = list(session.execute(
            sa_select(RunTask).where(RunTask.project_id == project_id)).scalars())
        reports = list(session.execute(
            sa_select(Report).where(Report.project_id == project_id)).scalars())

        # 每条带 code：测试断言语义标识，不断言中文（文案改在 pmx.api.copy 里）
        steps: list[dict[str, Any]] = []
        if not datasets:
            steps.append({"code": "intake.import", "action": console_copy.NEXT_IMPORT,
                          "target": "intake",
                          "why": "没有数据，什么都算不了"})
        unlocked = [row for row in datasets if not row.locked]
        if datasets and unlocked:
            steps.append({"code": "dataset.lock",
                          "action": console_copy.NEXT_LOCK.format(count=len(unlocked)),
                          "target": "datasets",
                          "why": "没定稿的数据不能拿来算结果"})
        if datasets and not runs:
            steps.append({"code": "run.first", "action": console_copy.NEXT_FIRST_RUN,
                          "target": "intake",
                          "why": "还没算过，看不到图，也不知道结果对不对"})
        pending = [report for report in reports if report.state in ('待复核', '待批准')]
        if pending:
            steps.append({"code": "report.approve",
                          "action": console_copy.NEXT_APPROVE.format(count=len(pending)),
                          "target": "report",
                          "why": "报告没批准就不能归档"})
        if not reports and runs:
            steps.append({"code": "report.generate", "action": console_copy.NEXT_FIRST_REPORT,
                          "target": "report",
                          "why": "分析结果需要成文才能交付"})

        return {"data": steps,
                "meta": {"count": len(steps),
                         "state": {"datasets": len(datasets), "locked": len(datasets) - len(unlocked),
                                   "runs": len(runs), "reports": len(reports)}}}

    @app.get(f'/api/{API_VERSION}/console/team')
    def console_team(project_id: str=Query(...), session=Depends(session_dep), p: Principal=Depends(principal)):
        '''「你的团队」：把链上的五个角色摊开，各自说清「我在等什么」。

        与 next-steps 的分工：那边回答「下一步做什么」，这边回答「谁在等你」。
        一队人不可能同时都在等——数据没定稿，建模师就是被上游挡住的那个人；
        报告没批，质控就是卡住出口的那个人。状态由真实数据推导，不是配置出来的。
        '''

        from ..dat.models import DatasetVersion
        from ..gov.quality import GateRecord
        from ..rep.models import Report
        from ..run.models import RunTask
        from sqlalchemy import select as sa_select
        gov = GovernanceService(session)
        require_project_member(gov, user_id=p.user_id, project_id=project_id, trace_id=p.trace_id)
        datasets = list(session.execute(sa_select(DatasetVersion).where(DatasetVersion.project_id == project_id)).scalars())
        runs = list(session.execute(sa_select(RunTask).where(RunTask.project_id == project_id)).scalars())
        reports = list(session.execute(sa_select(Report).where(Report.project_id == project_id)).scalars())
        unlocked = [row for row in datasets if not row.locked]
        pending_reports = [row for row in reports if row.state in ('待复核', '待批准')]
        object_ids = {project_id}
        object_ids.update((row.ref for row in datasets))
        object_ids.update((row.ref for row in reports))
        pending_gates = list(session.execute(sa_select(GateRecord).where(GateRecord.state.in_(('待复核', '复核通过', '待批准')), GateRecord.object_id.in_(object_ids))).scalars())
        members = []
        def add(key: str, name: str, duty: str, state: str, state_text: str, action: str, target: str) -> None:
            members.append({'key': key, 'name': name, 'duty': duty, 'state': state, 'stateText': state_text, 'action': action, 'target': target})

        if not datasets:
            add('intake', '受理员', '看懂文件，只问拦路的问题', 'waiting', '还没有文件交进来', '交一份文档', 'intake')
        else:
            add('intake', '受理员', '看懂文件，只问拦路的问题', 'idle', '在等新文件', '再交一份', 'intake')
        if not datasets:
            add('data', '数据管理员', '导入、质检、锁库与双签', 'blocked', '手上没有数据', '去导入', 'intake')
        elif unlocked:
            add('data', '数据管理员', '导入、质检、锁库与双签', 'waiting', f'{len(unlocked)} 份数据等你定稿', '去定稿', 'datasets')
        else:
            add('data', '数据管理员', '导入、质检、锁库与双签', 'done', f'{len(datasets)} 份数据全部定稿', '查看', 'datasets')
        if not datasets or unlocked:
            add('model', '建模师', '算 NCA 与群体参数', 'blocked', '数据还没定稿，算不了', '看数据', 'datasets')
        elif not runs:
            add('model', '建模师', '算 NCA 与群体参数', 'waiting', '数据齐了，可以开算', '去算一次', 'nlme')
        else:
            add('model', '建模师', '算 NCA 与群体参数', 'done', f'{len(runs)} 次结果已出', '看结果', 'runs')
        if pending_gates:
            add('quality', '质控与签署', '质量门、双签与审计', 'waiting', f'{len(pending_gates)} 个质量门等你签', '去签字', 'quality')
        else:
            add('quality', '质控与签署', '质量门、双签与审计', 'idle', '没有待签的门', '看记录', 'quality')
        if pending_reports:
            add('report', '报告员', '成文、审批与归档', 'waiting', f'{len(pending_reports)} 份报告待审批', '去审批', 'report')
        elif runs and not reports:
            add('report', '报告员', '成文、审批与归档', 'waiting', '结果有了，还没有报告', '生成报告', 'report')
        else:
            add('report', '报告员', '成文、审批与归档', 'idle', f'{len(reports)} 份报告在档', '看报告', 'report')
        waiting = [m for m in members if m['state'] == 'waiting']
        return {'data': members, 'meta': {'count': len(members), 'waiting': len(waiting), 'blocked': sum((1 for m in members if m['state'] == 'blocked')), 'state': {'datasets': len(datasets), 'unlocked': len(unlocked), 'runs': len(runs), 'reports': len(reports), 'pendingReports': len(pending_reports), 'pendingGates': len(pending_gates)}}}

    # ---------------- 注册申报域 /api/v1/reg ----------------

    @app.post(f'/api/{API_VERSION}/reg/adam/adpc')
    def reg_build_adpc(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''把长表浓度数据转成 ADaM 的 ADPC 数据集（不落库，只返回结构与内容）。

        不落库是刻意的：ADaM 是**从原始数据可重算的派生结果**，落库会产生第二份真相。
        需要留档时把返回的 JSON 存进项目对象存储，而不是塞进业务表。
        '''

        from ..reg.adam import AdamError, build_adpc as build_adam_adpc
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='reg.package.build', trace_id=p.trace_id)
        study_id = str(body.get('study_id', '')).strip()
        try:
            dataset = build_adam_adpc(body.get('rows', []), study_id=study_id,
                                      param_code=body.get('param_code', 'CONC'),
                                      param_label=body.get('param_label', 'Concentration'),
                                      unit=body.get('unit', 'ng/mL'))
        except AdamError as exc:
            raise BusinessRule(str(exc)) from exc
        payload = dataset.as_dict()
        payload['rows'] = dataset.rows
        return {'data': payload}

    @app.post(f'/api/{API_VERSION}/reg/packages', status_code=201)
    def reg_build_package(body: dict, session=Depends(session_dep), p: Principal=Depends(principal)):
        '''生成申报包（define.xml + 数据集 CSV），返回 base64。

        包里**没有 XPT**：CDISC 递交要求 SAS Transport v5，本项目尚无写出能力。
        这条限制同时写进包内 README，避免包流出后没人记得。
        '''

        import base64
        import hashlib
        from ..reg.adam import AdamError, build_adpc as build_adam_adpc
        from ..reg.package import build_package
        gov = GovernanceService(session)
        gov.check(user_id=p.user_id, capability='reg.package.build', trace_id=p.trace_id)
        project_id = str(body.get('project_id', '')).strip()
        if project_id:
            require_project_member(gov, user_id=p.user_id, project_id=project_id,
                                   trace_id=p.trace_id)
        study_id = str(body.get('study_id', '')).strip()
        adpc = body.get('adpc') or {}
        try:
            dataset = build_adam_adpc(adpc.get('rows', []), study_id=study_id,
                                      param_code=adpc.get('param_code', 'CONC'),
                                      param_label=adpc.get('param_label', 'Concentration'),
                                      unit=adpc.get('unit', 'ng/mL'))
            payload = build_package([dataset], study_id=study_id,
                                    study_name=body.get('study_name', ''))
        except (AdamError, ValueError) as exc:
            raise BusinessRule(str(exc)) from exc
        digest = hashlib.sha256(payload).hexdigest()
        AuditTrail(session).record(actor_id=p.user_id, action='create',
                                   object_type='reg_package', object_id=f'{study_id}:ADPC',
                                   trace_id=p.trace_id,
                                   after={'sha256': digest, 'size': len(payload),
                                          'format': 'csv+define-xml'})
        return {'data': {'filename': f'{study_id or "study"}-package.zip',
                         'size': len(payload), 'sha256': digest,
                         'content_base64': base64.b64encode(payload).decode('ascii'),
                         'datasets': [dataset.as_dict()]}}

    from pathlib import Path as _Path
    from fastapi.responses import FileResponse, HTMLResponse
    from fastapi.staticfiles import StaticFiles
    import sys as _sys

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        '''存活探针：进程在、路由在就算活；不查库，避免数据库抖动把容器杀掉。'''
        return {'status': 'ok'}

    @app.get('/readyz', include_in_schema=False)
    def readyz(session=Depends(session_dep)):
        '''就绪探针：真的能连库才算就绪，CI 与负载均衡都等这个。'''
        from sqlalchemy import text as sa_text
        session.execute(sa_text('SELECT 1'))
        return {'status': 'ready'}

    @app.get('/metrics', include_in_schema=False)
    def prometheus_metrics():
        '''Prometheus 文本格式指标：抓走就能算错误率与平均耗时。'''
        return PlainTextResponse(metrics.render(routes=len(app.routes)),
                                 media_type='text/plain; version=0.0.4; charset=utf-8')

    _repo_dist = _Path(__file__).resolve().parents[3] / 'apps' / 'console' / 'dist'
    _in_package = _Path(__file__).resolve().parents[1] / '_console'
    _bundle = getattr(_sys, '_MEIPASS', None)
    _candidates = [_bundle and _Path(_bundle) / 'apps' / 'console' / 'dist', _bundle and _Path(_bundle) / 'pmx' / '_console', _repo_dist, _in_package]
    _candidates = [c for c in _candidates if c]
    _console_dir = next((c for c in _candidates if (c / 'index.html').exists()), _repo_dist)
    if _console_dir.exists():
        app.mount('/assets', StaticFiles(directory=str(_console_dir / 'assets')), name='assets')
        @app.get('/', include_in_schema=False)
        def console_index() -> FileResponse:
            return FileResponse(_console_dir / 'index.html')

    else:
        @app.get('/', include_in_schema=False)
        def console_missing() -> HTMLResponse:
            return HTMLResponse('<h1>前端尚未构建</h1><p>在 apps/console 下执行 <code>npx vite build</code>，或使用 Windows 启动脚本会自动检查。</p>', status_code=503)

    @app.api_route(f'/api/{API_VERSION}/{{unregistered:path}}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
    def unregistered_endpoint(unregistered: str):
        raise EndpointNotRegistered(f'接口未在接口清单登记：/{unregistered}')

    return app

app = create_app()
