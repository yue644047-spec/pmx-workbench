# -*- coding: utf-8 -*-
"""构建共享内核（C++20 第一实现）并按 §4.1 冻结口径自检。

为什么用 `zig c++` 而不是 cl/g++：本机没有 MSVC 与 MinGW；ziglang 自带 clang 前端与
libc++，一条命令就能编出 C++20 扩展，且不依赖 Visual Studio。**生产构建应使用
平台既定的工具链**（见 docs/开发说明.md 的环境现状），这里只是让内核在本机可编可验。

用法：
    .venv\\Scripts\\python.exe engines/core/build.py            # 构建并自检
    .venv\\Scripts\\python.exe engines/core/build.py --check    # 只自检
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "engines" / "core"
OUT = CORE / "build"
ZIG = ROOT / ".venv" / "Lib" / "site-packages" / "ziglang" / "zig.exe"


def build() -> Path:
    import pybind11
    import sysconfig

    OUT.mkdir(parents=True, exist_ok=True)
    include_py = sysconfig.get_paths()["include"]
    include_pb = pybind11.get_include()
    sources = [str(CORE / "src" / "solver.cpp"), str(CORE / "src" / "nca.cpp"), str(CORE / "src" / "pk.cpp"), str(CORE / "src" / "nlme.cpp"),
               str(CORE / "src" / "bindings.cpp")]
    target = OUT / f"pmx_core{sysconfig.get_config_var('EXT_SUFFIX') or '.pyd'}"
    # Windows 上扩展必须链接 CPython 的导入库，否则 PyNumber_Long 等符号未定义；
    # 同时加 /FORCE:UNRESOLVED 兜底（扩展在运行时由解释器提供符号）。
    libs_dir = Path(sys.base_prefix) / "libs"
    py_lib = f"python{sys.version_info.major}{sys.version_info.minor}"
    cmd = [
        str(ZIG), "c++", "-std=c++20", "-O2", "-shared", "-fPIC",
        "-Wno-nullability-completeness", "-w",
        f"-I{CORE / 'include'}", f"-I{include_pb}", f"-I{include_py}",
        *sources, "-o", str(target),
    ]
    if libs_dir.exists():
        cmd += [f"-L{libs_dir}", f"-l{py_lib}"]
    print("编译中：", " ".join(cmd[-4:-2]), "->", target.name)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stdout[-2000:])
        print(result.stderr[-4000:])
        raise SystemExit(f"编译失败（退出码 {result.returncode}）")
    print("构建成功：", target)
    return target


def check() -> int:
    """双实现交叉验证：C++ 内核 vs Python 参考实现（V2.1 §4.4，相对误差 ≤ 1e-6）。"""
    import math

    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(OUT))
    try:
        import pmx_core  # type: ignore
    except ImportError:
        print("未找到 pmx_core：先跑 build")
        return 2
    from pmx.engine.solver import rk4 as py_rk4, rk45 as py_rk45

    f = lambda t, y: [-2.0 * y[0]]     # noqa: E731  dy/dt = -2y
    exact = lambda t: math.exp(-2.0 * t)  # noqa: E731

    cpp = pmx_core.rk4(f, [1.0], 0.0, 1.0, 0.001)
    py = py_rk4(f, [1.0], 0.0, 1.0, 0.001)
    cpp_final, py_final = cpp["states"][-1][0], py.states[-1][0]
    rel = abs(cpp_final - py_final) / max(abs(py_final), 1e-300)
    exact_err = abs(cpp_final - exact(1.0))
    print(f"RK4 末值：C++ {cpp_final:.12f} / Python {py_final:.12f}")
    print(f"  两者相对偏差 {rel:.3e}（验收线 1e-6）  对解析解误差 {exact_err:.3e}")

    cpp45 = pmx_core.rk45(f, [1.0], 0.0, 1.0, 1e-10, 1e-12, 0.0, 100000)
    py45 = py_rk45(f, [1.0], 0.0, 1.0, rtol=1e-10, atol=1e-12)
    rel45 = abs(cpp45["states"][-1][0] - py45.states[-1][0]) / abs(py45.states[-1][0])
    print(f"RK45 末值相对偏差 {rel45:.3e}（步数 C++ {cpp45['steps']} / Python {py45.steps}）")

    ok = rel <= 1e-6 and rel45 <= 1e-6
    print("交叉验证：", "通过" if ok else "未通过")
    return 0 if ok else 1


def main() -> int:
    if "--check" not in sys.argv:
        build()
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
