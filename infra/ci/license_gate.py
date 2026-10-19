# -*- coding: utf-8 -*-
"""依赖许可证与组件准入门禁（PLT-06 验收③）。

两道检查：
  1. **准入登记**：pyproject 里声明的每个直接依赖都必须在
     `infra/ci/components.json`（由 scripts/techdoc/gen_components.py 生成，
     逐条带《技术方案》出处）里登记过且许可证为宽松型；未登记的依赖一律拦下。
  2. **判定拦截**：台账里判定为「仅作对标基准 / 禁止」的组件不得出现在依赖里
     （例如 NONMEM/nlmixr/SciPy 只允许用来对答案）。

局限（须在部署期补齐）：只覆盖**直接依赖**；完整的 SBOM 与传递依赖扫描
需要接入真实扫描器（pip-audit / Syft 等），待 CI 环境就绪后替换。
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "infra" / "ci" / "components.json"

ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause",
                    "PostgreSQL", "ISC", "PSF-2.0"}


def normalize(name: str) -> str:
    return re.split(r"[<>=!~\[; ]", name.strip(), maxsplit=1)[0].lower()


def main() -> int:
    # Windows 控制台默认是 GBK，台账引文里有「›」这类符号，不换成 UTF-8 会直接崩
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover - 老解释器
        pass

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = list(data["project"].get("dependencies", []))
    extras = data["project"].get("optional-dependencies", {})
    for group, items in extras.items():
        deps += list(items)

    components: list[dict] = []
    packages: dict[str, str] = {}
    if REGISTRY.exists():
        registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        components = registry.get("components", [])
        packages = registry.get("python_packages", {})
    else:
        print("警告：缺少 infra/ci/components.json，准入检查降级为「无台账」")
        print("      重新生成：python scripts/techdoc/gen_components.py")

    problems: list[str] = []
    for dep in deps:
        name = normalize(dep)
        license_ = packages.get(name)
        if license_ is None:
            problems.append(
                f"未登记准入的依赖：{name}（须先在 scripts/techdoc/gen_components.py "
                "登记用途与出处，再跑一次生成台账）")
        elif license_ not in ALLOWED_LICENSES:
            problems.append(f"许可证不在白名单：{name} → {license_}")

    dep_names = {normalize(d) for d in deps}
    for component in components:
        if component.get("status") not in ("benchmark-only", "forbidden"):
            continue
        first = re.split(r"[（(]", component["name"])[0].strip().lower()
        if first and first in dep_names:
            problems.append(
                f"组件「{component['name']}」判定为 {component['status']}，不得进入依赖；"
                f"出处：{component.get('basis', '')[:60]}")

    if problems:
        print("组件准入门禁未通过：")
        for p in problems:
            print("  -", p)
        return 1
    print(f"组件准入门禁通过：{len(deps)} 个依赖均已登记且为宽松型许可"
          f"（台账 {len(components)} 项）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
