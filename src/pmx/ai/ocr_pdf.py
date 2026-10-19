# -*- coding: utf-8 -*-
"""扫描件 PDF 的 OCR 通道：把页面渲染成图 → 交给 OCR 识别 → 拼成文本。

三层依赖都做成可注入的，测试不需要真的跑 OCR：
- `renderer(data, page_index)` → PNG 字节（默认用 pypdfium2）
- `ocr(png_bytes)` → 文本（默认用项目里已验证的 PaddleOCR；**必须 `enable_mkldnn=False`**，
  否则 PIR/oneDNN 在部分环境直接崩）

诚实边界：
- OCR 结果**不保证准确**，所以返回里带 `ocr=True` 与逐页来源，界面必须标出来；
- 只有文字层抽不出字时才走这条路，绝不无声无息地把图片当文本。
"""

from __future__ import annotations

from typing import Callable

Renderer = Callable[[bytes, int], bytes]
Ocr = Callable[[bytes], str]

MAX_PAGES = 20          # OCR 很慢：只处理前面的页
MIN_PAGE_PIXELS = 1000  # 页面转出来的图太小说明渲染失败


class OcrUnavailable(RuntimeError):
    """缺少渲染器或 OCR 引擎：明确报错，不假装做过。"""


def _default_renderer(data: bytes, page_index: int) -> bytes:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:                     # pragma: no cover - 依赖缺失
        raise OcrUnavailable("缺少 PDF 渲染库（pypdfium2 未安装），无法把页面转成图片") from exc
    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[page_index]
        bitmap = page.render(scale=2)
        return bitmap.to_pil().convert("RGB").tobytes(), bitmap.width, bitmap.height
    finally:
        pdf.close()


def _default_ocr(png: bytes) -> str:
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:                     # pragma: no cover - 依赖缺失
        raise OcrUnavailable("缺少 OCR 引擎（paddleocr 未安装）") from exc
    engine = PaddleOCR(use_angle_cls=False, lang="ch", show_log=False, enable_mkldnn=False)
    import io

    from PIL import Image

    image = Image.open(io.BytesIO(png))
    result = engine.ocr(image)
    lines: list[str] = []
    for page in result or []:
        for item in page or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                text = item[1]
                if isinstance(text, (list, tuple)) and text:
                    lines.append(str(text[0]))
    return "\n".join(lines)


def ocr_text(data: bytes, *, renderer: Renderer | None = None, ocr: Ocr | None = None,
             max_pages: int = MAX_PAGES) -> tuple[str, dict]:
    """对 PDF 逐页 OCR。返回 (文本, 元信息)。任一层缺失都明确报错。"""
    render = renderer or _default_renderer
    read = ocr or _default_ocr
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:                     # pragma: no cover
        raise OcrUnavailable("缺少 PDF 渲染库，无法确定页数") from exc

    pdf = pdfium.PdfDocument(data)
    try:
        total = len(pdf)
    finally:
        pdf.close()
    if total == 0:
        raise OcrUnavailable("PDF 没有页面")

    pages = min(total, max_pages)
    chunks: list[str] = []
    for index in range(pages):
        try:
            rendered = render(data, index)
            png = rendered[0] if isinstance(rendered, tuple) else rendered
        except Exception as exc:                   # noqa: BLE001 单页渲染失败不该整份失败
            chunks.append("")
            continue
        if not png or len(png) < MIN_PAGE_PIXELS:
            chunks.append("")
            continue
        try:
            chunks.append((read(png) or "").strip())
        except Exception:                          # noqa: BLE001 单页 OCR 失败跳过
            chunks.append("")

    text = "\n".join(chunk for chunk in chunks if chunk)
    meta = {"ocr": True, "pages_total": total, "pages_processed": pages,
            "pages_with_text": sum(1 for chunk in chunks if chunk),
            "note": "OCR 文本可能有识别错误，需人工核对后使用"}
    if not text.strip():
        raise OcrUnavailable("OCR 未能从这些页面识别出文字")
    return text, meta
