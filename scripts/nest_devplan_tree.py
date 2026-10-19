# -*- coding: utf-8 -*-
"""把 开发计划.md 从平铺列表改成「每个智能体一个分支」的树。

只动结构（分组行 + 缩进 + 旧队列的勾），条目正文与 {#pl-…} 坐标逐字保留 ——
那些坐标由 dsh-plan-keeper 维护，写错就等于把条目和看板待办断开。
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(r"D:\app\pmx-workbench\scripts")))
from gen_devplan import AGENTS  # noqa: E402

PLAN = Path(r"D:\app\pmx-workbench\开发计划.md")
ITEM = re.compile(r"^\s*- \[(?P<mark>[ x])\] (?P<body>.*)$")
RETIRED = re.compile(r"^(P[1-4]-\d|X-\d)(\s|$)")

tag_owner, tag_seq, labels = {}, {}, {}
for _a in AGENTS:
    _name = _a["name"] if _a["name"].startswith(_a["short"]) else _a["short"] + "·" + _a["name"]
    _kind = "支撑智能体" if "（支撑）" in _a["name"] else "引擎智能体"
    labels[_a["short"]] = f"{_kind} · {_a['name'].replace('（支撑）', '')}（{_a['short']}）"
    for _i in range(1, len(_a["items"]) + 1):
        tag_owner[f"{_a['short']}-{_i}"] = _a["short"]
        tag_seq[f"{_a['short']}-{_i}"] = _i


def main() -> None:
    lines = PLAN.read_text(encoding="utf-8").splitlines()

    items, head, cut = [], [], None
    for ln in lines:
        m = ITEM.match(ln)
        if m and m.group("body").startswith("【pmx-workbench】"):
            body = m.group("body")[len("【pmx-workbench】"):]
            items.append((body.split(" ", 1)[0], m.group("mark"), ln.strip()))
        if ln.strip() == "## 开发计划":
            cut = len(head)
        head.append(ln)
    if cut is None:
        raise SystemExit("文件里没有 ## 开发计划 这一节")

    print(f"读到条目 {len(items)} 条")
    buckets, unknown = {}, []
    for tag, mark, raw in items:
        if RETIRED.match(tag):
            buckets.setdefault("__retired__", []).append(raw)
            continue
        owner = tag_owner.get(tag)
        if owner is None:
            unknown.append(tag)
            continue
        buckets.setdefault(owner, []).append((tag_seq[tag], raw))
    if unknown:
        raise SystemExit(f"认不出归属的条目：{unknown}")

    out = head[:cut + 1] + [""]
    for a in AGENTS:
        rows = sorted(buckets.get(a["short"], []))
        if not rows:
            continue
        out.append(f"- [ ] {labels[a['short']]}")
        out.extend("  " + r for _, r in rows)
        out.append("")

    retired = buckets.get("__retired__", [])
    if retired:
        out.append("- [x] 已作废 · 按波次排的旧队列（已换成按智能体分队列）")
        out.extend("  - [x] " + r[r.index("]") + 1:].lstrip() for r in retired)
        out.append("")

    PLAN.write_text("\n".join(out).rstrip("\n") + "\n", encoding="utf-8")
    print(f"写入：{sum(1 for a in AGENTS if buckets.get(a['short']))} 个智能体分支，"
          f"作废 {len(retired)} 条")


if __name__ == "__main__":
    main()
