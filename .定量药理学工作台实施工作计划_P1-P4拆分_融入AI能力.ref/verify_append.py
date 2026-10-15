# -*- coding: utf-8 -*-
"""补充后完整校验：11 sheet 结构 + 新表内容 + 原有 sheet 未损坏 + 缓存值"""
import openpyxl

PATH = (r"C:\Users\Administrator\WorkBuddy AI\2026-10-16-00-30-41"
        r"\output\ee8656b1-1ba7-4594-a748-5b72531b4c36"
        r"\定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx")

wbv = openpyxl.load_workbook(PATH, data_only=True)
wbf = openpyxl.load_workbook(PATH, data_only=False)
ok = []

# 1. sheet 数量与顺序
expect = ["总览", "WBS任务总表", "AI能力规划", "AI-引擎融合", "资源需求", "数据来源",
          "里程碑与验收", "波次交付物", "团队分工矩阵", "风险与应对", "编制说明"]
assert wbv.sheetnames == expect, wbv.sheetnames
ok.append("11 张 sheet 顺序正确")

# 2. 资源需求表
ws = wbf["资源需求"]
res_rows = sum(1 for r in range(3, 40)
               if ws.cell(row=r, column=1).value and str(ws.cell(row=r, column=1).value).startswith("RES-"))
assert res_rows == 17, res_rows
cats = {}
for r in range(3, 40):
    v = ws.cell(row=r, column=1).value
    if v and str(v).startswith("RES-"):
        cats[ws.cell(row=r, column=2).value] = cats.get(ws.cell(row=r, column=2).value, 0) + 1
assert cats == {"引擎资源": 8, "AI 资源": 3, "节点池": 3, "存储": 3}, cats
ok.append(f"资源需求：17 条目 {cats}")

# 3. 数据来源表
ws = wbf["数据来源"]
ds_rows = [ws.cell(row=r, column=1).value for r in range(3, 20)]
ds_rows = [v for v in ds_rows if v and str(v).startswith("DS-")]
assert len(ds_rows) == 11, len(ds_rows)
layers = {}
for r in range(3, 20):
    v = ws.cell(row=r, column=1).value
    if v and str(v).startswith("DS-"):
        layers[ws.cell(row=r, column=2).value] = layers.get(ws.cell(row=r, column=2).value, 0) + 1
assert layers == {"L0 原始层": 5, "基准数据": 1, "AI 数据集": 2, "系统自产": 3}, layers
ok.append(f"数据来源：11 条目 {layers}")

# 4. AI-引擎融合表
ws = wbf["AI-引擎融合"]
fus = []
for r in range(3, 20):
    v = ws.cell(row=r, column=1).value
    if v and str(v).startswith("FUS-"):
        fus.append((v, ws.cell(row=r, column=9).value))
assert len(fus) == 8, len(fus)
planned = [f for f in fus if f[1] == "已规划"]
ext = [f for f in fus if f[1] == "扩展建议"]
assert len(planned) == 3 and len(ext) == 5, (len(planned), len(ext))
assert {f[0] for f in planned} == {"FUS-01", "FUS-02", "FUS-03"}
assert {f[0] for f in ext} == {"FUS-04", "FUS-05", "FUS-06", "FUS-07", "FUS-08"}
ok.append("AI-引擎融合：8 条（已规划 3 + 扩展建议 5）")

# 5. 原有 sheet 未损坏
ws = wbf["WBS任务总表"]
n = sum(1 for r in range(3, 104) if ws.cell(row=r, column=2).value)
assert n == 101 and ws.max_column == 42 and ws.freeze_panes == "F3"
assert ws.auto_filter.ref == "A2:AP103"
ok.append("WBS任务总表完好（101 任务 / 42 列 / 冻结筛选保留）")

ov = wbv["总览"]
assert ov["B23"].value == 101 and ov["B24"].value == 18 and ov["B29"].value == 41
assert ov["D19"].value == 101 and ov["F19"].value == 18
ok.append("总览原有 KPI 缓存值完好")

# 6. 新增 KPI 缓存值（行 32-37）
assert ov["B32"].value == 17, ov["B32"].value
assert ov["B33"].value == 11, ov["B33"].value
assert ov["B34"].value == 8, ov["B34"].value
assert ov["B35"].value == 36, ov["B35"].value   # 17+11+8
assert ov["B36"].value == "[待填写]"
ok.append(f"新增 KPI 缓存值正确（资源 {int(ov['B32'].value)} / 数据来源 {int(ov['B33'].value)} / 融合 {int(ov['B34'].value)} / 合计 {int(ov['B35'].value)}）")

# 7. 团队合计公式仍有效
assert wbv["团队分工矩阵"]["B12"].value == 41
# 8. 工期公式仍有效
wsv = wbv["WBS任务总表"]
assert wsv["M3"].value == 2.0 and wsv["M3"].value is not None
ok.append("团队合计 41 与工期公式缓存值完好")

for line in ok:
    print("PASS:", line)
print("\n全部校验通过")
