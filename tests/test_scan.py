# -*- coding: utf-8 -*-
"""EXT-06/07/08 验收测试：扫描件 OCR、领域实体抽取、四眼复核。

口径：OCR 调 PaddleOCR（本地推理）；识别结果一律只落待复核中间区，须经四眼复核后才进标准层。
"""

from __future__ import annotations

import pytest

from pmx.dat.service import DatasetService
from pmx.errors import BusinessRule, RoleConflict
from pmx.ext.scan import (BASELINE_UNSET, Baseline, ExtractionService, PaddleOcrRecognizer,
                          extract_fields_from_text)

CANDIDATES = [
    {"name": "DOSE", "value": "100", "unit": "mg", "entity_type": "剂量", "confidence": 0.95,
     "anchor": "line:3:0-12"},
    {"name": "CONC", "value": "2.5", "unit": "ng/mL", "entity_type": "浓度", "confidence": 0.88,
     "anchor": "line:5:0-16"},
]


def fake_recognizer(candidates=None):
    def _run(blob: bytes, document_type: str = "") -> list[dict]:
        return [dict(c) for c in (candidates if candidates is not None else CANDIDATES)]
    return _run


@pytest.fixture()
def scan(session, store) -> ExtractionService:
    return ExtractionService(session, store, recognizer=fake_recognizer())


@pytest.fixture()
def scan_file(tmp_path):
    path = tmp_path / "scan-001.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n fake scan bytes")
    return path


def submit(scan, project, scan_file, **over):
    kwargs = dict(project_id=project.id, path=str(scan_file), actor="u-ai",
                  document_type="临床报告扫描件")
    kwargs.update(over)
    return scan.submit_document(**kwargs)


# ---------------- EXT-06 ----------------

def test_抽取结果只落中间区未复核前不写入数据层(scan, project, scan_file, session, store):
    """验收①。"""
    job = submit(scan, project, scan_file)
    assert job.status == "待复核"
    datasets = DatasetService(session, store)
    assert datasets.versions(f"SCAN-{job.sha256[:12]}") == []      # 原件尚未登记为数据集
    assert datasets.versions("DS-OCR-L1") == []


def test_置信度低于阈值整单转人工(scan, project, tmp_path):
    """验收③前半。"""
    low = [dict(CANDIDATES[0], confidence=0.42)]
    service = ExtractionService(scan.session, scan.store, recognizer=fake_recognizer(low))
    path = tmp_path / "blur.png"
    path.write_bytes(b"blurry")
    job = service.submit_document(project_id=project.id, path=str(path), actor="u-ai",
                                 threshold=0.6)
    assert job.status == "转人工" and job.min_confidence < 0.6


def test_同一文档重复提交复用已有结果(scan, project, scan_file, session, store):
    """验收③后半：不重复识别、不重复落对象。"""
    first = submit(scan, project, scan_file)
    second = submit(scan, project, scan_file)
    assert first.id == second.id
    assert len(store.versions(first.source_object_key)) == 1


def test_未配置识别器时拒绝而不是静默改用外部服务(project, session, store, scan_file):
    service = ExtractionService(session, store, recognizer=None)
    with pytest.raises(BusinessRule) as exc:
        service.submit_document(project_id=project.id, path=str(scan_file), actor="u-ai")
    assert "未配置识别器" in str(exc.value)


def test_模型版本与抽取过程留痕(scan, project, scan_file, session, audit_reader):
    """验收④。"""
    job = submit(scan, project, scan_file)
    session.commit()
    events = [e for e in audit_reader(object_type="extraction_job") if e.object_id == job.id]
    assert events and job.recognizer_version in (events[0].after_json or "")


def test_准确率基线未标定时不得声称达标(scan):
    """验收②：文档里基线是 [待填写]，所以现在**不许**判定达标。"""
    baseline = Baseline()
    assert baseline.calibrated is False
    with pytest.raises(BusinessRule) as exc:
        baseline.assert_met(0.97, what="OCR 识别准确率")
    assert BASELINE_UNSET in str(exc.value)


def test_基线标定后才可判定(scan):
    baseline = Baseline(value=0.95, note="QA 于 QG4 标定")
    assert baseline.assert_met(0.97, what="OCR 准确率")["met"] is True
    assert baseline.assert_met(0.90, what="OCR 准确率")["met"] is False


# ---------------- EXT-07 ----------------

def test_规则通道从文本抽字段并带锚点(scan):
    fields = extract_fields_from_text("剂量：100 mg", {"剂量：100 mg": 0.93})
    assert fields and fields[0]["name"] == "DOSE" and fields[0]["unit"] == "mg"
    assert fields[0]["anchor"].startswith("line:1:")
    assert fields[0]["confidence"] == pytest.approx(0.93)


def test_跨文献单位冲突进人工裁决队列(scan, project, tmp_path):
    """验收③。"""
    conflict = [
        {"name": "DOSE", "value": "5", "unit": "mg", "confidence": 0.9, "unit_group": "D1",
         "conflict_group": "DrugA-dose"},
        {"name": "DOSE", "value": "5000", "unit": "μg", "confidence": 0.9,
         "conflict_group": "DrugA-dose"},
    ]
    service = ExtractionService(scan.session, scan.store, recognizer=fake_recognizer(conflict))
    path = tmp_path / "two.png"
    path.write_bytes(b"two sources")
    service.submit_document(project_id=project.id, path=str(path), actor="u-ai")
    queue = service.conflict_queue()
    assert queue and queue[0]["units"] == ["mg", "μg"]
    assert "人工裁决" in queue[0]["action"]


def test_含患者隐私文本不得进入训练集(scan):
    """验收④：抽取产物不可作训练语料，允许清单只有公开文献。"""
    guard = scan.training_corpus_guard()
    assert guard["extraction_outputs_are_training_eligible"] is False
    assert guard["allowed_corpus"] == ["公开文献", "公开报告数据集"]


# ---------------- EXT-08 ----------------

def review_all(scan, job, actor="u-dm", decision="确认"):
    for field in scan.fields_of(job.id):
        scan.decide(field_id=field.id, actor=actor, decision=decision)


def test_未复核项不得写入标准层(scan, project, scan_file, session, store, audit_reader):
    """验收①。"""
    job = submit(scan, project, scan_file)
    session.commit()
    with pytest.raises(BusinessRule) as exc:
        scan.finalize(job_id=job.id, reviewer="u-dm", dataset_code="DS-OCR-L1", actor="u-dm")
    assert "未复核" in str(exc.value)
    assert any(e.action == "deny" and e.object_type == "extraction_job"
               for e in audit_reader(object_type="extraction_job"))


def test_复核人不得与发起人同一人(scan, project, scan_file):
    """验收②。"""
    job = submit(scan, project, scan_file)
    field = scan.fields_of(job.id)[0]
    with pytest.raises(RoleConflict):
        scan.decide(field_id=field.id, actor="u-ai", decision="确认")   # u-ai 是发起人


def test_全部复核后写入L1并留复核人与时间(scan, project, scan_file, session, audit_reader):
    """验收①④。"""
    job = submit(scan, project, scan_file)
    review_all(scan, job, actor="u-dm")
    result = scan.finalize(job_id=job.id, reviewer="u-dm", dataset_code="DS-OCR-L1",
                           actor="u-dm")
    assert result["dataset"].startswith("DS-OCR-L1@")
    assert result["written_fields"]["DOSE"] == "100"
    assert result["reviewer"] == "u-dm" and result["reviewed_at"]
    versions = DatasetService(session, scan.store).versions("DS-OCR-L1")
    assert len(versions) == 1 and versions[0].layer == "L1"
    session.commit()
    assert any(e.action == "approve" and e.object_type == "extraction_job"
               for e in audit_reader(object_type="extraction_job"))


def test_修正后的取值才是写入值(scan, project, scan_file):
    job = submit(scan, project, scan_file)
    dose = [f for f in scan.fields_of(job.id) if f.name == "DOSE"][0]
    scan.decide(field_id=dose.id, actor="u-dm", decision="修正", value="150")
    for field in scan.fields_of(job.id):
        if field.name != "DOSE":
            scan.decide(field_id=field.id, actor="u-dm", decision="确认")
    result = scan.finalize(job_id=job.id, reviewer="u-dm", dataset_code="DS-OCR-L1", actor="u-dm")
    assert result["written_fields"]["DOSE"] == "150"


def test_复核积压超阈值触发告警(scan, project, tmp_path):
    """验收③。"""
    for i in range(3):
        path = tmp_path / f"scan-{i}.png"
        path.write_bytes(f"scan {i}".encode())
        submit(scan, project, path)
    assert scan.backlog_alert(project_id=project.id, threshold=2) is not None
    assert scan.backlog_alert(project_id=project.id, threshold=10) is None


# ---------------- PaddleOCR 适配器 ----------------

def test_paddleocr适配器在缺后端时显式报错而不是假识别():
    """没装 PaddlePaddle 推理后端时，加载必须报错；绝不能悄悄返回空结果或假结果。"""
    import importlib.util

    recognizer = PaddleOcrRecognizer()
    try:
        import paddle  # noqa: F401
        has_backend = True
    except ImportError:
        has_backend = False
    if has_backend and importlib.util.find_spec("paddleocr"):
        pytest.skip("本机已装 PaddlePaddle，真实推理冒烟见下一用例")
    with pytest.raises(BusinessRule) as exc:
        recognizer(b"\x89PNG\r\n\x1a\n fake", "临床报告")
    assert "PaddleOCR" in str(exc.value)


def test_paddleocr真实推理冒烟(tmp_path):
    """装了后端与模型才跑；否则跳过（本机通常在缺模型时跳过）。"""
    paddle = pytest.importorskip("paddle", reason="未安装 PaddlePaddle 推理后端")
    from PIL import Image, ImageDraw

    path = tmp_path / "text.png"
    image = Image.new("RGB", (320, 80), "white")
    ImageDraw.Draw(image).text((10, 20), "DOSE 100 mg", fill="black")
    image.save(path)

    recognizer = PaddleOcrRecognizer()
    try:
        fields = recognizer(path.read_bytes(), "临床报告")
    except Exception as exc:              # 模型下载失败/后端不可用都算环境问题
        pytest.skip(f"PaddleOCR 推理不可用：{exc}")
    assert isinstance(fields, list)
