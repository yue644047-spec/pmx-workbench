# -*- coding: utf-8 -*-
"""统计仓库现状并生成 docs/STATS.md。

为什么要有这个脚本：README/开发说明里的「多少条路由、多少个用例」是人手写的，
改代码时没人回去改，于是文档越写越不可信（清单 P0-8）。这里把数字变成生成物，
文档只引用结果，评审时不用猜哪句是真的。

用法：
    PYTHONPATH=src python scripts/stats.py          # 生成/覆盖 docs/STATS.md
    PYTHONPATH=src python scripts/stats.py --check  # 只比对，不一致返回 1（给 CI 用）
"""

from __future__ import annotations

import ast
import datetime as _dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "STATS.md"


def count_test_functions() -> tuple[int, int]:
    """返回 (测试函数数, 测试文件数)。用 AST，不 import，避免副作用。"""
    files = sorted(p for p in (ROOT / "tests").rglob("test_*.py"))
    total = 0
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        total += sum(1 for node in ast.walk(tree)
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and node.name.startswith("test_"))
    return total, len(files)


def count_lines(pattern: str, suffixes: tuple[str, ...], skip: tuple[str, ...] = ()) -> int:
    total = 0
    for path in ROOT.glob(pattern):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if any(part in skip for part in path.parts):
            continue
        total += sum(1 for _ in path.open(encoding="utf-8", errors="ignore"))
    return total


def route_count() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from pmx.api.app import create_app
    return len(create_app().routes)


def collect() -> dict[str, object]:
    tests, test_files = count_test_functions()
    src_lines = 0
    for path in (ROOT / "src" / "pmx").rglob("*.py"):
        src_lines += sum(1 for _ in path.open(encoding="utf-8", errors="ignore"))
    jsx_lines = 0
    for path in (ROOT / "apps" / "console" / "src").rglob("*"):
        if path.is_file() and path.suffix in {".jsx", ".js", ".css"}:
            jsx_lines += sum(1 for _ in path.open(encoding="utf-8", errors="ignore"))
    cpp_lines = 0
    for path in (ROOT / "engines").rglob("*"):
        if path.is_file() and path.suffix in {".cpp", ".h", ".hpp", ".cc"}:
            cpp_lines += sum(1 for _ in path.open(encoding="utf-8", errors="ignore"))
    return {
        "date": _dt.date.today().isoformat(),
        "routes": route_count(),
        "tests": tests,
        "test_files": test_files,
        "src_lines": src_lines,
        "jsx_lines": jsx_lines,
        "cpp_lines": cpp_lines,
    }


def render(data: dict[str, object]) -> str:
    return (
        "# 仓库现状（生成物，勿手改）\n\n"
        f"> 截至 {data['date']}。由 `PYTHONPATH=src python scripts/stats.py` 生成；\n"
        "> 与本文件不一致时以本文件为准，改文档的人只引用、不抄数字（清单 P0-8）。\n\n"
        "| 维度 | 数量 | 口径 |\n"
        "| --- | --- | --- |\n"
        f"| 路由 | {data['routes']} 条 | `create_app()` 实际注册的路由数（含静态与探针） |\n"
        f"| 测试函数 | {data['tests']} 个 | `tests/test_*.py` 里 `test_` 开头的函数，AST 统计 |\n"
        f"| 测试文件 | {data['test_files']} 个 | 同上 |\n"
        f"| 后端代码 | {data['src_lines']} 行 | `src/pmx/**/*.py` 行数 |\n"
        f"| 前端代码 | {data['jsx_lines']} 行 | `apps/console/src` 下 jsx/js/css 行数 |\n"
        f"| 数值内核 | {data['cpp_lines']} 行 | `engines/` 下 C++ 源码行数 |\n"
    )


def main() -> int:
    data = collect()
    text = render(data)
    check = "--check" in sys.argv
    if check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != text:
            print("docs/STATS.md 与仓库现状不一致：重跑 scripts/stats.py", file=sys.stderr)
            return 1
        print("docs/STATS.md 与仓库现状一致")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"已生成 {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
