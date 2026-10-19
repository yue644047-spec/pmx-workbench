# -*- coding: utf-8 -*-
"""扫描件 OCR 通道的验收测试（全部用假渲染器与假 OCR，不跑真模型）。

判据：
  ① 逐页识别并拼接，元信息标明这是 OCR 结果、且提示需人工核对；
  ② 单页失败/空图只跳过该页，不影响其他页；
  ③ 一页都没识别出文字 → 明确报错；
  ④ 缺少依赖时给可读原因，不静默返回空。
"""

from __future__ import annotations

import io

import pytest

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4

from pmx.ai.ocr_pdf import OcrUnavailable, ocr_text


def make_blank_pdf(pages: int = 2) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for _ in range(pages):
        pdf.rect(100, 100, 200, 200, fill=1)     # 只有图形，没有文字层
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def fake_renderer(data: bytes, index: int) -> bytes:
    return b"PNG" + b"x" * 4000


def test_逐页识别并标注来源():
    texts = {0: "第一页文字", 1: "第二页文字"}
    text, meta = ocr_text(make_blank_pdf(2), renderer=fake_renderer,
                          ocr=lambda png: texts.pop(min(texts), ""))
    assert "第一页文字" in text
    assert meta["ocr"] is True
    assert meta["pages_total"] == 2
    assert "人工核对" in meta["note"]


def test_单页失败只跳过该页():
    def flaky(png: bytes) -> str:
        if flaky.calls == 0:
            flaky.calls += 1
            raise RuntimeError("这一页坏了")
        flaky.calls += 1
        return "第二页文字"

    flaky.calls = 0
    text, meta = ocr_text(make_blank_pdf(2), renderer=fake_renderer, ocr=flaky)
    assert "第二页文字" in text
    assert meta["pages_with_text"] == 1


def test_空图被跳过且不算识别成功():
    """渲染出空图时应跳过该页；一页都没识别出文字就必须报错（不能返回空文本）。"""
    with pytest.raises(OcrUnavailable):
        ocr_text(make_blank_pdf(1), renderer=lambda data, i: b"",
                 ocr=lambda png: "不该被调用")


def test_一页都没识别出文字时报错():
    with pytest.raises(OcrUnavailable):
        ocr_text(make_blank_pdf(1), renderer=fake_renderer, ocr=lambda png: "")


def test_页数上限生效():
    _, meta = ocr_text(make_blank_pdf(3), renderer=fake_renderer,
                       ocr=lambda png: "字", max_pages=2)
    assert meta["pages_processed"] == 2
    assert meta["pages_total"] == 3
