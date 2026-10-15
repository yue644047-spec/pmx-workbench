#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
gen_html_v2.py — 将 final_draft_v2.md（V2.0 深化终稿）程序化转换为
business-modern 样式 HTML，供 html-to-docx 转换使用。

设计要点：
- CSS 直接从 V1.0 模板（formatted-business-modern.html）抽取，保证样式零漂移；
  仅追加 V2.0 新增的 h4 与 code 元素规则。
- Markdown 为唯一内容事实源：H1 标题进入封面，文档属性表进入正文首部，
  其余按 H2/H3/H4/表格/列表/段落规则转换。
- V1.0 的 callout 属 Stage 2 创意富化（非 Markdown 原文），V2.0 不重建。
"""
import html as html_mod
import re
from pathlib import Path

BASE = Path(r"C:\Users\Administrator\WorkBuddy AI\2026-10-16-00-30-41\output\ee8656b1-1ba7-4594-a748-5b72531b4c36")
MD_PATH = BASE / "stage1" / "final_draft_v2.md"
TPL_PATH = BASE / "stage2" / "formatted-business-modern.html"
OUT_PATH = BASE / "stage2" / "formatted-business-modern-v2.html"

DOC_TITLE = "定量药理学工作台设计方案（全部自研技术方案）"
VERSION = "V2.0"

# ---------- 1. 抽取 V1.0 CSS ----------
tpl = TPL_PATH.read_text(encoding="utf-8")
css = re.search(r"<style>(.*?)</style>", tpl, re.S).group(1)
# 追加 V2.0 需要的新增规则：h4（V1.0 无 H4 层级）、行内 code
css += """
/* ===== V2.0 追加：H4 细目层级 ===== */
.report-body h4 {
  font-size: var(--fs-small);
  font-family: var(--ff-heading);
  font-weight: var(--fw-emphasis);
  color: var(--color-text);
  margin-top: var(--spacing-md);
  margin-bottom: var(--spacing-xs);
}
/* ===== V2.0 追加：行内代码 ===== */
.report-body code {
  font-family: var(--ff-mono);
  font-size: var(--fs-small);
  background: var(--color-highlight);
  padding: 0 var(--spacing-xs);
  border-radius: 2px;
}
"""

# ---------- 2. Markdown 解析 ----------
md_lines = MD_PATH.read_text(encoding="utf-8").split("\n")

def inline(s: str) -> str:
    """行内格式：先转义，再应用 **bold** 与 `code`。"""
    s = html_mod.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    return s

def parse_table(rows):
    """GFM 表格行列表 → doc-table HTML。首行表头，第二行分隔行跳过。"""
    def split_row(r):
        return [c.strip() for c in r.strip().strip("|").split("|")]
    header = split_row(rows[0])
    body = [split_row(r) for r in rows[2:]]
    h = '  <table class="doc-table">\n    <thead>\n      <tr>'
    h += "".join(f"<th>{inline(c)}</th>" for c in header)
    h += "</tr>\n    </thead>\n    <tbody>\n"
    for r in body:
        h += "      <tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>\n"
    h += "    </tbody>\n  </table>\n"
    return h

# 分块
blocks = []  # (kind, payload)
i = 0
n = len(md_lines)
while i < n:
    ln = md_lines[i]
    if not ln.strip():
        i += 1
        continue
    if ln.startswith("# ") and not ln.startswith("## "):
        blocks.append(("h1", ln[2:].strip()))
        i += 1
    elif ln.startswith("## "):
        blocks.append(("h2", ln[3:].strip()))
        i += 1
    elif ln.startswith("### "):
        blocks.append(("h3", ln[4:].strip()))
        i += 1
    elif ln.startswith("#### "):
        blocks.append(("h4", ln[5:].strip()))
        i += 1
    elif ln.lstrip().startswith("|"):
        rows = []
        while i < n and md_lines[i].lstrip().startswith("|"):
            rows.append(md_lines[i])
            i += 1
        blocks.append(("table", rows))
    elif re.match(r"^\d+\. ", ln):
        items = []
        while i < n and re.match(r"^\d+\. ", md_lines[i]):
            items.append(re.sub(r"^\d+\. ", "", md_lines[i]))
            i += 1
        blocks.append(("ol", items))
    elif re.match(r"^- ", ln):
        items = []
        while i < n and re.match(r"^- ", md_lines[i]):
            items.append(re.sub(r"^- ", "", md_lines[i]))
            i += 1
        blocks.append(("ul", items))
    else:
        blocks.append(("p", ln.strip()))
        i += 1

# ---------- 3. 组装 HTML ----------
# 分离：H1 之后的第一个表格 = 文档属性表；其余进正文
doc_attr_table = None
body_blocks = []
seen_h2 = False
for kind, payload in blocks:
    if kind == "h1":
        continue
    if kind == "table" and doc_attr_table is None and not seen_h2:
        doc_attr_table = parse_table(payload)
        continue
    if kind == "h2":
        seen_h2 = True
    body_blocks.append((kind, payload))

# 提取 H2 标题 → TOC
h2_titles = [p for k, p in body_blocks if k == "h2"]
assert len(h2_titles) == 10, f"expected 10 chapters, got {len(h2_titles)}"

# 渲染正文
out = []
first_h2 = True
prev_kind = None
for kind, payload in body_blocks:
    if kind == "h2":
        if not first_h2:
            out.append('  <div data-component="divider" data-style="section-break"></div>\n')
        first_h2 = False
        num = payload.split(".")[0]
        out.append(f'  <h2 id="section-{num}">{inline(payload)}</h2>\n')
    elif kind == "h3":
        out.append(f"  <h3>{inline(payload)}</h3>\n")
    elif kind == "h4":
        out.append(f"  <h4>{inline(payload)}</h4>\n")
    elif kind == "table":
        out.append(parse_table(payload))
    elif kind == "ol":
        out.append("  <ol>\n")
        for it in payload:
            out.append(f"    <li>{inline(it)}</li>\n")
        out.append("  </ol>\n")
    elif kind == "ul":
        out.append("  <ul>\n")
        for it in payload:
            out.append(f"    <li>{inline(it)}</li>\n")
        out.append("  </ul>\n")
    elif kind == "p":
        # H2 之后的首段作为章导语（lead-in）
        cls = ' class="lead-in"' if prev_kind == "h2" else ""
        out.append(f"  <p{cls}>{inline(payload)}</p>\n")
    prev_kind = kind

body_html = "".join(out)

# 封面
cover = f"""<section role="cover" class="report-cover">
  <p class="cover-category" style="text-align: left">技术设计方案</p>
  <h1 class="cover-title" style="text-align: left">定量药理学工作台设计方案</h1>
  <p class="cover-subtitle" style="text-align: left">全部自研技术方案</p>
  <div class="cover-meta">
    <p style="text-align: left">定量药理学工作台项目组&nbsp;&nbsp;|&nbsp;&nbsp;2026 年 10 月&nbsp;&nbsp;|&nbsp;&nbsp;{VERSION}（深化版）</p>
  </div>
</section>"""

# 目录
toc_items = "\n".join(
    f'      <li><a href="#section-{t.split(".")[0]}">{inline(t)}</a></li>' for t in h2_titles
)
toc = f"""  <nav class="doc-toc" aria-label="文档目录">
    <p class="toc-title">目录</p>
    <ol class="toc-list">
{toc_items}
    </ol>
  </nav>"""

# 执行摘要（沿用 V1.0 文案，ICH Q9/Q10 → ICH Q9(R1)/Q10 与深化稿一致）
exec_summary = """  <table class="executive-summary">
    <thead>
      <tr><th class="summary-title">执行摘要</th></tr>
    </thead>
    <tbody>
      <tr>
        <td class="summary-body">
          <p>本方案为定量药理学工作台的全部自研技术设计：以分层微服务五层架构承载"数据接入—标准化—建模—分析—报告—申报"全流程，核心科学计算引擎（NCA、NLME、PBPK/PBBM、贝叶斯、QSP、ODE/DAE 求解、估计与优化）全部自主实现，不采购商业引擎、不依赖外部计算服务，开源组件仅限成熟基础设施。</p>
          <p>平台以"合规内生"为设计主线：RBAC/ABAC 双层权限、四眼原则与电子签名、追加式不可变审计追踪与 QG0–QG7 质量门在设计阶段内建，对齐 21 CFR Part 11、EU GMP Annex 11、ICH Q9(R1)/Q10、GAMP 5 及 NMPA 数据管理要求；数据层内建 CDISC 标准能力（SDTM v2.1、ADaM v2.2、SEND、Define-XML 2.1、XPT v5）支撑中外申报。建设按 P1–P4 四个波次滚动交付，周期 <span class="data-emphasis">24 个月</span>，覆盖功能点说明书 <span class="data-emphasis">95+</span> 项功能点。</p>
        </td>
      </tr>
    </tbody>
  </table>"""

# 数据卡
cards = """  <div class="summary-highlights">
    <div data-component="data-card" data-title="建设周期" data-color="primary">
      <span class="card-value">24</span>
      <span class="card-unit">个月（P1–P4 四波次）</span>
    </div>
    <div data-component="data-card" data-title="功能点覆盖" data-color="primary">
      <span class="card-value">95+</span>
      <span class="card-unit">项（V1.1 功能点说明书）</span>
    </div>
    <div data-component="data-card" data-title="自研计算引擎" data-color="primary">
      <span class="card-value">9</span>
      <span class="card-unit">类（NCA/NLME/PBPK/PBBM/贝叶斯/QSP/求解器/优化）</span>
    </div>
    <div data-component="data-card" data-title="团队规模" data-color="primary">
      <span class="card-value">41</span>
      <span class="card-unit">人（含药学建模专家 6 人）</span>
    </div>
  </div>"""

final = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="docx-page-size" content="A4">
<title>{DOC_TITLE}</title>
<style>
{css}</style>
</head>
<body>

{cover}

<section role="body" class="report-body" data-page-restart="1">

{toc}

{exec_summary}

{cards}

  <main>

{doc_attr_table}
{body_html}  </main>

</section>
</body>
</html>
"""

OUT_PATH.write_text(final, encoding="utf-8")
print(f"written: {OUT_PATH} ({len(final.encode('utf-8'))} bytes)")
print(f"h2={len(h2_titles)} blocks={len(blocks)}")
