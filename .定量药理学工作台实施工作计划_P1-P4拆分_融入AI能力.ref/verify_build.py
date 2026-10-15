# -*- coding: utf-8 -*-
"""交付前结构校验：缓存值 / 锚点 / 冻结筛选 / 数据验证 / 条件格式 / 甘特填充"""
import openpyxl

PATH = (r"C:\Users\Administrator\WorkBuddy AI\2026-10-16-00-30-41"
        r"\output\ee8656b1-1ba7-4594-a748-5b72531b4c36"
        r"\定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx")

wbv = openpyxl.load_workbook(PATH, data_only=True)
wbf = openpyxl.load_workbook(PATH, data_only=False)
ok = []

# 1. sheet 结构
expect_sheets = ["总览", "WBS任务总表", "AI能力规划", "里程碑与验收", "波次交付物",
                 "团队分工矩阵", "风险与应对", "编制说明"]
assert wbv.sheetnames == expect_sheets, wbv.sheetnames
ok.append(f"sheets 8 张顺序正确")

# 2. WBS 锚点与规模
ws = wbf["WBS任务总表"]
assert ws.max_column == 42, f"WBS 列数 {ws.max_column}"
assert ws["B104"].value is None and ws["B103"].value is not None, "数据应止于 103 行"
n = sum(1 for r in range(3, 104) if ws.cell(row=r, column=2).value)
assert n == 101, n
assert ws.freeze_panes == "F3", ws.freeze_panes
assert ws.auto_filter.ref == "A2:AP103", ws.auto_filter.ref
assert ws["A1"].value and "WBS 任务总表" in ws["A1"].value
assert ws["S2"].value == "M1" and ws["AP2"].value == "M24"
ok.append(f"WBS：101 任务 / 42 列（A–AP）/ 冻结 F3 / 筛选 A2:AP103 / 甘特 M1–M24")

# 3. 缓存值
ov = wbv["总览"]
checks = [
    (ov["D14"].value, 28, "P1 任务数"), (ov["D15"].value, 28, "P2 任务数"),
    (ov["D16"].value, 21, "P3 任务数"), (ov["D17"].value, 20, "P4 任务数"),
    (ov["D18"].value, 4, "跨波次任务数"), (ov["D19"].value, 101, "任务总数合计"),
    (ov["E19"].value, 28, "交付物合计"), (ov["F19"].value, 18, "AI 任务合计"),
    (ov["B23"].value, 101, "KPI 任务总数"), (ov["B24"].value, 18, "KPI AI 任务数"),
    (ov["B26"].value, 28, "KPI 交付物"), (ov["B27"].value, 5, "KPI 里程碑"),
    (ov["B28"].value, 16, "KPI 风险"), (ov["B29"].value, 41, "KPI 团队人数"),
]
for got, want, name in checks:
    assert got == want, f"{name}: {got} != {want}"
ratio = ov["B25"].value
assert abs(ratio - 18 / 101) < 1e-6, ratio
ok.append(f"总览 KPI 全部正确（任务 101 / AI 18 / 占比 {ratio:.1%} / 交付物 28 / 里程碑 5 / 风险 16 / 团队 41）")

# 4. 工期公式与缓存
wsv = wbv["WBS任务总表"]
d = {ws.cell(row=r, column=2).value: (ws.cell(row=r, column=11).value,
                                      ws.cell(row=r, column=12).value,
                                      wsv.cell(row=r, column=13).value)
     for r in range(3, 104)}
for code, (m1, m2, dur) in d.items():
    assert dur == m2 - m1 + 1, f"{code} 工期 {dur} != {m2 - m1 + 1}"
assert d["0.1.1"] == (1, 24, 24) and d["3.4.4"] == (17, 18, 2) and d["4.6.2"] == (24, 24, 1)
ok.append("工期公式 101 项全部正确（含跨波次 0.1.1=24 月、4.6.2=1 月）")

# 5. 甘特填充抽检（跨波次行 + AI 行 + 普通行）
def gantt(code):
    for r in range(3, 104):
        if ws.cell(row=r, column=2).value == code:
            fills = [ws.cell(row=r, column=18 + m).fill.start_color.rgb
                     for m in range(1, 25)]
            return [m for m, f in enumerate(fills, start=1)
                    if f and f[-6:] in ("E2EFDA", "DDEBF7")]
g1, g2, g3 = gantt("1.1.1"), gantt("1.7.1"), gantt("2.7.1")
assert g1 == list(range(1, 3)) and g2 == list(range(1, 3)) and g3 == list(range(10, 12)), (g1, g2, g3)
ok.append("甘特填充正确（原任务绿 E2EFDA / AI 任务蓝 DDEBF7）")

# 6. 数据验证与条件格式
for sheet, rngs in (("WBS任务总表", ["C3:C103", "P3:P103", "Q3:Q103"]),
                    ("里程碑与验收", ["I3:I7"]),
                    ("波次交付物", ["H3:H30"]),
                    ("风险与应对", ["H3:H18"])):
    dvs = wbf[sheet].data_validations.dataValidation
    assert dvs, f"{sheet} 无数据验证"
    got = {str(dv.sqref) for dv in dvs}
    for rng in rngs:
        assert any(rng in g for g in got), f"{sheet} 缺少 {rng}"
def cf_count(sheet):
    return sum(len(rules) for rules in wbf[sheet].conditional_formatting._cf_rules.values())

assert cf_count("WBS任务总表") == 2
assert cf_count("里程碑与验收") == 3
assert cf_count("波次交付物") == 3
assert cf_count("风险与应对") == 2
ok.append("数据验证 8 组下拉 + 条件格式 10 组规则全部就位")

# 7. 附表规模
assert wbf["AI能力规划"].max_row == 16 and wbf["里程碑与验收"].max_row == 7
assert wbf["波次交付物"].max_row == 30 and wbf["风险与应对"].max_row == 18
assert wbf["团队分工矩阵"]["B12"].value == "=SUM(B3:B11)" and wbv["团队分工矩阵"]["B12"].value == 41
assert wbf["编制说明"].max_row == 12
ok.append("附表规模正确（AI 14 / 里程碑 5 / 交付物 28 / 团队 9+合计 / 风险 16 / 说明 10）")

# 8. 风险 AI 标记
rk = wbf["风险与应对"]
ai_rows = [r for r in range(3, 19) if rk.cell(row=r, column=2).value == "AI"]
assert [rk.cell(row=r, column=1).value for r in ai_rows] == ["R-13", "R-14", "R-15", "R-16"]
ok.append("AI 专项风险 R-13~R-16 定位正确")

for line in ok:
    print("PASS:", line)
print("\n全部校验通过")
