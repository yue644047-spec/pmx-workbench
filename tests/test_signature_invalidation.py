# -*- coding: utf-8 -*-
"""电子签名 §11.70 的验收测试：**内容一改，签名即失效**。

这是整套合规机制的关键一环。判据不是"验证接口返回了 false"，
而是：同一份内容验签通过 → 改动内容 → 同一签名验签失败且给出原因。
"""

from __future__ import annotations

import pytest

from pmx.gov.quality import QualityGateService


def test_内容未变时签名有效(session):
    service = QualityGateService(session)
    content = {"values": {"CL": 1.5}, "version": 1}
    signature = service.sign(object_type="report", object_id="rep-test-1",
                             object_version="1", content=content, meaning="批准",
                             signer_id="u-approver", signer_name="批准人")
    valid, reason = service.verify(signature.id, content=content)
    assert valid is True
    assert "有效" in reason          # 有效时也会给一句说明，不是空串


def test_内容改动后签名立即失效(session):
    service = QualityGateService(session)
    content = {"values": {"CL": 1.5}, "version": 1}
    signature = service.sign(object_type="report", object_id="rep-test-2",
                             object_version="1", content=content, meaning="批准",
                             signer_id="u-approver", signer_name="批准人")
    tampered = {"values": {"CL": 1.9}, "version": 1}      # 数字被改
    valid, reason = service.verify(signature.id, content=tampered)
    assert valid is False
    assert reason                                        # 必须给出原因


def test_版本变化也算内容变化(session):
    service = QualityGateService(session)
    content = {"values": {"CL": 1.5}, "version": 1}
    signature = service.sign(object_type="report", object_id="rep-test-3",
                             object_version="1", content=content, meaning="批准",
                             signer_id="u-approver", signer_name="批准人")
    valid, _ = service.verify(signature.id, content={"values": {"CL": 1.5}, "version": 2})
    assert valid is False


def test_签名必须声明意图(session):
    service = QualityGateService(session)
    with pytest.raises(Exception):
        service.sign(object_type="report", object_id="rep-test-4", object_version="1",
                     content={"a": 1}, meaning="", signer_id="u", signer_name="u")


def test_内容哈希传入不一致时拒绝签名(session):
    service = QualityGateService(session)
    with pytest.raises(Exception):
        service.sign(object_type="report", object_id="rep-test-5", object_version="1",
                     content={"a": 1}, meaning="批准", signer_id="u", signer_name="u",
                     expected_hash="0" * 64)
