# -*- coding: utf-8 -*-
"""把技术方案 V2.0 docx 抽成结构化 JSON：顺序块 + 功能卡 + 表格。

块序列（blocks）保留标题层级与正文顺序，用于取引擎章（第 4 章）各节的正文；
功能卡（cards）按「Heading 3 + 六个字段段落」识别。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "stage3" / "定量药理学工作台技术方案（总体设计·功能级细化）V2.1.docx"
OUT = ROOT / "working" / "_v21_extract.json"

CARD_ID = re.compile(r"^([A-Z]{2,3})-(\d{2})\s+(.*)$")
FIELDS = ["做什么", "输入 → 处理 → 输出", "数据与接口", "异常与边界", "留痕与合规",
          "验收标准", "优先级", "落点"]


def kind_of(para) -> str:
    st = para.style.name or ""
    if st == "Title":
        return "title"
    for n in (1, 2, 3):
        if st.startswith(f"Heading {n}"):
            return f"h{n}"
    return "p"


def main() -> None:
    doc = Document(SRC)
    blocks: list[dict] = []
    cards: list[dict] = []
    cur_card: dict | None = None
    cur_h1 = cur_h2 = ""

    def flush() -> None:
        nonlocal cur_card
        if cur_card:
            cards.append(cur_card)
            cur_card = None

    for para in doc.paragraphs:
        kind = kind_of(para)
        text = para.text.strip()
        if not text:
            continue
        if kind in ("title", "h1", "h2", "h3"):
            flush()
        if kind != "p":
            blocks.append({"kind": kind, "text": text})
        else:
            blocks.append({"kind": "p", "h1": cur_h1, "h2": cur_h2, "text": text})
        if kind == "h1":
            cur_h1, cur_h2 = text, ""
        elif kind == "h2":
            cur_h2 = text
        elif kind == "h3":
            m = CARD_ID.match(text)
            if m:
                cur_card = {"id": f"{m.group(1)}-{m.group(2)}", "domain": m.group(1),
                            "title": m.group(3).strip(), "section": cur_h2,
                            "chapter": cur_h1, "fields": {}}
            continue
        if cur_card is not None and kind == "p":
            for label in FIELDS:
                if text.startswith(label):
                    cur_card["fields"][label] = text[len(label):].lstrip("：: ").strip()
                    break
    flush()

    tables = []
    for t in doc.tables:
        tables.append([[c.text.strip() for c in row.cells] for row in t.rows])

    OUT.write_text(json.dumps({"blocks": blocks, "cards": cards, "tables": tables},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"块 {len(blocks)} / 卡片 {len(cards)} / 表格 {len(tables)}")
    print("按域：", dict(Counter(c["domain"] for c in cards)))
    miss = [c["id"] for c in cards if len(c["fields"]) < 6]
    print("字段不全：", miss if miss else "无")


if __name__ == "__main__":
    main()

