# -*- coding: utf-8 -*-
"""数据抽取域服务：EXT-01 XPT 导入、EXT-02 CSV/Excel 导入、EXT-03 分片上传、EXT-05 质量校验。

按 V2.1 各卡的验收标准实现，关键几条写在方法注释里：
  * 导入前后两次算校验和，且**不修改源文件一个字节**（EXT-01 验收①）；
  * 校验和不符 / 截断 / 格式不符 → 判失败并保留现场（验收②）；
  * 同一校验和重复导入 → 提示已存在，不产生重复对象（验收③）；
  * 多工作表须显式指定、合并单元格/多行表头须人工确认（EXT-02 验收①②）；
  * 分片合并校验和不符则整包失败，不产生部分入库（EXT-03 验收②）；
  * 校验发现项不允许手工忽略，只能改规则（EXT-05 验收④）。

XPT：v5 的格式识别与 80 字节记录头解析在本轮落地到「格式校验 + 头部元数据」；
变量级完整解析（NAMESTR 记录逐变量字段）列为后续项，见方法注释。
"""

from __future__ import annotations

import csv
import io
import os
import stat
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select

from ..audit import AuditTrail
from ..errors import BusinessRule, PlatformError
from ..storage import FileSystemObjectStore, ObjectStore, sha256_file
from .models import (IMPORT_KINDS, SESSION_EXPIRED, SESSION_MERGED, SESSION_OPEN, SEVERITY_ERROR,
                     SEVERITY_WARNING, STATUS_DUPLICATE, STATUS_FAILED, STATUS_IMPORTED,
                     ImportRecord, QcReport, UploadSession, new_id)

XPT_HEADER_MAGIC = b"HEADER RECORD*******LIBRARY HEADER RECORD"
XPT_RECORD_LEN = 80
SESSION_TTL = timedelta(hours=24)
MISSING_RATE_THRESHOLD = 0.2
BLQ_RATIO_THRESHOLD = 0.3


class UnsupportedFormat(PlatformError):
    code = "EXT.FORMAT_UNSUPPORTED"


class ChecksumMismatch(PlatformError):
    code = "EXT.CHECKSUM_MISMATCH"


class SheetRequired(PlatformError):
    code = "EXT.SHEET_REQUIRED"


class HeaderConfirmRequired(PlatformError):
    code = "EXT.HEADER_CONFIRM_REQUIRED"


class IgnoreNotAllowed(PlatformError):
    code = "EXT.IGNORE_NOT_ALLOWED"


class SessionExpired(PlatformError):
    code = "EXT.SESSION_EXPIRED"


@dataclass
class QcSpec:
    """校验规格：内建 CDISC 规则 + 项目自定义规则都表达成这个结构。"""

    required: tuple[str, ...] = ()
    numeric: tuple[str, ...] = ()
    domains: dict[str, set[str]] = field(default_factory=dict)
    time_pairs: tuple[tuple[str, str], ...] = ()
    subject_col: str = "USUBJID"
    time_col: str = "TIME"
    blq_flag: str = "BLQ"


def detect_kind(path: str | Path, declared: str | None = None) -> str:
    """格式识别：先看声明，再看扩展名与魔数。"""
    p = Path(path)
    suffix = p.suffix.lower().lstrip(".")
    kind = declared or {"xpt": "xpt", "csv": "csv", "xlsx": "xlsx", "xls": "xlsx"}.get(suffix, "")
    if kind not in IMPORT_KINDS:
        raise UnsupportedFormat(f"不支持的导入格式：{suffix or '未知'}（限 {', '.join(IMPORT_KINDS)}）")
    if kind == "xpt":
        head = p.open("rb").read(len(XPT_HEADER_MAGIC))
        if not head.startswith(XPT_HEADER_MAGIC[:len(head)]) or len(p.read_bytes()) < XPT_RECORD_LEN:
            raise UnsupportedFormat("文件不是 SAS Transport v5（XPT）格式或已截断")
    return kind


def read_table(path: str | Path, kind: str, *, sheet: str | None = None,
               confirm_headers: bool = False) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """读成 rows（list[dict]）+ 列名 + 元信息。返回前已完成「须人工确认」类校验。"""
    if kind == "csv":
        raw = Path(path).read_bytes()
        text = None
        for encoding in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise UnsupportedFormat("CSV 编码无法识别，请人工指定编码后重试")
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = list(csv.reader(io.StringIO(text), dialect))
        if not reader:
            raise UnsupportedFormat("CSV 无内容")
        header = [c.strip() for c in reader[0]]
        _assert_header_usable(header, confirm_headers)
        rows = [dict(zip(header, r)) for r in reader[1:] if any(c.strip() for c in r)]
        return rows, header, {"encoding": "auto", "delimiter": dialect.delimiter, "sheets": []}

    if kind == "xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(filename=str(path), read_only=False, data_only=True)
        if len(wb.sheetnames) > 1 and not sheet:
            raise SheetRequired(f"文件含 {len(wb.sheetnames)} 个工作表，须显式指定：{wb.sheetnames}")
        ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
        merged = [str(rng) for rng in ws.merged_cells.ranges]
        if merged and not confirm_headers:
            raise HeaderConfirmRequired(f"含合并单元格 {merged[:3]}，须人工确认后方可导入")
        values = [[c for c in row] for row in ws.iter_rows(values_only=True)]
        if not values:
            raise UnsupportedFormat("工作表无内容")
        header = [str(c).strip() if c is not None else "" for c in values[0]]
        _assert_header_usable(header, confirm_headers)
        rows = [dict(zip(header, r)) for r in values[1:] if any(c is not None for c in r)]
        return rows, header, {"sheets": wb.sheetnames, "merged": merged}

    # XPT：本轮只做格式校验与头部元数据（变量级解析见文档 §4.11 缺口说明）
    data = Path(path).read_bytes()
    headers = [data[i:i + XPT_RECORD_LEN].decode("latin-1").strip()
               for i in range(0, min(len(data), XPT_RECORD_LEN * 3), XPT_RECORD_LEN)]
    return [], [], {"xpt_headers": headers, "note": "变量级解析待补（EXT-01 后续项）"}


def _assert_header_usable(header: list[str], confirm: bool) -> None:
    blank = [i for i, c in enumerate(header) if not c]
    dup = {c for c in header if header.count(c) > 1 and c}
    if (blank or dup) and not confirm:
        raise HeaderConfirmRequired(
            f"表头存在空列 {blank} 或重复列名 {sorted(dup)}，疑为多行表头，须人工确认")


class ImportService:
    def __init__(self, session, store: ObjectStore | None = None) -> None:
        self.session = session
        self.store = store or FileSystemObjectStore(
            Path(os.getenv("PMX_OBJECT_ROOT", ".data/objects")))
        self.audit = AuditTrail(session)

    # ---------------- EXT-01 / EXT-02 ----------------

    def import_file(self, *, project_id: str, path: str | Path, actor: str, kind: str | None = None,
                    sheet: str | None = None, confirm_headers: bool = False,
                    expected_sha256: str | None = None, trace_id: str = "") -> ImportRecord:
        src = Path(path)
        before = sha256_file(src)

        if expected_sha256 and expected_sha256 != before:
            return self._record_failure(
                project_id, src, before, kind or "unknown", actor, trace_id,
                "校验和与登记值不一致", expected_sha256)

        try:
            resolved = detect_kind(src, kind)
        except PlatformError as exc:
            self._record_failure(project_id, src, before, kind or "unknown", actor, trace_id,
                                 str(exc), error=exc)

        existing = self.store.find_by_sha256(before)
        if existing is not None:
            record = ImportRecord(project_id=project_id, kind=resolved, filename=src.name,
                                  sha256=before, size=src.stat().st_size,
                                  object_key=existing.key, object_version=existing.version,
                                  status=STATUS_DUPLICATE, actor=actor, trace_id=trace_id,
                                  failure_reason="同一校验和已存在，未产生重复对象")
            self.session.add(record)
            self.audit.record(actor_id=actor, action="create", object_type="l0_object",
                              object_id=existing.key, trace_id=trace_id,
                              reason="重复导入，命中既有对象",
                              after={"sha256": before, "filename": src.name, "duplicate": True})
            self.session.flush()
            return record

        try:
            rows, columns, meta = read_table(src, resolved, sheet=sheet,
                                             confirm_headers=confirm_headers)
        except PlatformError as exc:
            self._record_failure(project_id, src, before, resolved, actor, trace_id, str(exc),
                                 error=exc)

        key = f"l0/{project_id}/{resolved}/{src.name}"
        ref = self.store.put(key, src.read_bytes(), content_type=resolved, lock=True)

        after = sha256_file(src)
        if after != before or ref.sha256 != before:
            # 导入过程改动过源文件，或落库内容与源不一致：判失败并保留现场
            return self._record_failure(
                project_id, src, after, resolved, actor, trace_id,
                "导入前后校验和不一致（源文件被修改或落库内容不符）",
                evidence=f"{ref.key}@v{ref.version}")

        record = ImportRecord(project_id=project_id, kind=resolved, filename=src.name,
                              sha256=before, size=ref.size, object_key=ref.key,
                              object_version=ref.version, status=STATUS_IMPORTED,
                              actor=actor, trace_id=trace_id)
        self.session.add(record)
        self.audit.record(actor_id=actor, action="create", object_type="l0_object",
                          object_id=ref.key, trace_id=trace_id,
                          after={"filename": src.name, "sha256": before, "size": ref.size,
                                 "version": ref.version, "locked": ref.locked,
                                 "columns": columns, **meta})
        self.session.flush()
        return record

    def _record_failure(self, project_id: str, src: Path, sha: str, kind: str, actor: str,
                        trace_id: str, reason: str, evidence: str = "",
                        error: PlatformError | None = None) -> ImportRecord:
        """失败也要留痕（EXT-01 验收②）。判定规则：
        数据/环境问题（校验和不符、中途被改）→ 记失败记录并返回；
        调用方参数问题（格式不支持、工作表未指定、表头待确认）→ 记失败记录后抛错，便于客户端纠正。
        """
        record = ImportRecord(project_id=project_id, kind=kind, filename=src.name, sha256=sha,
                              size=src.stat().st_size if src.exists() else 0,
                              status=STATUS_FAILED, failure_reason=reason,
                              evidence_path=evidence or f"source:{src}", actor=actor,
                              trace_id=trace_id)
        self.session.add(record)
        self.audit.record_standalone(actor_id=actor, action="deny", object_type="import",
                                     object_id=src.name, outcome="deny", reason=reason,
                                     trace_id=trace_id,
                                     after={"sha256": sha, "kind": kind, "evidence": evidence})
        self.session.flush()
        if error is not None:
            raise error
        return record

    # ---------------- EXT-03 分片上传 ----------------

    def open_session(self, *, project_id: str, filename: str, total_parts: int, actor: str,
                     expected_sha256: str = "", kind: str = "") -> UploadSession:
        session_row = UploadSession(project_id=project_id, filename=filename, kind=kind,
                                    total_parts=total_parts, received=[],
                                    expected_sha256=expected_sha256, actor=actor)
        self.session.add(session_row)
        self.audit.record(actor_id=actor, action="create", object_type="upload_session",
                          object_id=session_row.id, after={"filename": filename,
                                                          "total_parts": total_parts})
        self.session.flush()
        return session_row

    def put_part(self, *, session_id: str, part_no: int, data: bytes) -> UploadSession:
        row = self._session_row(session_id)
        if part_no not in row.received:
            row.received = sorted([*row.received, part_no])
            self.store.put(f"tmp/{session_id}/part-{part_no:05d}", data, lock=False)
        row.updated_at = datetime.now(timezone.utc)
        self.session.flush()
        return row

    def complete_session(self, *, session_id: str, actor: str, trace_id: str = "") -> dict:
        row = self._session_row(session_id)
        missing = [n for n in range(1, row.total_parts + 1) if n not in row.received]
        if missing:
            raise BusinessRule(f"分片未齐，缺：{missing}")
        blob = b"".join(self.store.get(f"tmp/{session_id}/part-{n:05d}")
                        for n in range(1, row.total_parts + 1))
        digest = __import__("hashlib").sha256(blob).hexdigest()
        if row.expected_sha256 and digest != row.expected_sha256:
            row.status = SESSION_EXPIRED
            self.session.flush()
            self.audit.record_standalone(actor_id=actor, action="deny", object_type="upload_session",
                                         object_id=session_id, outcome="deny",
                                         reason="合并校验和不符，整包判失败",
                                         trace_id=trace_id)
            raise ChecksumMismatch("合并后校验和不符，整包判失败（不产生部分入库）")
        ref = self.store.put(f"l0/{row.project_id}/{row.kind or 'csv'}/{row.filename}", blob,
                            content_type=row.kind, lock=True)
        row.status = SESSION_MERGED
        self.session.flush()
        self.audit.record(actor_id=actor, action="create", object_type="l0_object",
                          object_id=ref.key, trace_id=trace_id,
                          reason="分片合并入库",
                          after={"session": session_id, "sha256": ref.sha256,
                                 "size": ref.size, "version": ref.version})
        self.session.flush()
        return ref.as_dict()

    def expire_sessions(self, *, actor: str = "system") -> list[str]:
        """会话超时：状态置过期并清理暂存分片（EXT-03 验收③）。"""
        now = datetime.now(timezone.utc)
        expired = []
        for row in self.session.execute(select(UploadSession).where(
                UploadSession.status == SESSION_OPEN)).scalars():
            stamp = row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(
                tzinfo=timezone.utc)
            if now - stamp > SESSION_TTL:
                row.status = SESSION_EXPIRED
                tmp = self.store.root / "tmp" / row.id
                if tmp.exists():
                    # 对象存储的 key 目录下是 v<N> 文件，分片本身是目录，必须整棵树删
                    _rmtree_with_retry(tmp)
                expired.append(row.id)
        self.session.flush()
        return expired

    def _session_row(self, session_id: str) -> UploadSession:
        row = self.session.get(UploadSession, session_id)
        if row is None:
            raise BusinessRule(f"上传会话不存在：{session_id}")
        if row.status == SESSION_EXPIRED:
            raise SessionExpired("上传会话已过期，暂存分片不可复用")
        return row

    # ---------------- EXT-05 质量校验 ----------------

    def run_qc(self, *, project_id: str, dataset_code: str, rows: Iterable[dict[str, Any]],
               actor: str, spec: QcSpec | None = None, ruleset_version: str = "builtin-1",
               source_sha256: str = "") -> QcReport:
        spec = spec or QcSpec()
        rows = list(rows)
        findings = self._apply_rules(rows, spec)
        report = QcReport(project_id=project_id, dataset_code=dataset_code,
                          ruleset_version=ruleset_version,
                          passed=not any(f["severity"] == SEVERITY_ERROR for f in findings),
                          findings=findings, source_sha256=source_sha256, actor=actor)
        self.session.add(report)
        self.session.flush()
        return report

    def latest_report(self, dataset_code: str) -> QcReport | None:
        """规则集升级后重跑，结论以最后一次为准（EXT-05 验收③）。"""
        return self.session.execute(
            select(QcReport).where(QcReport.dataset_code == dataset_code)
            .order_by(QcReport.created_at.desc(), QcReport.id.desc()).limit(1)
        ).scalar_one_or_none()

    def request_ignore(self, *, report_id: str, rule: str, actor: str) -> None:
        """手工忽略请求一律拒绝：误报只能通过规则修订消除（EXT-05 验收④）。"""
        self.audit.record_standalone(actor_id=actor, action="deny", object_type="qc_report",
                                     object_id=report_id, outcome="deny",
                                     reason=f"请求手工忽略规则 {rule}：不允许，须走规则修订")
        raise IgnoreNotAllowed("校验发现项不允许手工忽略，请修订规则后重跑")

    @staticmethod
    def _apply_rules(rows: list[dict[str, Any]], spec: QcSpec) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        columns = set(rows[0].keys()) if rows else set()

        missing = [c for c in spec.required if c not in columns]
        if missing:
            findings.append({"rule": "R01", "severity": SEVERITY_ERROR, "column": "",
                             "message": f"缺少必填列：{missing}"})

        for col in spec.numeric:
            if col not in columns:
                continue
            bad = [i + 2 for i, r in enumerate(rows) if r.get(col) not in (None, "")
                   and not _is_number(r.get(col))]
            if bad:
                findings.append({"rule": "R02", "severity": SEVERITY_ERROR, "column": col,
                                 "message": f"{len(bad)} 行取值非数值", "rows": bad[:20]})

        for col, allowed in spec.domains.items():
            if col not in columns:
                continue
            bad = [i + 2 for i, r in enumerate(rows)
                   if r.get(col) not in (None, "") and str(r.get(col)) not in allowed]
            if bad:
                findings.append({"rule": "R03", "severity": SEVERITY_ERROR, "column": col,
                                 "message": f"{len(bad)} 行取值不在受控术语内", "rows": bad[:20]})

        for start_col, end_col in spec.time_pairs:
            if start_col not in columns or end_col not in columns:
                continue
            bad = [i + 2 for i, r in enumerate(rows)
                   if _is_number(r.get(start_col)) and _is_number(r.get(end_col))
                   and float(r[end_col]) < float(r[start_col])]
            if bad:
                findings.append({"rule": "R04", "severity": SEVERITY_ERROR, "column": end_col,
                                 "message": f"{len(bad)} 行时间逻辑倒挂", "rows": bad[:20]})

        seen: dict[tuple, int] = {}
        dup_rows: list[int] = []
        for i, r in enumerate(rows):
            key = (r.get(spec.subject_col), r.get(spec.time_col))
            if key in seen:
                dup_rows.append(i + 2)
            seen[key] = i
        if dup_rows:
            findings.append({"rule": "R05", "severity": SEVERITY_ERROR,
                             "column": f"{spec.subject_col}/{spec.time_col}",
                             "message": f"{len(dup_rows)} 行同一受试者时点重复",
                             "rows": dup_rows[:20]})

        if rows:
            for col in columns:
                blank = sum(1 for r in rows if r.get(col) in (None, ""))
                if blank / len(rows) > MISSING_RATE_THRESHOLD:
                    findings.append({"rule": "R06", "severity": SEVERITY_WARNING, "column": col,
                                     "message": f"缺失率 {blank / len(rows):.0%} 超阈值"})
            blq = sum(1 for r in rows if str(r.get("FLAG", "")).upper() == spec.blq_flag)
            if blq / len(rows) > BLQ_RATIO_THRESHOLD:
                findings.append({"rule": "R07", "severity": SEVERITY_WARNING, "column": "FLAG",
                                 "message": f"BLQ 比例 {blq / len(rows):.0%} 超阈值，"
                                            "建模假设须说明"})
        return findings


def _rmtree_with_retry(path: Path, attempts: int = 4) -> None:
    """递归删除；Windows 上只读属性与短暂占用会挡住删除，先清属性再退避重试。"""
    import shutil
    import time

    def _clear_readonly(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    for i in range(attempts):
        try:
            shutil.rmtree(path, onerror=_clear_readonly)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


def _is_number(value: Any) -> bool:
    if isinstance(value, (int, float)):
        return True
    try:
        float(str(value))
        return True
    except (TypeError, ValueError):
        return False


def new_session_id() -> str:
    return new_id("up")


def checksum_of_bytes(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def sniff_preview(text: str, limit: int = 5) -> list[str]:
    return text.splitlines()[:limit]


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

