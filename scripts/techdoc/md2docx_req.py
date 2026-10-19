# -*- coding: utf-8 -*-
"""把《定量药理学工作台需求分析》Markdown 转成 Word 交付稿。

复用 md2docx.py 的样式口径（字体/层级/目录/页脚），仅替换源与输出路径，
使需求分析与技术方案交付稿版式一致。样式实现从 md2docx 导入复用，避免两处漂移。

用法：python scripts/techdoc/md2docx_req.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("md2docx_base", HERE / "md2docx.py")
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

ROOT = HERE.parents[1]
SRC = ROOT / "notes" / "定量药理学工作台需求分析.md"
OUT = ROOT / "stage3" / "定量药理学工作台需求分析.docx"


def main() -> None:
    _base.SRC = SRC
    _base.OUT = OUT
    _base.main()


if __name__ == "__main__":
    main()
