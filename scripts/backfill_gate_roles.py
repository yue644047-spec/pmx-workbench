# -*- coding: utf-8 -*-
"""一次性回填：按已写入的签名补上门记录的 reviewer/approver。"""
import sys
sys.path.insert(0, "src")
from sqlalchemy import select
from pmx.db import get_engine, session_scope
from pmx.gov.quality import GateRecord, Signature

updated = 0
with session_scope(get_engine()) as session:
    for record in session.execute(select(GateRecord)).scalars():
        sigs = list(session.execute(select(Signature).where(
            Signature.object_type == record.object_type,
            Signature.object_id == record.object_id,
            Signature.object_version == record.object_version)).scalars())
        if not sigs:
            continue
        # 签名里的角色名可能带「双签」等后缀，规范化后再匹配
        by_role = {(s.signer_name or "").replace(" 双签", "").strip(): s.signer_id
                   for s in sigs}
        reviewer = by_role.get("数据管理员") or next(
            (sid for role, sid in by_role.items() if "负责人" not in role), "")
        approver = by_role.get("项目负责人", "")
        if (record.reviewer or "") != reviewer or (record.approver or "") != approver:
            record.reviewer = reviewer
            record.approver = approver
            updated += 1
print("回填门记录角色字段:", updated)
