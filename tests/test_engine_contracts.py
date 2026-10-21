# -*- coding: utf-8 -*-
"""共享内核接口契约与参考求解器的验收测试。

契约部分对齐 V2.1 §4.1 的三条工程约定；求解器部分验收敛阶与解析解精度
（双实现交叉验证里「第二实现」的自证）。
"""

from __future__ import annotations

import math

import pytest

from pmx.engine.contracts import (TASK_TYPES, ContractError, EngineManifest,
                                 EnvironmentSnapshot, ReproducibilityTriple, TaskResult,
                                 TaskSpec, VERIFICATION_FOR_CHANGE, validate_dispatch)
from pmx.engine.solver import (convergence_order, implicit_trapezoid, rk4, rk45)

MANIFEST = dict(engine_code="NLME", version="2.1.0",
                capability={"analyses": ["FOCE-I", "SAEM"]},
                io_contract={"input": "dataset:L1", "output": "params+diagnostics+plots"},
                resource_profile={"cpu": 8, "mem_gb": 32},
                kernel_build="pmx-core-2.1.5+gcc13.2", numeric_libs=("openblas-0.3.26",),
                supported_task_types=("NLME",))


def manifest(**over) -> EngineManifest:
    return EngineManifest(**{**MANIFEST, **over})


# ---------------- 契约：注册 ----------------

def test_注册三要素缺一即无效():
    """§4.1 ①：能力声明/输入输出契约/资源画像缺一不可。"""
    for missing in ("capability", "io_contract", "resource_profile"):
        with pytest.raises(ContractError) as exc:
            manifest(**{missing: {}}).validate()
        assert missing in str(exc.value)
        assert "注册无效" in str(exc.value)


def test_版本必须是语义化版本():
    with pytest.raises(ContractError):
        manifest(version="v2").validate()


def test_输入输出契约必须声明输入与输出():
    with pytest.raises(ContractError) as exc:
        manifest(io_contract={"input": "x"}).validate()
    assert "output" in str(exc.value)


def test_声明未知任务类型被拒():
    with pytest.raises(ContractError):
        manifest(supported_task_types=("NCA", "魔法分析")).validate()


def test_变更级别决定验证方式():
    """§4.1 ②：主版本全量重验、次版本增量、修订号回归。"""
    base = manifest(version="2.1.0")
    assert base.change_level_to("3.0.0") == "major"
    assert base.change_level_to("2.2.0") == "minor"
    assert base.change_level_to("2.1.1") == "patch"
    assert VERIFICATION_FOR_CHANGE["major"] == "全量基准验证"
    assert VERIFICATION_FOR_CHANGE["patch"] == "回归验证"


# ---------------- 契约：调度与复现 ----------------

def test_未验证或已停用的引擎禁止承接任务():
    """§4.1 ①②：必须显式报错，不允许就近版本静默代偿。"""
    with pytest.raises(ContractError) as exc:
        validate_dispatch(manifest=manifest(), verified=False)
    assert "禁止承接正式任务" in str(exc.value)
    with pytest.raises(ContractError) as exc2:
        validate_dispatch(manifest=manifest(), verified=True, disabled=True)
    assert "已停用" in str(exc2.value)


def test_能力声明与实际调用不匹配则报错():
    with pytest.raises(ContractError) as exc:
        validate_dispatch(manifest=manifest(), verified=True, requested_task_type="PBPK")
    assert "未声明支持 PBPK" in str(exc.value)
    validate_dispatch(manifest=manifest(), verified=True, requested_task_type="NLME")


def test_环境快照必须含内核编译标识与数值库版本():
    """§4.1 ③：否则跨环境结果不具备可比性。"""
    with pytest.raises(ContractError) as exc:
        EnvironmentSnapshot(python_version="3.13", kernel_build="", numeric_libs=()).validate()
    assert "内核编译标识" in str(exc.value)
    with pytest.raises(ContractError) as exc2:
        EnvironmentSnapshot(python_version="3.13", kernel_build="x", numeric_libs=()).validate()
    assert "数值库版本" in str(exc2.value)


def test_复现三要素缺项阻断归档():
    env = EnvironmentSnapshot(python_version="3.13", kernel_build="pmx-core-2.1.5",
                              numeric_libs=("openblas-0.3.26",))
    with pytest.raises(ContractError):
        ReproducibilityTriple(engine_ref="", data_hash="d" * 64, environment=env).validate()
    triple = ReproducibilityTriple(engine_ref="NLME@2.1.0", data_hash="d" * 64,
                                   environment=env)
    triple.validate()
    assert "kernel=pmx-core-2.1.5" in triple.as_dict()["environment"]


def test_结果状态非成功不得归档():
    result = TaskResult(task_id="t1", status="中断")
    with pytest.raises(ContractError) as exc:
        result.validate_for_archive()
    assert "不得归档" in str(exc.value)


def test_任务模型必填项与引擎引用格式():
    TaskSpec(task_id="t1", task_type="NLME", engine_ref="NLME@2.1.0",
             dataset_ref="DS@1").validate()
    with pytest.raises(ContractError):
        TaskSpec(task_id="t1", task_type="魔法", engine_ref="NLME@2.1.0",
                 dataset_ref="DS@1").validate()
    with pytest.raises(ContractError):
        TaskSpec(task_id="t1", task_type="NLME", engine_ref="NLME", dataset_ref="DS@1").validate()


def test_任务类型与运行域口径一致():
    assert TASK_TYPES == ("NCA", "NLME", "PBPK", "PBBM", "贝叶斯", "QSP", "优化", "模型模拟")


# ---------------- 参考求解器 ----------------

def test_rk4收敛阶约为四阶():
    """dy/dt = -y，解析解 e^{-t}。RK4 的实测收敛阶应接近 4。"""
    report = convergence_order(lambda t, y: [-y[0]], lambda t: [math.exp(-t)], [1.0], 1.0,
                               [10, 20, 40, 80], method="rk4")
    assert 3.8 <= report["estimated_order"] <= 4.2, report


def test_rk4末值精度优于百万分之一():
    result = rk4(lambda t, y: [-y[0]], [1.0], 0.0, 1.0, 0.001)
    assert abs(result.final[0] - math.exp(-1.0)) < 1e-6


def test_rk45自适应精度与步数():
    result = rk45(lambda t, y: [-y[0]], [1.0], 0.0, 1.0, rtol=1e-10, atol=1e-12)
    assert abs(result.final[0] - math.exp(-1.0)) < 1e-8
    assert result.steps < 200 and result.method == "rk45"


def test_刚性系统用隐式法能算():
    """dy/dt = -1000(y - cos t) - sin t（刚性）：显式法要极小时步，隐式法可大步长。"""
    def f(t, y):
        return [-1000 * (y[0] - math.cos(t)) - math.sin(t)]

    result = implicit_trapezoid(f, [1.0], 0.0, 0.1, 0.001)
    assert abs(result.final[0] - math.cos(0.1)) < 1e-3


def test_双实现互相对照():
    """两条实现路径互相印证（C++ 内核就绪后，它就是第三份对照）。"""
    f = lambda t, y: [-2.0 * y[0]]                      # noqa: E731
    exact = lambda t: [math.exp(-2.0 * t)]              # noqa: E731
    fixed = rk4(f, [1.0], 0.0, 0.5, 0.0005)
    adaptive = rk45(f, [1.0], 0.0, 0.5, rtol=1e-10, atol=1e-12)
    assert abs(fixed.final[0] - adaptive.final[0]) < 1e-8
    assert abs(adaptive.final[0] - exact(0.5)[0]) < 1e-8


def test_奇异雅可比会明确报错():
    with pytest.raises(ValueError):
        from pmx.engine.solver import _solve_linear

        _solve_linear([[0.0, 0.0], [0.0, 0.0]], [1.0, 1.0])
