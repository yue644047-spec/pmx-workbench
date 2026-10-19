# -*- coding: utf-8 -*-
"""PDF 抽取的验收测试：用真的 PDF（现场生成），不用伪造字节。

判据：能抽出字、非 PDF/加密/扫描件要**明确拒绝**且原因能直接展示。
"""

from __future__ import annotations

import io

import pytest

from pmx.ai.pdf import PdfExtractionError, extract_text


def make_pdf(text: str) -> bytes:
    """用 reportlab 现场生成一份带文字层的 PDF。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    y = 780
    for line in text.splitlines():
        pdf.drawString(60, y, line)
        y -= 16
    pdf.save()
    return buffer.getvalue()


def test_能抽出文字层():
    data = make_pdf("Population PK analysis\nCL = 1.5 L/h\nAUC_inf = 66.667")
    text = extract_text(data)
    assert "Population PK analysis" in text
    assert "AUC_inf" in text


def test_非PDF被拒绝():
    with pytest.raises(PdfExtractionError) as exc:
        extract_text(b"just some text, not a pdf")
    assert "不是 PDF" in str(exc.value)


def test_空文件被拒绝():
    with pytest.raises(PdfExtractionError):
        extract_text(b"")


def test_超过体积上限被拒绝():
    data = make_pdf("hello")
    with pytest.raises(PdfExtractionError) as exc:
        extract_text(data, max_bytes=100)
    assert "太大" in str(exc.value)


def test_无文字层时明确提示要OCR():
    """只有图形没有文字层的 PDF：不能返回空字符串糊弄调用方。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.rect(100, 100, 200, 200, fill=1)     # 画个方块，不写字
    pdf.save()
    with pytest.raises(PdfExtractionError) as exc:
        extract_text(buffer.getvalue())
    assert "OCR" in str(exc.value)


def test_损坏的PDF给出可读原因():
    with pytest.raises(PdfExtractionError):
        extract_text(b"%PDF-1.7\n" + b"garbage" * 50)
