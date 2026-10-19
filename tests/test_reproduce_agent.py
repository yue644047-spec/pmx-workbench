# -*- coding: utf-8 -*-
"""论文复现智能体的验收测试。

重点不是"能抽到东西"，而是：
  ① 抽不到就进 missing，**不编造**；
  ② 下载受策略约束（非 http、非白名单、无取数实现、超限 一律拒绝）；
  ③ 复现判定必须比对论文报告值，超容差就判未复现；
  ④ 算法指纹可复现（同输入同哈希）。
"""

from __future__ import annotations

import pytest

from pmx.ai.reproduce import (DownloadRefused, PaperRecord, compare_and_record, extract_paper,
                              fetch_dataset)

TEXT = """A Population PK Analysis of Drug X (doi:10.1234/abcd.2020.001)
We used NLME with FOCE. Data available at https://www.ncbi.nlm.nih.gov/geo/GSE123456.
Results: CL = 1.50 L/h, V = 10.0 L, AUC_inf = 66.667 mg/L*h.
"""


def test_抽取DOI数据源与算法():
    paper = extract_paper(TEXT)
    assert paper.doi == "10.1234/abcd.2020.001"
    assert "GSE123456" in paper.accessions
    assert any("NLME" == name for name in paper.algorithms)
    assert "https://www.ncbi.nlm.nih.gov/geo/GSE123456" in paper.dataset_urls


def test_doi不被当成结果指标():
    paper = extract_paper(TEXT)
    assert "doi" not in paper.reported
    assert paper.reported["cl"] == pytest.approx(1.50)
    assert paper.reported["auc_inf"] == pytest.approx(66.667)


def test_抽不到就进缺失列表而不是编造():
    paper = extract_paper("Some paper without any identifiers or numbers at all.")
    assert "doi" in paper.missing
    assert "dataset_source" in paper.missing
    assert "algorithm" in paper.missing
    assert paper.reported == {}


def test_空文本被拒绝():
    with pytest.raises(ValueError):
        extract_paper("   ")


def test_下载拒绝非http协议():
    with pytest.raises(DownloadRefused):
        fetch_dataset("ftp://example.org/data.csv", fetcher=lambda url: b"x")


def test_下载拒绝白名单外主机():
    with pytest.raises(DownloadRefused):
        fetch_dataset("https://evil.example.org/data.csv", fetcher=lambda url: b"x")


def test_默认不联网():
    with pytest.raises(DownloadRefused):
        fetch_dataset("https://www.ncbi.nlm.nih.gov/geo/GSE1")


def test_下载超限被拒绝():
    with pytest.raises(DownloadRefused):
        fetch_dataset("https://www.ncbi.nlm.nih.gov/geo/GSE1",
                      fetcher=lambda url: b"x" * 1024, max_bytes=16)


def test_下载成功返回哈希与大小():
    digest, size = fetch_dataset("https://raw.githubusercontent.com/a/b/c.csv",
                                 fetcher=lambda url: b"a,b\n1,2\n")
    assert size == 8 and len(digest) == 64


def test_偏差在容差内判为复现():
    paper = PaperRecord(algorithms=["NCA"], reported={"auc_inf": 66.667})
    record = compare_and_record(paper=paper, computed={"auc_inf": 66.7},
                                engine_ref="nca@1.0.0", kernel_build="k/1", tolerance=0.10)
    assert record.reproduced is True
    assert record.deviations["auc_inf"] < 0.01


def test_偏差超容差判为未复现并给原因():
    paper = PaperRecord(algorithms=["NCA"], reported={"auc_inf": 66.667})
    record = compare_and_record(paper=paper, computed={"auc_inf": 40.0},
                                engine_ref="nca@1.0.0", kernel_build="k/1", tolerance=0.10)
    assert record.reproduced is False
    assert any("超过容差" in reason for reason in record.reasons)


def test_没有同名指标时不给复现结论():
    paper = PaperRecord(algorithms=["NCA"], reported={"auc_inf": 66.667})
    record = compare_and_record(paper=paper, computed={"cmax": 10.0},
                                engine_ref="nca@1.0.0", kernel_build="k/1")
    assert record.reproduced is False
    assert any("没有同名指标" in reason for reason in record.reasons)


def test_算法指纹稳定且随引擎变化():
    paper = PaperRecord(algorithms=["NCA"], reported={"auc_inf": 1.0})
    first = compare_and_record(paper=paper, computed={"auc_inf": 1.0},
                               engine_ref="nca@1.0.0", kernel_build="k/1", seed=7)
    second = compare_and_record(paper=paper, computed={"auc_inf": 1.0},
                                engine_ref="nca@1.0.0", kernel_build="k/1", seed=7)
    other = compare_and_record(paper=paper, computed={"auc_inf": 1.0},
                               engine_ref="nlme@1.0.0", kernel_build="k/1", seed=7)
    assert first.fingerprint == second.fingerprint
    assert first.fingerprint != other.fingerprint
