# -*- coding: utf-8 -*-
"""数据集域模型（DAT-01 登记与分层、DAT-03 锁库与 QG2）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

# 五层数据架构（技术方案 3.2）：L0 原始 / L1 标准 / L2 治理 / L3 分析 / L4 服务
LAYERS = ("L0", "L1", "L2", "L3", "L4")
LAYER_MEANING = {
    "L0": "原始层：原样留存，不可变更",
    "L1": "标准层：标准化与可追溯",
    "L2": "治理层：受控实体管理",
    "L3": "分析层：科学计算产出",
    "L4": "服务层：对外输出",
}
DOMAINS = ("SDTM", "ADaM", "SEND", "ANALYSIS", "RAW")
# 锁库双签的两个角色（顺序即界面显示顺序）
LOCK_ROLES = ("数据管理员", "项目负责人")


class DatasetVersion(Base):
    """一个数据集版本。版本只增不改（DAT-01 验收①）。"""

    __tablename__ = "dat_dataset_version"
    __table_args__ = (UniqueConstraint("dataset_code", "version", name="uq_dataset_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_code: Mapped[str] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(default=1)
    project_id: Mapped[str] = mapped_column(index=True)
    layer: Mapped[str] = mapped_column(index=True)
    domain: Mapped[str] = mapped_column(default="")
    source_object_key: Mapped[str] = mapped_column(default="")
    source_sha256: Mapped[str] = mapped_column(default="")
    derived_from: Mapped[str] = mapped_column(default="")        # 上游数据集 code@version
    mapping_version: Mapped[str] = mapped_column(default="")
    controlled_terms_version: Mapped[str] = mapped_column(default="")
    owner_id: Mapped[str] = mapped_column(default="")
    locked: Mapped[bool] = mapped_column(default=False, index=True)
    locked_at: Mapped[datetime | None] = mapped_column(default=None)
    qc_report_id: Mapped[str] = mapped_column(default="")
    signatures: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def ref(self) -> str:
        return f"{self.dataset_code}@{self.version}"


class LockSignature(Base):
    """逐人签署：锁库的每一位签署人都必须自己登录后签一次（11.200）。

    为什么单独一张表：以前的锁库请求把「复核人/批准人」当参数发上来，
    服务端照抄成签名——只要换上一个账号名，别人的签名就出现了。
    现在签名只认**当前登录身份**，这张表就是「谁亲手签了」的唯一来源。
    """

    __tablename__ = "dat_lock_signature"
    __table_args__ = (UniqueConstraint("dataset_code", "version", "role",
                                       name="uq_lock_signature_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_code: Mapped[str] = mapped_column(index=True, default="")
    version: Mapped[int] = mapped_column(default=1)
    role: Mapped[str] = mapped_column(default="")
    signer_id: Mapped[str] = mapped_column(index=True, default="")
    comment: Mapped[str] = mapped_column(default="")
    reauthenticated: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
