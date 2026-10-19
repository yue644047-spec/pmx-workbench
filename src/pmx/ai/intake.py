# -*- coding: utf-8 -*-
"""文档受理智能体：上传 → 抽取 → **只问必要的** → 自动执行 → 停在需要人决策的地方。

设计原则（写在这里，避免越做越像表单）：
1. **人只做三件事**：上传文档、回答问题、做决定。其余步骤系统自己串起来。
2. **一次只问一件事**，且只问「不问就做不下去」的；能从文档里抽到的不问，能从上下文推断的不问。
3. **每个自动步骤都要能解释**：返回里说明"我做了什么、结果是什么、为什么停在这里"。
4. **不猜**：抽不到就问；用户答"没有"就记为明确的缺失，而不是编一个。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any

from .reproduce import PaperRecord, extract_paper

# 问题清单：键 → 问法。只收「不问就做不下去」的。
QUESTIONS: dict[str, str] = {
    "identifier": "这份文档的标识是什么？（DOI、方案编号或内部编号，随便一个能唯一定位的）",
    "data_source": "数据在哪里？（可以上传文件；或给一个库编号；如果只是文献结论、不需要数据，回「无」）",
    "algorithm": "想让它跑哪个分析？（非房室分析/NCA、群体PK、PBPK、PBBM、QSP、贝叶斯；不确定就回「不确定」）",
    "expected": "文档里有没有可以拿来核对的结果数值？（有就给指标=数值；没有回「无」）",
}

# 用户用这些词回答"没有"时，对应步骤必须从计划里去掉，
# 否则会出现"没有数据却声称要导入"这种自相矛盾的执行计划。
NEGATIVE_ANSWERS = {"无", "没有", "不需要", "none", "no", "-", "n/a"}

AUTO_STEPS = {
    "import": "把上传的文件登记成数据集",
    "qc": "对数据集做质量校验",
    "run": "用选定的算法跑一遍",
    "compare": "把跑出来的结果与文档报告值对比",
}


@dataclass
class IntakeSession:
    """一次文档受理。id 稳定可查，所有中间结论都留痕。"""

    session_id: str
    filename: str
    text: str
    understood: dict[str, Any] = field(default_factory=dict)
    answers: dict[str, str] = field(default_factory=dict)
    questions: list[str] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    status: str = "待回答"
    created_at: float = field(default_factory=time.time)

    # ---------------- 内部逻辑 ----------------

    def _resolve(self, key: str, extracted: PaperRecord) -> str:
        """看某个问题是否已经从文档或回答里得到答案。返回 '' 表示还没有。"""
        if key in self.answers:
            return self.answers[key]
        if key == "identifier" and (extracted.doi or extracted.accessions):
            return extracted.doi or ",".join(extracted.accessions)
        if key == "data_source" and (extracted.accessions or extracted.dataset_urls):
            return ",".join([*extracted.accessions, *extracted.dataset_urls])
        if key == "algorithm" and extracted.algorithms:
            return ",".join(extracted.algorithms)
        if key == "expected" and extracted.reported:
            return ",".join(f"{name}={value}" for name, value in extracted.reported.items())
        return ""

    def refresh(self, extracted: PaperRecord) -> None:
        """重算：还缺哪些答案；缺的按固定顺序排（一次只问第一件）。"""
        self.questions = [f"{key}||{QUESTIONS[key]}" for key in QUESTIONS
                          if not self._resolve(key, extracted)]
        if not self.questions:
            self.status = "可以自动执行"
        elif self.answers:
            self.status = "待回答"
        else:
            self.status = "待回答"

    def next_question(self) -> dict[str, str] | None:
        if not self.questions:
            return None
        key, text = self.questions[0].split("||", 1)
        return {"key": key, "question": text}

    def plan(self, extracted: PaperRecord) -> list[dict[str, str]]:
        """把「接下来系统会自动做什么」摊开给用户看，然后才去做。"""
        self.steps = []
        answer_data = (self.answers.get("data_source") or "").strip().lower()
        has_data = bool((answer_data and answer_data not in NEGATIVE_ANSWERS)
                        or extracted.accessions or extracted.dataset_urls)
        expected = (self.answers.get("expected") or "").strip().lower()
        has_expected = bool((expected and expected not in NEGATIVE_ANSWERS)
                            or extracted.reported)
        algorithm = (self.answers.get("algorithm") or "").strip()
        has_algorithm = bool((algorithm and algorithm not in NEGATIVE_ANSWERS
                              and algorithm != "不确定") or extracted.algorithms)
        if has_data:
            self.steps.append({"step": "import", "desc": AUTO_STEPS["import"], "auto": "pending"})
            self.steps.append({"step": "qc", "desc": AUTO_STEPS["qc"], "auto": "pending"})
        if has_algorithm:
            self.steps.append({"step": "run", "desc": AUTO_STEPS["run"], "auto": "pending"})
        if has_expected and has_algorithm:
            self.steps.append({"step": "compare", "desc": AUTO_STEPS["compare"], "auto": "pending"})
        return self.steps


_SESSIONS: dict[str, IntakeSession] = {}


def _session_id(filename: str, text: str) -> str:
    digest = hashlib.sha256(f"{filename}{text}".encode("utf-8")).hexdigest()[:12]
    return f"intake-{digest}"


def create_session(*, filename: str, text: str) -> IntakeSession:
    if not text or not text.strip():
        raise ValueError("文档内容为空：请提供可读文本（PDF 解析不在本版范围）")
    session_id = _session_id(filename, text)
    existing = _SESSIONS.get(session_id)
    if existing is not None:                       # 幂等：同一份文档不重复开单
        return existing
    extracted = extract_paper(text)
    session = IntakeSession(session_id=session_id, filename=filename, text=text,
                            understood=extracted.as_dict())
    session.refresh(extracted)
    session.plan(extracted)
    _SESSIONS[session_id] = session
    return session


def get_session(session_id: str) -> IntakeSession:
    session = _SESSIONS.get(session_id)
    if session is None:
        raise KeyError(f"受理单不存在：{session_id}")
    return session


def answer(session_id: str, *, key: str, value: str) -> IntakeSession:
    if key not in QUESTIONS:
        raise ValueError(f"不需要这个问题：{key!r}（只问 {sorted(QUESTIONS)}）")
    session = get_session(session_id)
    text = (value or "").strip()
    session.answers[key] = text
    extracted = extract_paper(session.text)
    session.refresh(extracted)
    session.plan(extracted)
    return session


def view(session: IntakeSession) -> dict[str, Any]:
    """给前端的形状：我理解到了什么、还差什么、接下来会自动做什么。"""
    extracted = extract_paper(session.text)
    return {"session_id": session.session_id, "filename": session.filename,
            "status": session.status,
            "understood": session.understood,
            "answers": session.answers,
            "next_question": session.next_question(),
            "questions_left": len(session.questions),
            "plan": session.steps,
            "decisions": [item for item in session.steps if item.get("auto") == "pending"]}
