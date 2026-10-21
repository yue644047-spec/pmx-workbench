# -*- coding: utf-8 -*-
"""控制台可见文案的**唯一来源**。

为什么单独一处：界面文案会随设计稿反复改，测试若断整句中文，每改一次就是为了
"文案变了"而红一次，真正该抓的语义回归被淹没（P0-1 的根因）。

约定：
- 测试只断言 ``code`` / ``kind`` / ``target`` 这类语义不变量，不断言这里的中文；
- 要改措辞，只动本文件，调用方与测试都不用跟。
"""

from __future__ import annotations

# ---- 「现在该做什么」的动作文案（console/next-steps）----
NEXT_IMPORT = "先导入一份数据或论文"
NEXT_LOCK = "确认 {count} 份数据不再改动（定稿）"
NEXT_FIRST_RUN = "算第一次结果"
NEXT_APPROVE = "审批 {count} 份待批报告"
NEXT_FIRST_REPORT = "生成第一份报告"

# ---- 「待我处理」的条目文案（console/inbox）----
INBOX_LOCK_TITLE = "{ref} 还没定稿（锁库后才能用于分析）"
INBOX_LOCK_HINT = "定稿 = 锁库：确认这份数据不再改动，之后才能拿它算结果"
INBOX_REPORT_REVIEW_TITLE = "报告 {ref} 待复核"
INBOX_REPORT_APPROVE_TITLE = "报告 {ref} 待批准"
INBOX_REPORT_HINT = "需要复核人与批准人分别签字"
INBOX_GATE_TITLE = "{gate} 处于「{state}」"
INBOX_GATE_HINT = "质量门未放行前，下游环节不可用"
