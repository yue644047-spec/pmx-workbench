# -*- coding: utf-8 -*-
"""文档受理智能体的验收测试。

判据不是"能跑"，而是：**只问必要的问题、答完就不再问、不猜、可解释**。
"""

from __future__ import annotations

import pytest

from pmx.ai.intake import answer, create_session, get_session, view

FULL = """Population PK of Drug X (doi:10.1234/demo.2024.001)
Methods: NLME with FOCE. Data: GSE123456.
Results: CL = 1.5 L/h, AUC_inf = 66.667 mg/L*h.
"""

BARE = "这是一份内部方案，附件另发。"


def test_信息齐全时不再问问题():
    session = create_session(filename="paper.txt", text=FULL)
    assert session.questions == []
    assert session.status == "可以自动执行"
    assert session.next_question() is None


def test_信息缺失时只问第一件事():
    session = create_session(filename="plan.txt", text=BARE)
    first = session.next_question()
    assert first is not None
    assert first["key"] == "identifier"          # 固定顺序：先要标识
    assert len(session.questions) == 4           # 四件事都缺，但一次只问一件


def test_答完一题就少一题且不重复问():
    session = create_session(filename="plan2.txt", text=BARE)
    answer(session.session_id, key="identifier", value="内部编号 IN-2026-001")
    session = get_session(session.session_id)
    assert all("identifier" not in item for item in session.questions)
    assert session.next_question()["key"] == "data_source"


def test_全部答完后进入可执行状态():
    session = create_session(filename="plan3.txt", text=BARE)
    for key, value in (("identifier", "IN-1"), ("data_source", "上传文件"),
                       ("algorithm", "NCA"), ("expected", "无")):
        session = answer(session.session_id, key=key, value=value)
    assert session.questions == []
    assert session.status == "可以自动执行"
    steps = [item["step"] for item in session.steps]
    assert "import" in steps and "run" in steps


def test_只接受到方案里声明的问题():
    session = create_session(filename="plan4.txt", text=BARE)
    with pytest.raises(ValueError):
        answer(session.session_id, key="hack", value="x")


def test_同一份文档幂等开单():
    first = create_session(filename="same.txt", text=BARE)
    second = create_session(filename="same.txt", text=BARE)
    assert first.session_id == second.session_id


def test_空文档被拒绝():
    with pytest.raises(ValueError):
        create_session(filename="empty.txt", text="   ")


def test_视图能说清理解了什么还差什么():
    session = create_session(filename="paper2.txt", text=FULL)
    payload = view(session)
    assert payload["understood"]["doi"] == "10.1234/demo.2024.001"
    assert payload["questions_left"] == 0
    assert payload["plan"], "应给出接下来会自动做什么"
    assert payload["next_question"] is None


def test_计划里不会出现缺数据来源却要导入这种矛盾():
    session = create_session(filename="plan5.txt", text=BARE)
    session = answer(session.session_id, key="identifier", value="IN-9")
    session = answer(session.session_id, key="data_source", value="无")
    # 答「无」时仍然会列出导入步骤吗？不该：没有数据就不该声称要导入
    steps = [item["step"] for item in session.steps]
    assert "import" not in steps or session.answers.get("data_source") not in ("", "无")
