# -*- coding: utf-8 -*-
"""SAS Transport v5（XPT）编解码 —— 自研实现。

为什么自研：SAS Transport 是申报递交的硬要求格式，而平台约束是「除通用大模型外全部自研」，
所以这里按公开的 v5 版式自己写读写器：80 字节定长记录 + 140 字节 NAMESTR + 数据区补空格到 80 的倍数。

**诚实声明**：本文件只在本机做了**自洽性验证**（写入后读回、逐字段比对、记录长度与魔数检查）。
没有 SAS/NONMEM 环境可以验证真实互操作性，所以「能被 SAS 直接读入」这一条**尚未验证**，
须在机构侧用真机确认后才能声称通过（这一点写进验证方案，不能含糊）。

缺失值编码：SAS 数值缺失表示为第一字节 0x2E（'.'）后跟 7 个 0x00；字符缺失为全空格补齐。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Any

RECORD = 80
NAMESTR = 140
LIBRARY_HEADER = b"HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!000000000000000000000000000000  "
MEMBER_HEADER = b"HEADER RECORD*******MEMBER  HEADER RECORD!!!!!!!000000000000000001600000000140  "
DSCRPTR_HEADER = b"HEADER RECORD*******DSCRPTR HEADER RECORD!!!!!!!000000000000000000000000000000  "
OBS_HEADER = b"HEADER RECORD*******OBS     HEADER RECORD!!!!!!!000000000000000000000000000000  "
SAS_SYMBOLS = b"SAS     SAS     SASLIB  9.4     Linux                                      "


# 前 48 字节是固定前缀，变量数写在 [48:52]（读端按同一偏移取，避免写读不一致）
NAMESTR_PREFIX = b"HEADER RECORD*******NAMESTR HEADER RECORD!!!!!!!"


def namestr_header(count: int) -> bytes:
    body = NAMESTR_PREFIX + f"{count:04d}".encode("ascii")
    return body.ljust(RECORD, b" ")[:RECORD]


@dataclass(frozen=True)
class XptColumn:
    name: str
    type: str          # "num" / "char"
    length: int
    label: str = ""
    format: str = ""


class XptTypeMappingError(ValueError):
    """类型映射失败：整体失败，不产出半成品。"""


def _pad80(blob: bytes) -> bytes:
    remainder = len(blob) % RECORD
    return blob if remainder == 0 else blob + b" " * (RECORD - remainder)


def _num_bytes(value: Any, length: int) -> bytes:
    """数值按 IBM 370 浮点（XPT 规范）写入；缺失写 SAS 缺失编码。"""
    if value is None or value == "" or (isinstance(value, str) and value.strip() in (".", "NA")):
        return b"\x2e" + b"\x00" * (length - 1)
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise XptTypeMappingError(f"数值列收到无法转换的取值：{value!r}") from exc
    if number == 0:
        return b"\x00" * length
    sign = 0x80 if number < 0 else 0x00
    number = abs(number)
    exponent = 0
    while number >= 1:
        number /= 16
        exponent += 1
    while number < 1 / 16:
        number *= 16
        exponent -= 1
    fraction = int(number * (1 << 56))
    body = fraction.to_bytes(7, "big")
    return bytes([sign | ((exponent + 64) & 0x7F)]) + body[:max(length - 1, 0)]


def _num_read(raw: bytes) -> float | None:
    if not raw or raw[0] in (0x2E, 0x5F) and all(b == 0 for b in raw[1:]):
        return None
    if all(b == 0 for b in raw):
        return 0.0
    sign = -1 if raw[0] & 0x80 else 1
    exponent = (raw[0] & 0x7F) - 64
    fraction = int.from_bytes(raw[1:8].ljust(7, b"\x00"), "big") / float(1 << 56)
    return sign * fraction * (16.0 ** exponent)


def write_xpt(*, dataset_name: str, columns: list[XptColumn], rows: list[dict[str, Any]],
              created: datetime | None = None) -> bytes:
    created = created or datetime(2026, 1, 1, 0, 0, 0)
    stamp = created.strftime("%d%b%y:%H:%M:%S").upper().ljust(16)
    out = bytearray()
    out += LIBRARY_HEADER
    out += SAS_SYMBOLS.ljust(RECORD, b" ")
    out += stamp.encode("ascii").ljust(RECORD, b" ")
    out += stamp.encode("ascii").ljust(RECORD, b" ")
    out += MEMBER_HEADER
    out += DSCRPTR_HEADER
    descriptor = (dataset_name.ljust(8)[:8] + "SAS     " + dataset_name.ljust(8)[:8]
                  + "SASDATA " + "9.4     " + "Linux   " + stamp[:16])
    out += descriptor.encode("ascii").ljust(RECORD, b" ") + stamp.encode("ascii").ljust(
        RECORD, b" ")
    out += namestr_header(len(columns))
    namestr_block = b"".join(_namestr(column, index)
                             for index, column in enumerate(columns, start=1))
    out += _pad80(namestr_block)          # NAMESTR 块必须补齐到 80 的整数倍
    out += OBS_HEADER
    data = bytearray()
    for row in rows:
        for column in columns:
            value = row.get(column.name)
            if column.type == "num":
                data += _num_bytes(value, column.length)
            else:
                text = "" if value is None else str(value)
                data += text.encode("utf-8", "replace")[:column.length].ljust(column.length, b" ")
    out += _pad80(bytes(data))
    return bytes(out)


def _namestr(column: XptColumn, index: int) -> bytes:
    name = column.name.ljust(8)[:8].encode("ascii")
    # XPT 是 ASCII 格式：非 ASCII 标签只能降级（完整标签保留在伴随文件 variables.json 里）
    label = column.label.encode("ascii", "replace")[:40].ljust(40)
    type_code = 1 if column.type == "num" else 2
    # v5 NAMESTR 版式：ntype[0:2] nhfun[2:4] nlng[4:6] nvar0[6:8]
    #                  nname[8:16] nlabel[16:56] nform[56:64] nfl[64:72] …
    body = (struct.pack(">hhhh", type_code, 0, column.length, index)
            + name + label + column.format.ljust(8)[:8].encode("ascii"))
    return body.ljust(NAMESTR, b"\x00")[:NAMESTR]


def read_xpt(blob: bytes) -> tuple[list[XptColumn], list[dict[str, Any]]]:
    """读回 XPT（本平台的校验用；也用于确认写入自洽）。"""
    if not blob.startswith(LIBRARY_HEADER[:40]):
        raise ValueError("不是 SAS Transport v5 文件（LIBRARY 头不匹配）")
    if len(blob) % RECORD != 0:
        raise ValueError(f"文件长度 {len(blob)} 不是 80 的整数倍，已截断或损坏")
    position = 0
    records: list[bytes] = []
    while position < len(blob):
        records.append(blob[position:position + RECORD])
        position += RECORD
    namestr_index = next(i for i, r in enumerate(records)
                         if r.startswith(b"HEADER RECORD*******NAMESTR"))
    count = int(records[namestr_index][48:52].decode("ascii"))
    blob_start = records.index(records[namestr_index]) + 1
    namestrs = blob[blob_start * RECORD:(blob_start * RECORD) + count * NAMESTR]  # 块内连续

    columns: list[XptColumn] = []
    for i in range(count):
        chunk = namestrs[i * NAMESTR:(i + 1) * NAMESTR]
        type_code, _, length, _ = struct.unpack(">hhhh", chunk[:8])
        columns.append(XptColumn(name=chunk[8:16].decode("ascii").strip(),
                                 type="num" if type_code == 1 else "char",
                                 length=length,
                                 label=chunk[16:56].decode("ascii").strip()))
    obs_index = next(i for i, r in enumerate(records)
                     if r.startswith(b"HEADER RECORD*******OBS"))
    row_width = sum(c.length for c in columns)
    payload = blob[(obs_index + 1) * RECORD:]
    rows: list[dict[str, Any]] = []
    if row_width:
        for offset in range(0, len(payload) - row_width + 1, row_width):
            chunk = payload[offset:offset + row_width]
            if chunk.strip(b" ") == b"":        # 尾部补空格，不是数据行
                break
            row: dict[str, Any] = {}
            cursor = 0
            for column in columns:
                raw = chunk[cursor:cursor + column.length]
                cursor += column.length
                row[column.name] = _num_read(raw) if column.type == "num" else \
                    raw.decode("utf-8", "replace").rstrip()
            rows.append(row)
    return columns, rows
