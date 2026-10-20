# -*- coding: utf-8 -*-
"""模型域模型（MOD-01 定义、MOD-02 复现三要素、MOD-03 QG3 评审）。"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..gov.models import utcnow

STATE_DRAFT, STATE_REVIEW, STATE_RELEASED = "草稿", "评审中", "已放行"

# 参数约束（MOD-01 验收③）：越界要在提交时给出具体约束提示
PARAM_CONSTRAINTS: dict[str, dict[str, object]] = {
    "CL": {"min_exclusive": 0, "unit": "L/h", "desc": "清除率必须为正"},
    "V": {"min_exclusive": 0, "unit": "L", "desc": "分布容积必须为正"},
    "V2": {"min_exclusive": 0, "unit": "L", "desc": "周边室容积必须为正"},
    "Q": {"min_exclusive": 0, "unit": "L/h", "desc": "室间清除率必须为正"},
    "ka": {"min_exclusive": 0, "unit": "1/h", "desc": "吸收速率常数必须为正"},
    "F": {"min_exclusive": 0, "max_inclusive": 1, "unit": "—", "desc": "生物利用度须在 (0, 1]"},
    "tlag": {"min_inclusive": 0, "unit": "h", "desc": "滞后时间不得为负"},
    "Vmax": {"min_exclusive": 0, "unit": "mg/h", "desc": "最大消除速率必须为正"},
    "Km": {"min_exclusive": 0, "unit": "mg/L", "desc": "米氏常数必须为正"},
}

STRUCTURES = ("一室", "二室", "三室")
ABSORPTIONS = ("静脉推注", "静脉滴注", "一级吸收", "零级吸收", "无")


def new_id(prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(f'{prefix}{utcnow()}'.encode()).hexdigest()[:12]}"


class ModelDefinition(Base):
    """模型定义：结构、参数与初值、随机效应、协变量、绑定的数据集版本。

    同一模型同一版本**不允许就地修改**（MOD-01 验收②）：改则另存新版本并递增版本号。
    """

    __tablename__ = "mod_definition"
    __table_args__ = (UniqueConstraint("code", "version", name="uq_model_version"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("mdl"))
    project_id: Mapped[str] = mapped_column(index=True)
    code: Mapped[str] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(default="")
    structure: Mapped[dict] = mapped_column(JSON, default=dict)      # 房室数/吸收方式
    params: Mapped[dict] = mapped_column(JSON, default=dict)         # 参数与初值
    random_effects: Mapped[dict] = mapped_column(JSON, default=dict)  # 个体间/个体内/残差
    covariates: Mapped[list] = mapped_column(JSON, default=list)
    variables: Mapped[list] = mapped_column(JSON, default=list)       # 引用的数据列
    assumptions: Mapped[list] = mapped_column(JSON, default=list)     # 结构假设 + 依据
    dataset_code: Mapped[str] = mapped_column(default="")
    dataset_version: Mapped[int] = mapped_column(default=1)
    state: Mapped[str] = mapped_column(default=STATE_DRAFT, index=True)
    author: Mapped[str] = mapped_column(default="")
    derived_from: Mapped[str] = mapped_column(default="")
    definition_hash: Mapped[str] = mapped_column(default="")
    opinions: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def ref(self) -> str:
        return f"{self.code}@{self.version}"


class Reproducibility(Base):
    """复现三要素绑定：引擎版本、数据版本哈希、运行环境快照（MOD-02）。"""

    __tablename__ = "mod_reproducibility"

    model_id: Mapped[str] = mapped_column(primary_key=True)
    engine_ref: Mapped[str] = mapped_column(default="")
    engine_image: Mapped[str] = mapped_column(default="")     # 归档镜像，供主版本变更后复算
    data_hash: Mapped[str] = mapped_column(default="")
    env_snapshot: Mapped[str] = mapped_column(default="")
    marked: Mapped[bool] = mapped_column(default=False)
    missing: Mapped[list] = mapped_column(JSON, default=list)
    marked_by: Mapped[str] = mapped_column(default="")
    marked_at: Mapped[datetime | None] = mapped_column(default=None)


class RecomputeRecord(Base):
    """一次复算的留痕：用了哪个镜像、数据哈希是多少、结论是否一致。"""

    __tablename__ = "mod_recompute"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("rcp"))
    model_id: Mapped[str] = mapped_column(index=True)
    engine_ref: Mapped[str] = mapped_column(default="")
    engine_image: Mapped[str] = mapped_column(default="")
    used_archived_image: Mapped[bool] = mapped_column(default=False)
    data_hash: Mapped[str] = mapped_column(default="")
    consistent: Mapped[bool] = mapped_column(default=False)
    differences: Mapped[list] = mapped_column(JSON, default=list)
    actor: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# 拟合方法白名单：比较时只有同方法、同数据集、同引擎的结果才谈得上「可比」
FIT_METHODS = ("FO", "FOCE", "SAEM", "其他")


class FitResult(Base):
    """一次拟合的目标函数与规模（MOD-04 的数据基础）。

    为什么单独建表而不是塞进 run_task.params：目标函数值、参数个数与观测数
    是**统计比较的输入**，需要结构化、可查询、可审计；塞进 JSON 里既查不了，
    也没法在比较时稳定判断「能不能比」。

    刻意不在这里算 AIC/BIC：本平台的 OFV 是加权目标函数，不保证等于
    -2 log-likelihood；用错口径算出来的 AIC/BIC 看起来标准，实际上不可比。
    """

    __tablename__ = "mod_fit_result"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: new_id("fit"))
    project_id: Mapped[str] = mapped_column(index=True)
    model_id: Mapped[str] = mapped_column(index=True)
    model_ref: Mapped[str] = mapped_column(default="")
    dataset_code: Mapped[str] = mapped_column(default="")
    dataset_version: Mapped[int] = mapped_column(default=1)
    engine_ref: Mapped[str] = mapped_column(default="")
    method: Mapped[str] = mapped_column(default="FO")
    ofv: Mapped[float] = mapped_column(default=0.0)
    n_params: Mapped[int] = mapped_column(default=0)
    n_obs: Mapped[int] = mapped_column(default=0)
    converged: Mapped[bool] = mapped_column(default=False)
    experimental: Mapped[bool] = mapped_column(default=False)
    source_task_id: Mapped[str] = mapped_column(default="")
    note: Mapped[str] = mapped_column(default="")
    created_by: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
