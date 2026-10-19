# -*- coding: utf-8 -*-
"""把 apps/console/dist 同步进 Python 包 src/pmx/_console。

为什么需要这一步：后端优先服务**包内**快照（打包成 exe 后要自包含），
所以只跑 `npx vite build` 不够，改了前端不同步，服务起来看到的还是旧界面。
CI 与本地构建都应显式调用本脚本，而不是靠人记得拷贝（见清单 4.5）。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "console" / "dist"
DST = ROOT / "src" / "pmx" / "_console"


def main() -> int:
    if not (SRC / "index.html").exists():
        print("前端未构建：先在 apps/console 执行 npx vite build", file=sys.stderr)
        return 1
    if DST.exists():
        shutil.rmtree(DST)
    shutil.copytree(SRC, DST)
    files = sum(1 for _ in DST.rglob("*") if _.is_file())
    print(f"已同步前端快照：{SRC} -> {DST}（{files} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
