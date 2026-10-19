# -*- coding: utf-8 -*-
"""把 scripts/techdoc 下的片段拼成《定量药理学工作台技术方案》，并做结构自检。

片段是手工撰写的正文，本脚本只负责拼接、两处口径修正与自检：
  1. 3.8 与 3.10 在同一片段里，拆开后让 3.9 插在中间；
  2. AI 章的卡片标题统一为 `#### AI-XX`，与第 6 章口径一致。

改了片段后重跑本脚本即可刷新正文；不要手改生成的 Markdown。

用法：python scripts/techdoc/assemble.py
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRAG = ROOT / "scripts" / "techdoc"
OUT = ROOT / "notes" / "定量药理学工作台技术方案.md"

ORDER = [
    "partA.md",
    "03-01-prj-doc.md",
    "03-03-ext-dat.md",
    "03-05-mod-run.md",
    "03-07-ana.md",
    "_rep.md",
    "03-09-gov.md",
    "_reg.md",
    "04-01-eng-core.md",
    "04-02-eng-adv.md",
    "05-ai.md",
    "06-api-plt.md",
    "07-impl-risk-appendix.md",
]

EXPECT = {"PRJ": 5, "DOC": 4, "EXT": 8, "DAT": 6, "MOD": 5, "RUN": 6, "ANA": 14,
          "REP": 5, "GOV": 8, "REG": 6, "AI": 13, "API": 3, "SDK": 3, "CLI": 1, "PLT": 8}

# V2.0 新增/重写单元的结构自检锚点（section 标题 → 期望恰好出现一次）
V2_SECTIONS = [
    "## 导读",
    "### 1.10 性能预算与容量分解",
    "### 3.11 数据治理细则",
    "### 5.1 AI 能力清单",
    "### 5.2 AI 风险与治理细则",
    "### 6.2 接口契约与示例",
    "### 6.3 平台底座",
    "### 6.4 安全与威胁模型",
    "### 7.6 测试与验证策略",
]

# V2.0 结构重组锚点：这些旧标题必须已不存在
V2_REMOVED = ["## 编制说明", "### 6.2 平台底座", "### 6.3 数据治理细则"]


def split_rep_reg() -> None:
    """3.8 REP 与 3.10 REG 原在一个片段里，拆成两份以便 3.9 插在中间。"""
    text = (FRAG / "03-08-rep-reg.md").read_text(encoding="utf-8")
    marker = "### 3.10 REG 注册申报"
    if marker not in text:
        raise SystemExit("03-08-rep-reg.md 里找不到 3.10 的分界")
    head, tail = text.split(marker, 1)
    (FRAG / "_rep.md").write_text(head.rstrip() + "\n", encoding="utf-8")
    (FRAG / "_reg.md").write_text(marker + tail, encoding="utf-8")


def main() -> None:
    split_rep_reg()
    parts = []
    for name in ORDER:
        path = FRAG / name
        if not path.exists():
            raise SystemExit(f"缺片段：{name}")
        text = path.read_text(encoding="utf-8").strip()
        if name == "05-ai.md":
            text = re.sub(r"^### 5\.\d+ (AI-\d+)", r"#### \1", text, flags=re.M)
        parts.append(text)
    doc = "\n\n".join(parts) + "\n"
    doc = doc.replace("95 个功能点中 73 个业务功能点", "95 个功能点中 67 个业务功能点")
    OUT.write_text(doc, encoding="utf-8")

    cards = re.findall(r"^#### ([A-Z]{2,3}-\d{2}) ", doc, flags=re.M)
    counts: dict[str, int] = {}
    for c in cards:
        head = c.split("-")[0]
        counts[head] = counts.get(head, 0) + 1
    bad = {k: (counts.get(k, 0), v) for k, v in EXPECT.items() if counts.get(k, 0) != v}
    print(f"写入 {OUT}\n字符数 {len(doc)}，行数 {doc.count(chr(10))}")
    print(f"功能卡 {len(cards)} 张 / 应为 {sum(EXPECT.values())} 张")
    if bad:
        raise SystemExit(f"功能卡数量不符：{bad}")

    # V2.0 结构自检
    for s in V2_SECTIONS:
        n = len(re.findall(re.escape(s), doc))
        if n != 1:
            raise SystemExit(f"V2.0 结构锚点异常：{s!r} 出现 {n} 次（应为 1 次）")
    for s in V2_REMOVED:
        if re.search(r"^" + re.escape(s) + r"$", doc, flags=re.M):
            raise SystemExit(f"V2.0 结构残留：旧标题 {s!r} 仍存在")
    print(f"V2.0 结构锚点 {len(V2_SECTIONS)} 项全过；旧标题已清除 {len(V2_REMOVED)} 项")

    # 第 3 章小节编号必须严格递增（3.1 → 3.11）
    ch3 = re.findall(r"^### (3\.\d+) ", doc, flags=re.M)
    want3 = [f"3.{i}" for i in range(1, len(ch3) + 1)]
    if ch3 != want3:
        raise SystemExit(f"第 3 章小节编号不连续：实际 {ch3}，期望 {want3}")
    print(f"第 3 章小节编号连续：3.1–3.{len(ch3)}")

    yan = len(re.findall(r"^\*\*验收标准\*\*", doc, flags=re.M))
    you = len(re.findall(r"^\*\*优先级\*\*", doc, flags=re.M))
    print(f"验收标准 {yan} 处 / 优先级 {you} 处（95 张卡应为 95/95）")
    if yan != 95 or you != 95:
        raise SystemExit(f"新增字段数量不符：验收标准 {yan}、优先级 {you}")

    print("结构自检通过；[待填写] " + str(len(re.findall(r"\[待填写\]", doc))) + " 处")


if __name__ == "__main__":
    main()
