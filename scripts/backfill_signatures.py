# -*- coding: utf-8 -*-
"""一次性回填：把历史门记录里的双签补写进 Signature 表。

背景：release_dual 早期只把签署放进 opinions（JSON），没写 Signature 表，
导致「四眼与签署」屏显示「未签」。修复后新记录会自动写表，历史记录需回填。

幂等：已存在同 (object_type, object_id, signer_id, meaning) 的签名则跳过。
"""
import sys
sys.path.insert(0, "src")
from sqlalchemy import select
from pmx.db import get_engine, session_scope
from pmx.gov.quality import GateRecord, QualityGateService, Signature

created = skipped = 0
with session_scope(get_engine()) as session:
    service = QualityGateService(session)
    for record in session.execute(select(GateRecord)).scalars():
        existing = {(s.signer_id, s.meaning) for s in session.execute(
            select(Signature).where(Signature.object_type == record.object_type,
                                    Signature.object_id == record.object_id,
                                    Signature.object_version == record.object_version)).scalars()}
        for opinion in record.opinions or []:
            actor = opinion.get("actor", "")
            text = opinion.get("text", "")
            if not actor:
                continue
            meaning = f"{text}·{record.gate} 双签放行" if "双签" in text else f"{text}·{record.gate}"
            if any(actor == signer and meaning == m for signer, m in existing):
                skipped += 1
                continue
            service.sign(object_type=record.object_type, object_id=record.object_id,
                         object_version=record.object_version,
                         content={"gate": record.gate, "entity_hash": record.entity_hash,
                                  "evidence": record.evidence},
                         meaning=meaning, signer_id=actor, signer_name=text)
            created += 1
print("回填签名:", created, "跳过:", skipped)
