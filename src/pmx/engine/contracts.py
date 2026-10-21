# -*- coding: utf-8 -*-
"""共享内核接口契约（引擎框架 1.5.1 / 内核冻结 2.1.5）。

这一份是**唯一口径**：C++20 内核、Python 封装层、运行服务、各引擎都按它对接。
按 V2.1 §4.1 的三条工程约定实现为可执行校验：

  ① 注册三要素（能力声明、输入输出契约、资源画像）缺一即**注册无效**，不入调度；
  ② 版本语义化，升级策略：主版本全量重验、次版本增量验证、修订号回归验证；
     未通过验证的版本**禁止承接正式任务**，禁止「就近版本」静默代偿；
  ③ 复现三要素（引擎版本、数据版本哈希、运行环境快照）必须完整且可重放，
     环境快照须含**内核编译标识与数值库版本**，否则跨环境结果不可比。

为什么要先冻结：文档明确「共享内核冻结延误即全链滑期」（风险 R-17），
各引擎在冻结前自行发明接口，冻结后会引发全量返工。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

KERNEL_BASELINE = "C++20 + ISO 标准库 + BLAS/LAPACK"
FORBIDDEN_KERNEL_DEPS = ("商业数值库", "闭源求解器")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")

TASK_TYPES = ("NCA", "NLME", "PBPK", "PBBM", "贝叶斯", "QSP", "优化", "模型模拟")

ChangeLevel = Literal["major", "minor", "patch"]


class ContractError(ValueError):
    """契约不满足：注册/调度/归档都应据此拒绝。"""


@dataclass(frozen=True)
class EngineManifest:
    """引擎注册信息。三要素缺一即无效（§4.1 ①）。"""

    engine_code: str
    version: str
    capability: dict[str, Any]          # 能力声明：能做哪些分析
    io_contract: dict[str, Any]         # 输入输出契约：字段、类型、量纲
    resource_profile: dict[str, Any]    # 资源画像：核数、内存、GPU
    kernel_build: str = ""              # 内核编译标识（环境快照要素）
    numeric_libs: tuple[str, ...] = ()  # 数值库及版本（环境快照要素）
    supported_task_types: tuple[str, ...] = ()

    def validate(self) -> None:
        missing = [name for name, part in (("capability", self.capability),
                                           ("io_contract", self.io_contract),
                                           ("resource_profile", self.resource_profile))
                   if not part]
        if missing:
            raise ContractError(f"注册三要素缺失，注册无效：{missing}")
        if not SEMVER.match(self.version):
            raise ContractError(f"版本号必须是语义化版本：{self.version!r}")
        unknown = [t for t in self.supported_task_types if t not in TASK_TYPES]
        if unknown:
            raise ContractError(f"声明了未知任务类型：{unknown}（限 {TASK_TYPES}）")
        for field_name in ("input", "output"):
            if field_name not in self.io_contract:
                raise ContractError(f"输入输出契约必须声明 {field_name}：{self.io_contract}")

    @property
    def ref(self) -> str:
        return f"{self.engine_code}@{self.version}"

    def change_level_to(self, other: str) -> ChangeLevel:
        """相对另一个版本属于哪一级变更，决定要跑哪种验证（§4.1 ②）。"""
        a, b = SEMVER.match(self.version), SEMVER.match(other)
        if not a or not b:
            raise ContractError("版本号不是语义化版本，无法判定变更级别")
        if a.group(1) != b.group(1):
            return "major"
        if a.group(2) != b.group(2):
            return "minor"
        return "patch"


VERIFICATION_FOR_CHANGE: dict[ChangeLevel, str] = {
    "major": "全量基准验证",
    "minor": "增量验证",
    "patch": "回归验证",
}


@dataclass(frozen=True)
class EnvironmentSnapshot:
    """运行环境快照。缺内核编译标识或数值库版本 → 跨环境结果不可比（§4.1 ③）。"""

    python_version: str
    kernel_build: str
    numeric_libs: tuple[str, ...]
    os_platform: str = ""

    def validate(self) -> None:
        if not self.kernel_build:
            raise ContractError("环境快照缺少内核编译标识，跨环境结果不具备可比性")
        if not self.numeric_libs:
            raise ContractError("环境快照缺少数值库版本，跨环境结果不具备可比性")

    def as_text(self) -> str:
        return (f"python={self.python_version}; kernel={self.kernel_build}; "
                f"libs={','.join(self.numeric_libs)}; os={self.os_platform}")


@dataclass(frozen=True)
class ReproducibilityTriple:
    """复现三要素：任一缺失即复现失败并阻断归档（§4.1 ③）。"""

    engine_ref: str
    data_hash: str
    environment: EnvironmentSnapshot

    def validate(self) -> None:
        missing = [name for name, value in (("引擎版本", self.engine_ref),
                                            ("数据版本哈希", self.data_hash)) if not value]
        if missing:
            raise ContractError(f"复现三要素缺项，阻断归档：{missing}")
        self.environment.validate()

    def as_dict(self) -> dict[str, Any]:
        return {"engine_ref": self.engine_ref, "data_hash": self.data_hash,
                "environment": self.environment.as_text()}


@dataclass
class TaskSpec:
    """统一任务模型：登记、优先级、断点续跑都建立在这上面。"""

    task_id: str
    task_type: str
    engine_ref: str
    dataset_ref: str
    params: dict[str, Any] = field(default_factory=dict)
    model_ref: str = ""
    seed: int | None = None
    checkpoint_interval: int | None = None
    priority: str = "生产"

    def validate(self) -> None:
        if self.task_type not in TASK_TYPES:
            raise ContractError(f"未知任务类型：{self.task_type}（限 {TASK_TYPES}）")
        for name, value in (("task_id", self.task_id), ("engine_ref", self.engine_ref),
                            ("dataset_ref", self.dataset_ref)):
            if not value:
                raise ContractError(f"任务缺少必填项：{name}")
        if "@" not in self.engine_ref:
            raise ContractError(f"引擎引用须为 code@version 形式：{self.engine_ref}")


@dataclass
class TaskResult:
    """结构化结果 + 图表对象 + 诊断指标（§4.1 关键接口）。"""

    task_id: str
    status: Literal["成功", "失败", "中断"]
    parameters: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    plots: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    reproducibility: ReproducibilityTriple | None = None

    def validate_for_archive(self) -> None:
        """归档前校验：复现三要素必须完整且可重放。"""
        if self.status != "成功":
            raise ContractError(f"任务状态为「{self.status}」，不得归档为可复现结果")
        if self.reproducibility is None:
            raise ContractError("结果未携带复现三要素，阻断归档")
        self.reproducibility.validate()


def validate_dispatch(*, manifest: EngineManifest, verified: bool, disabled: bool = False,
                       requested_task_type: str = "") -> None:
    """调度前校验：注册有效性 + 验证状态 + 能力声明匹配（§4.1 ①②）。

    全部必须**显式报错**，不允许「就近版本」或「自动换算」静默代偿。
    """
    manifest.validate()
    if disabled:
        raise ContractError(f"引擎 {manifest.ref} 已停用，不得承接任务")
    if not verified:
        raise ContractError(f"引擎 {manifest.ref} 未通过基准验证，禁止承接正式任务")
    if requested_task_type and manifest.supported_task_types and \
            requested_task_type not in manifest.supported_task_types:
        raise ContractError(
            f"能力声明与实际调用不匹配：{manifest.ref} 未声明支持 {requested_task_type}"
            f"（声明：{list(manifest.supported_task_types)}）")
