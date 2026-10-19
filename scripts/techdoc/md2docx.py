# -*- coding: utf-8 -*-
"""把《定量药理学工作台技术方案》Markdown 转成 Word 交付稿。

只用 python-docx（随工作区依赖提供）。样式口径：
  # → Title；## → Heading 1；### → Heading 2；#### → Heading 3
  正文宋体 / 标题微软雅黑，中文字体走 w:eastAsia，否则中文会退回默认字体
  首部 frontmatter 转成属性小表；标题后插入静态目录（不依赖 Word 更新域）
  页脚「第 X 页 / 共 Y 页」用域代码，打开即显示

用法：python scripts/techdoc/md2docx.py
"""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "notes" / "定量药理学工作台技术方案.md"
OUT = ROOT / "stage3" / "定量药理学工作台技术方案（总体设计·功能级细化）V2.0.docx"

ASCII_BODY = "Times New Roman"
CJK_BODY = "宋体"
ASCII_HEAD = "Microsoft YaHei"
CJK_HEAD = "微软雅黑"
ASCII_MONO = "Consolas"
ACCENT = RGBColor(0x1F, 0x3B, 0x63)
GREY = RGBColor(0x59, 0x59, 0x59)


def set_run_font(run, ascii_font: str, cjk_font: str, size: float | None = None,
                 bold: bool | None = None, color: RGBColor | None = None) -> None:
    run.font.name = ascii_font
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), ascii_font)
    rfonts.set(qn("w:hAnsi"), ascii_font)
    rfonts.set(qn("w:eastAsia"), cjk_font)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color


def style_font(doc, style_name: str, ascii_font: str, cjk_font: str, size: float,
               bold: bool = False, color: RGBColor | None = None) -> None:
    st = doc.styles[style_name]
    st.font.name = ascii_font
    st.font.size = Pt(size)
    st.font.bold = bold
    if color is not None:
        st.font.color.rgb = color
    rpr = st.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), ascii_font)
    rfonts.set(qn("w:hAnsi"), ascii_font)
    rfonts.set(qn("w:eastAsia"), cjk_font)


def add_field(paragraph, instr: str) -> None:
    run = paragraph.add_run()
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), instr)
    paragraph._p.append(fld)
    run._element.append(OxmlElement("w:t"))


INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")


def add_inline(paragraph, text: str, size: float | None = None) -> None:
    """把 **粗体** 与 `代码` 转成 run；其余按正文。"""
    for piece in INLINE.split(text):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**"):
            run = paragraph.add_run(piece[2:-2])
            set_run_font(run, ASCII_BODY, CJK_BODY, size, bold=True)
        elif piece.startswith("`") and piece.endswith("`"):
            run = paragraph.add_run(piece[1:-1])
            set_run_font(run, ASCII_MONO, CJK_BODY, (size or 11) - 0.5)
        else:
            run = paragraph.add_run(piece)
            set_run_font(run, ASCII_BODY, CJK_BODY, size)


def shade(cell, hex_fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def add_table(doc, rows: list[list[str]]) -> None:
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=cols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    for i, row in enumerate(rows):
        cells = table.add_row().cells
        for j in range(cols):
            text = row[j] if j < len(row) else ""
            cell = cells[j]
            para = cell.paragraphs[0]
            para.paragraph_format.space_after = Pt(1)
            para.paragraph_format.line_spacing = 1.0
            add_inline(para, text, size=9.5)
            if i == 0:
                shade(cell, "E8EDF5")
                for run in para.runs:
                    run.font.bold = True
    doc.add_paragraph()


def parse(md: str) -> list[tuple[str, object]]:
    body = re.sub(r"^---\n.*?\n---\n", "", md, count=1, flags=re.S)
    blocks: list[tuple[str, object]] = []
    lines = body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            blocks.append(("table", rows))
            continue
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            blocks.append((f"h{level}", line[level:].strip()))
        elif line.startswith("> "):
            blocks.append(("quote", line[2:].strip()))
        elif re.match(r"^\s*[-*] ", line):
            blocks.append(("bullet", re.sub(r"^\s*[-*] ", "", line).strip()))
        elif line.strip():
            blocks.append(("p", line.strip()))
        i += 1
    return blocks


FM_LABELS = {
    "project": "项目",
    "workspace": "工作目录",
    "doc": "文档",
    "version": "版本",
    "date": "日期",
    "upstream": "上游依据",
    "supersedes": "本版变更",
    "status": "状态",
    "generator": "生成方式",
}


def frontmatter(md: str) -> list[list[str]]:
    m = re.match(r"^---\n(.*?)\n---\n", md, flags=re.S)
    if not m:
        return []
    rows = [["项目信息", "内容"]]
    for line in m.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            rows.append([FM_LABELS.get(key.strip(), key.strip()), value.strip()])
    return rows


def add_footer(section) -> None:
    para = section.footer.paragraphs[0]
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = para.add_run("第 ")
    set_run_font(run, ASCII_BODY, CJK_BODY, 9, color=GREY)
    add_field(para, "PAGE")
    run = para.add_run(" 页 / 共 ")
    set_run_font(run, ASCII_BODY, CJK_BODY, 9, color=GREY)
    add_field(para, "NUMPAGES")
    run = para.add_run(" 页")
    set_run_font(run, ASCII_BODY, CJK_BODY, 9, color=GREY)


def main() -> None:
    md = SRC.read_text(encoding="utf-8")
    blocks = parse(md)

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2.54)
    section.left_margin = section.right_margin = Cm(2.6)
    add_footer(section)

    style_font(doc, "Normal", ASCII_BODY, CJK_BODY, 11)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.35
    doc.styles["Normal"].paragraph_format.space_after = Pt(4)
    style_font(doc, "Title", ASCII_HEAD, CJK_HEAD, 22, bold=True, color=ACCENT)
    for name, size in (("Heading 1", 16), ("Heading 2", 13.5), ("Heading 3", 12)):
        style_font(doc, name, ASCII_HEAD, CJK_HEAD, size, bold=True, color=ACCENT)
        doc.styles[name].paragraph_format.space_before = Pt(12 if name == "Heading 1" else 9)
        doc.styles[name].paragraph_format.space_after = Pt(5)

    title_done = False
    # 目录要两趟：先扫出全部标题，再回到封面后方渲染，否则目录必然是空的
    toc_lines = [(int(k[1:]), str(v)) for k, v in blocks
                 if k in ("h2", "h3") and str(v).strip()]
    for kind, payload in blocks:
        if kind.startswith("h"):
            level = int(kind[1:])
            text = str(payload)
            if level == 1 and not title_done:
                title_done = True
                heading = doc.add_heading(text, level=0)
                heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for run in heading.runs:
                    set_run_font(run, ASCII_HEAD, CJK_HEAD, 22, bold=True, color=ACCENT)
                fm = frontmatter(md)
                if fm:
                    add_table(doc, fm)
                doc.add_paragraph("目录", style="Heading 1")
                for lvl, name in toc_lines:
                    para = doc.add_paragraph()
                    para.paragraph_format.space_after = Pt(0)
                    para.paragraph_format.left_indent = Cm(0.7 * (lvl - 2))
                    run = para.add_run(name)
                    set_run_font(run, ASCII_BODY, CJK_BODY, 10.5, bold=(lvl == 2))
                doc.add_page_break()
                continue
            doc.add_heading(text, level=min(level - 1, 3))
        elif kind == "table":
            add_table(doc, payload)  # type: ignore[arg-type]
        elif kind == "quote":
            para = doc.add_paragraph()
            para.paragraph_format.left_indent = Cm(0.6)
            add_inline(para, str(payload), size=10)
            for run in para.runs:
                run.font.color.rgb = GREY
        elif kind == "bullet":
            para = doc.add_paragraph(style="List Bullet")
            add_inline(para, str(payload))
        else:
            para = doc.add_paragraph()
            add_inline(para, str(payload))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    print(f"写入 {OUT}")


if __name__ == "__main__":
    main()
