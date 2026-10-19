# -*- coding: utf-8 -*-
"""PDF 文字层抽取：把用户随手丢进来的论文/方案变成可以抽取的文本。

边界（写在代码里，避免被当成万能解析器）：
- **只读文字层**：扫描件（图片型 PDF）抽不出字，必须走 OCR（本项目 OCR 已接 PaddleOCR，
  但那是另一条链路，这里不偷偷调用）。
- 加密 PDF、非 PDF、超大文件一律**明确拒绝**并说清原因，不返回空字符串糊弄调用方。
- 页数上限可配：抽取是给模型/规则看的，不是全文归档。
"""

from __future__ import annotations

from io import BytesIO

MAX_BYTES = 40 * 1024 * 1024      # 单份上限
MAX_PAGES = 80                    # 只读前若干页：论文正文以外的附录通常不需要


class PdfExtractionError(RuntimeError):
    """PDF 抽取失败：原因要能直接展示给用户。"""


def extract_text(data: bytes, *, max_bytes: int = MAX_BYTES,
                 max_pages: int = MAX_PAGES) -> str:
    if not data:
        raise PdfExtractionError("文件是空的")
    if len(data) > max_bytes:
        raise PdfExtractionError(f"文件太大（{len(data) // 1024 // 1024}MB），上限 "
                                 f"{max_bytes // 1024 // 1024}MB")
    if b"%PDF" not in data[:1024]:
        raise PdfExtractionError("这不是 PDF 文件（缺少 PDF 标识）")

    try:
        from pypdf import PdfReader
    except ImportError as exc:                     # pragma: no cover - 依赖缺失时
        raise PdfExtractionError("缺少 PDF 解析库（pypdf 未安装）") from exc

    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise PdfExtractionError("PDF 已加密，无法读取文字；请提供未加密版本")
        pages = min(len(reader.pages), max_pages)
        chunks: list[str] = []
        for index in range(pages):
            try:
                chunks.append(reader.pages[index].extract_text() or "")
            except Exception:                       # noqa: BLE001 单页坏了不该整份失败
                chunks.append("")
    except PdfExtractionError:
        raise
    except Exception as exc:                       # noqa: BLE001
        raise PdfExtractionError(f"PDF 读取失败：{type(exc).__name__}: {exc}") from exc

    text = "\n".join(chunk.strip() for chunk in chunks if chunk.strip())
    if not text.strip():
        raise PdfExtractionError(
            "这份 PDF 没有可提取的文字层（多半是扫描件）。需要走 OCR 识别成文字后再提交。")
    return text
