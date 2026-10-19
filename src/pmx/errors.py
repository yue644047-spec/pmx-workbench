# -*- coding: utf-8 -*-
"""平台错误模型（技术方案 6.1.4 / API-01）。

统一错误模型对齐 RFC 9457 的 `application/problem+json`，并携带平台自有错误码；
错误码口径取自技术方案 6.1.4 的错误码表，新增错误码必须同时写进该表（禁止各服务自造前缀）。

两条硬规矩（来自 API-01、API-03 的验收标准）：
  1. 对象级拒绝一律 403，响应体不区分「对象不存在」与「无权访问」——不能靠状态码差异探测资源存在性；
  2. 鉴权服务不可达时拒绝服务，不存在「默认通过」路径。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 平台错误码 → (HTTP 状态, 标题)。技术方案 6.1.4 的错误码表是唯一事实源。
CODE_TABLE: dict[str, tuple[int, str]] = {
    "API.AUTH_DENIED": (403, "鉴权失败或越权尝试"),
    "COMMON.BUSINESS_RULE": (409, "业务规则拒绝"),
    "GOV.GATE_NOT_RELEASED": (403, "质量门未放行"),
    "API.ENDPOINT_NOT_REGISTERED": (404, "接口未在接口清单登记"),
    "API.RATE_LIMITED": (429, "触发限流"),
    "GOV.ROLE_CONFLICT": (409, "角色互斥冲突"),
    "GOV.MATRIX_NOT_COVERED": (403, "权限矩阵未覆盖该功能点"),
    "DATA.DATASET_NOT_LOCKED": (403, "数据集未过 QG2 锁库"),
    "DAT.VERSION_FROZEN": (409, "向已冻结数据集写入"),
    "RUN.ENGINE_UNVERIFIED": (403, "引擎版本未通过验证"),
    "MOD.VERSION_IMMUTABLE": (409, "已发布模型版本不可就地修改"),
    "PRJ.CODE_DUPLICATED": (409, "项目编号重复"),
    "PRJ.FIELD_MISSING": (400, "立项材料缺项"),
    "EXT.FORMAT_UNSUPPORTED": (415, "不支持的导入格式"),
    "EXT.CHECKSUM_MISMATCH": (422, "校验和不一致或文件截断"),
    "EXT.SHEET_REQUIRED": (400, "多工作表文件未指定工作表"),
    "EXT.HEADER_CONFIRM_REQUIRED": (409, "含合并单元格或多行表头，须人工确认"),
    "EXT.IGNORE_NOT_ALLOWED": (409, "校验发现项不允许手工忽略，只能修订规则"),
    "EXT.SESSION_EXPIRED": (410, "上传会话已过期"),
    "DAT.LAYER_INVALID": (400, "层级归属不合法"),
    "DAT.CROSS_PROJECT": (403, "跨项目引用被拒"),
    "DAT.VERSION_FROZEN": (409, "向已冻结数据集写入"),
    "COMMON.INTERNAL": (500, "内部错误"),
}


class PlatformError(Exception):
    """所有业务异常的基类：携带平台错误码、HTTP 状态与可读细节。"""

    code: str = "COMMON.INTERNAL"

    def __init__(self, detail: str, *, errors: list[dict[str, Any]] | None = None,
                 instance: str | None = None, trace_id: str | None = None,
                 http_status: int | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.errors = errors or []
        self.instance = instance
        self.trace_id = trace_id
        # 同一错误码在不同场景可用不同状态：API.AUTH_DENIED 缺凭据时 401、越权时 403
        self._http_status = http_status

    @property
    def status(self) -> int:
        if self._http_status is not None:
            return self._http_status
        return CODE_TABLE.get(self.code, CODE_TABLE["COMMON.INTERNAL"])[0]

    @property
    def title(self) -> str:
        return CODE_TABLE.get(self.code, CODE_TABLE["COMMON.INTERNAL"])[1]

    def to_problem(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "type": f"https://pmx.local/problems/{self.code}",
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "code": self.code,
        }
        if self.instance:
            body["instance"] = self.instance
        if self.trace_id:
            body["trace_id"] = self.trace_id
        if self.errors:
            body["errors"] = self.errors
        return body


class AuthDenied(PlatformError):
    code = "API.AUTH_DENIED"


class BusinessRule(PlatformError):
    """业务规则拒绝：客户端可纠正，属 4xx，不是内部错误。"""

    code = "COMMON.BUSINESS_RULE"


class GateNotReleased(PlatformError):
    """质量门未放行：下游引用被物理拦截（GOV-07）。"""

    code = "GOV.GATE_NOT_RELEASED"


class EndpointNotRegistered(PlatformError):
    code = "API.ENDPOINT_NOT_REGISTERED"


class Unauthenticated(AuthDenied):
    """缺少或无效凭据 → 401（API-01 验收：鉴权失败统一返回 401/403）。"""

    def __init__(self, detail: str = "缺少或无效的认证凭据") -> None:
        super().__init__(detail, http_status=401)


class RateLimited(PlatformError):
    code = "API.RATE_LIMITED"


class RoleConflict(PlatformError):
    code = "GOV.ROLE_CONFLICT"


class MatrixNotCovered(PlatformError):
    code = "GOV.MATRIX_NOT_COVERED"


class DatasetNotLocked(PlatformError):
    code = "DATA.DATASET_NOT_LOCKED"


class VersionFrozen(PlatformError):
    code = "DAT.VERSION_FROZEN"


class EngineUnverified(PlatformError):
    code = "RUN.ENGINE_UNVERIFIED"


class ModelVersionImmutable(PlatformError):
    code = "MOD.VERSION_IMMUTABLE"


class ProjectCodeDuplicated(PlatformError):
    code = "PRJ.CODE_DUPLICATED"


class ProjectFieldMissing(PlatformError):
    code = "PRJ.FIELD_MISSING"


class AuditWriteFailed(PlatformError):
    """审计写入失败（GOV-06）：合规动作必须「先记账后放行」，写不进去就不许放行。"""

    code = "COMMON.INTERNAL"

    def __init__(self, detail: str = "审计追踪写入失败，受控动作已回滚") -> None:
        super().__init__(detail)


@dataclass
class FieldError:
    field: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "message": self.message}


def missing_fields(payload: dict[str, Any], required: list[str]) -> list[FieldError]:
    """必填项校验：返回缺项清单（PRJ-01 验收①要求响应体附缺项清单）。"""
    return [FieldError(f, "必填项缺失") for f in required
            if payload.get(f) in (None, "", [], {})]
