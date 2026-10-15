# -*- coding: utf-8 -*-
"""为既有工作簿增补三张 sheet：资源需求 / 数据来源 / AI-引擎融合

策略：load_workbook 载入已有文件（保留全部原格式/公式/验证），
      在指定位置创建新 sheet，最后更新总览 KPI 区（本次补充计数）。

锚点（全 sheet 统一）：标题行 1 合并居中 → 表头行 2 → 数据行 3 起
配色：清新绿主色；"建议值 / 扩展建议"状态用浅蓝 #DDEBF7 区分
"""
import sys

from openpyxl import load_workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.properties import PageSetupProperties

sys.path.insert(0, r"C:\Users\Administrator\WorkBuddy AI\2026-10-16-00-30-41"
                   r"\output\ee8656b1-1ba7-4594-a748-5b72531b4c36"
                   r"\.定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.ref")
from build import (  # noqa: E402  复用样式与工具函数
    BORDER, BORDER as _B, C_BLUE_BAND, C_BLUE_DARK, C_BLUE_HEAD, C_BLUE_LIGHT,
    C_GRAY_BG, C_GREEN_BAND, C_GREEN_DARK, C_GREEN_HEAD, C_GREEN_LIGHT,
    C_GRN_BG, C_GRN_TXT, C_RED_BG, C_RED_TXT, C_YEL_BG, FONT,
    border_range, fill_range, header_row, row_height, section_bar,
    set_widths, setup_print, title_row,
)
from wbs_data_p3 import (AI_ENGINE_FUSION, DATA_SOURCES, FUSION_NOTES,
                         RESOURCES)  # noqa: E402

PATH = (r"C:\Users\Administrator\WorkBuddy AI\2026-10-16-00-30-41"
        r"\output\ee8656b1-1ba7-4594-a748-5b72531b4c36"
        r"\定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx")

_THIN = Side(style="thin", color="BFBFBF")
WARN = "（建议值，落地前须按实际负载标定）"


# ---------------------------------------------------------------- 资源需求

def build_resources(wb):
    ws = wb.create_sheet("资源需求")
    set_widths(ws, [9, 10, 30, 9, 13, 14, 14, 30, 40, 11])
    title_row(ws, f"核心引擎与平台资源需求{WARN}", "J")
    header_row(ws, ["编号", "类别", "资源项", "波次", "CPU", "内存", "GPU",
                    "规模/并行方式", "依据（设计文档锚点）", "状态"])
    r = 3
    for i, res in enumerate(RESOURCES):
        # 类别分组条
        if i == 0 or res[1] != RESOURCES[i - 1][1]:
            section_bar(ws, r, f"— {res[1]} —", "J", height=20)
            r += 1
        for col, val in enumerate(res, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 2, 4, 5, 6, 7, 10) else "left",
                vertical="center", wrap_text=col in (3, 8, 9))
            c.border = BORDER
            if col == 10:  # 状态列浅蓝
                c.fill = PatternFill("solid", start_color=C_BLUE_LIGHT)
                c.font = Font(name=FONT, size=10, bold=True, color=C_BLUE_DARK)
        ws.row_dimensions[r].height = row_height(
            [(res[2], 30), (res[7], 30), (res[8], 40)])
        r += 1
    last = r - 1
    # 说明区
    r += 1
    section_bar(ws, r, "口径说明", "J", height=20)
    notes = [
        "1) 设计文档仅锁定 7.1.2 性能目标与 2.5 双节点池架构；8.3.4 各波次算力与存储规格为 [待填写]，本表数值为基于性能目标的工程推导建议值。",
        "2) CPU/内存为单任务（或单节点）口径；集群实际容量 = 单节点规格 × 副本数 × 弹性系数，须结合并发任务量测算。",
        "3) AI 资源口径：自部署开源模型、不调用外部 AI API（对齐“全部自研”约束）；GPU 显存按主流开源模型推理需求估算。",
        "4) 存储容量测算依赖 8.3.3 人月分配与各波次数据量预估，补充后应同步更新本表。",
        "5) 7.1.4 性能告警与回归判定阈值须在部署后按实际负载标定，本表不含阈值数值。",
    ]
    for n in notes:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=10)
        c = ws.cell(row=r, column=1, value=n)
        c.font = Font(name=FONT, size=10)
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        border_range(ws, r, 1, 10)
        ws.row_dimensions[r].height = row_height([(n, 175)])
        r += 1
    ws.freeze_panes = "D3"
    ws.sheet_properties.tabColor = C_BLUE_HEAD
    setup_print(ws, f"A1:J{r - 1}")
    return last


# ---------------------------------------------------------------- 数据来源

def build_data_sources(wb):
    ws = wb.create_sheet("数据来源")
    set_widths(ws, [8, 12, 26, 22, 34, 32, 40, 12])
    title_row(ws, "数据来源与流转（设计文档 3.2 / 6.4.1 / 8.1 口径）", "H")
    header_row(ws, ["编号", "层级", "数据来源", "格式/载体", "入口方式",
                    "下游去向", "治理与合规约束", "关联任务"])
    for i, ds in enumerate(DATA_SOURCES):
        r = 3 + i
        for col, val in enumerate(ds, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 2, 8) else "left",
                vertical="center", wrap_text=col in (3, 4, 5, 6, 7))
            c.border = BORDER
            if i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_GREEN_BAND)
        # AI 数据集与系统自产用浅蓝区分
        if ds[1] in ("AI 数据集",):
            ws.cell(row=r, column=2).fill = PatternFill("solid", start_color=C_BLUE_LIGHT)
            ws.cell(row=r, column=2).font = Font(name=FONT, size=10, bold=True, color=C_BLUE_DARK)
        ws.row_dimensions[r].height = row_height(
            [(ds[2], 26), (ds[4], 34), (ds[5], 32), (ds[6], 40)])
    last = 2 + len(DATA_SOURCES)
    # 说明区
    r = last + 2
    section_bar(ws, r, "数据流转铁律（设计 3.2）", "H", height=20)
    notes = [
        "1) 向上流动只增不改：上层数据可由下层重新生成，任何清洗/映射/计算不得回写 L0 原始层。",
        "2) 治理层实体状态机单向推进：数据集锁库后不可修改，仅可作废并新建版本。",
        "3) L0 原始层是全部数据处理链路的唯一事实源头；原始文件连同校验和与导入审计入库，启用对象锁保护。",
        "4) 导入校验结论作为 QG2（数据就绪/锁库）判定输入：未通过质量校验的数据集无法被运行服务引用。",
        "5) 基准数据集以公开发表文献为主，每份附来源文献、预期结果与容差标准元数据，纳入配置管理（风险 R-11 对策）。",
    ]
    for n in notes:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=8)
        c = ws.cell(row=r, column=1, value=n)
        c.font = Font(name=FONT, size=10)
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        border_range(ws, r, 1, 8)
        ws.row_dimensions[r].height = row_height([(n, 130)])
        r += 1
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:H{last}"
    ws.sheet_properties.tabColor = C_GREEN_HEAD
    setup_print(ws, f"A1:H{r - 1}")
    return last


# ---------------------------------------------------------------- AI-引擎融合

def build_ai_fusion(wb):
    ws = wb.create_sheet("AI-引擎融合")
    set_widths(ws, [8, 14, 22, 24, 36, 40, 14, 11, 10])
    title_row(ws, "AI 与建模引擎融合（已规划 3 项 + 扩展建议 5 项）", "I", dark=C_BLUE_DARK)
    header_row(ws, ["编号", "目标引擎", "AI 能力", "融入模式", "作用范围",
                    "边界约束", "波次", "关联任务", "状态"], head_fill=C_BLUE_HEAD)
    r = 3
    for i, f in enumerate(AI_ENGINE_FUSION):
        if i == 3:  # 扩展建议分组条
            section_bar(ws, r, "— 扩展建议（本次新增，须追加波次任务后落地）—", "I", height=20)
            r += 1
        for col, val in enumerate(f, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 2, 7, 8, 9) else "left",
                vertical="center", wrap_text=col in (3, 4, 5, 6))
            c.border = BORDER
            if f[8] == "扩展建议":
                if i % 2 == 0:
                    pass
            elif i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_BLUE_BAND)
        st = ws.cell(row=r, column=9)
        st.fill = PatternFill("solid", start_color=C_BLUE_LIGHT if f[8] == "已规划" else C_GRAY_BG)
        st.font = Font(name=FONT, size=10, bold=True,
                       color=C_BLUE_DARK if f[8] == "已规划" else "404040")
        ws.row_dimensions[r].height = row_height(
            [(f[2], 22), (f[3], 24), (f[4], 36), (f[5], 40)])
        r += 1
    last = r - 1
    # 说明区
    r += 1
    section_bar(ws, r, "引擎内核为何不直接引入 AI（设计 4.2–4.8 口径）", "I", height=20)
    r += 1
    for engine, note in FUSION_NOTES:
        ws.cell(row=r, column=1, value=engine).font = Font(name=FONT, size=10, bold=True)
        ws.cell(row=r, column=1).alignment = Alignment(horizontal="left", vertical="center")
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=9)
        c = ws.cell(row=r, column=2, value=note)
        c.font = Font(name=FONT, size=10)
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        border_range(ws, r, 1, 9)
        ws.row_dimensions[r].height = row_height([(note, 155)])
        r += 1
    # 总原则
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=9)
    principle = ("总原则：AI 进入引擎的前置（初值/结构/先验）与后置（诊断解读/异常识别）环节，"
                 "不进入核心计算路径；所有 AI 输出均为辅助信息，须经人工复核与四眼原则确认，"
                 "不改变引擎的可复现性（复现三要素）与 QG4 验证结论。")
    c = ws.cell(row=r, column=1, value=principle)
    c.font = Font(name=FONT, size=10, bold=True, color=C_BLUE_DARK)
    c.fill = PatternFill("solid", start_color=C_BLUE_LIGHT)
    c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    border_range(ws, r, 1, 9)
    ws.row_dimensions[r].height = row_height([(principle, 175)])
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:I{last}"
    ws.sheet_properties.tabColor = C_BLUE_HEAD
    setup_print(ws, f"A1:I{r}")
    return last


# ---------------------------------------------------------------- 总览 KPI 补充

def update_kpi(wb, res_last, ds_last, fusion_last):
    """在总览 KPI 区下方追加"本次补充内容"小节（锚点：现有 KPI 止于行 30）"""
    ws = wb["总览"]
    ws.insert_rows(31, 12)  # 在第 31 行前插入 12 行
    section_bar(ws, 31, "四、本次补充内容（资源需求 / 数据来源 / AI-引擎融合）", "H")
    rows = [
        ("资源需求条目", f"=COUNTIF('资源需求'!$A$3:$A${res_last},\"RES-*\")",
         "含引擎资源 8 项 + AI 资源 3 项 + 节点池 3 项 + 存储 3 项（均为建议值）"),
        ("数据来源条目", f"=COUNTIF('数据来源'!$A$3:$A${ds_last},\"DS-*\")",
         "L0 原始层 5 项 + 基准数据 1 项 + AI 数据集 2 项 + 系统自产 3 项"),
        ("AI-引擎融合条目", f"=COUNTIF('AI-引擎融合'!$A$3:$A${fusion_last},\"FUS-*\")",
         "已规划 3 项（WBS 2.8.1–2.8.3）+ 扩展建议 5 项（FUS-04~FUS-08）"),
        ("三表合计条目", "=B32+B33+B34", "本次补充内容合计"),
        ("8.3.4 规格状态", "[待填写]",
         "资源需求表已提供建议值，可作为回填 8.3.4 的工程素材"),
        ("引擎内核 AI 策略", "辅助层外挂",
         "AI 进入前置/后置环节，不进入核心计算路径；详见 AI-引擎融合表说明区"),
    ]
    r = 32
    for name, val, note in rows:
        ws.cell(row=r, column=1, value=name).font = Font(name=FONT, size=10, bold=True)
        vc = ws.cell(row=r, column=2, value=val)
        vc.font = Font(name=FONT, size=10, bold=True)
        vc.alignment = Alignment(horizontal="center", vertical="center")
        if isinstance(val, str) and val.startswith("="):
            vc.number_format = "0"
        nc = ws.cell(row=r, column=3, value=note)
        nc.font = Font(name=FONT, size=10)
        nc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        if r % 2 == 0:
            fill_range(ws, r, 1, 8, C_GREEN_BAND)
        border_range(ws, r, 1, 8)
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
        ws.row_dimensions[r].height = row_height([(note, 93)])
        r += 1
    setup_print(ws, "A1:H42")


def main():
    assert len(RESOURCES) == 17, len(RESOURCES)
    assert len(DATA_SOURCES) == 11, len(DATA_SOURCES)
    assert len(AI_ENGINE_FUSION) == 8, len(AI_ENGINE_FUSION)

    wb = load_workbook(PATH)
    assert "资源需求" not in wb.sheetnames, "资源需求 sheet 已存在，勿重复追加"

    res_last = build_resources(wb)
    ds_last = build_data_sources(wb)
    fusion_last = build_ai_fusion(wb)
    update_kpi(wb, res_last, ds_last, fusion_last)

    # sheet 顺序：总览 / WBS / AI能力规划 / AI-引擎融合 / 资源需求 / 数据来源 / 里程碑 / 交付物 / 团队 / 风险 / 说明
    order = ["总览", "WBS任务总表", "AI能力规划", "AI-引擎融合", "资源需求", "数据来源",
             "里程碑与验收", "波次交付物", "团队分工矩阵", "风险与应对", "编制说明"]
    wb._sheets = [wb[s] for s in order]

    wb.save(PATH)
    print(f"saved: {PATH}")
    print(f"sheets({len(wb.sheetnames)}): {wb.sheetnames}")
    print(f"资源需求 {res_last - 2} 行数据 | 数据来源 {ds_last - 2} 行数据 | AI-引擎融合 {fusion_last} 行区段")


if __name__ == "__main__":
    main()
