# -*- coding: utf-8 -*-
"""定量药理学工作台实施工作计划（P1–P4 拆分 · 融入 AI 能力）工作簿生成脚本

数据模块：
  wbs_data_p1.py — P1（28）+ P2（28）= 56 任务
  wbs_data_p2.py — P3（21）+ P4（20）+ 跨波次（4）= 45 任务；里程碑/交付物/团队/风险/AI 能力附表

结构锚点（全 sheet 统一）：标题行 1（合并居中）→ 表头行 2 → 数据行 3 起
公式：工期（=L-K+1）、总览 KPI（COUNTA/COUNTIF/COUNTIFS/SUM）、团队合计（SUM）；
      公式字符串写入后由 sheetagent recalc.py 第二层 formulas 引擎注入缓存值
配色：清新绿（表头 #70AD47 / 浅底 #E2EFDA / 强调 #548235）；AI 融入浅蓝 #DDEBF7（表头 #2E75B6）
"""
import math

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.properties import PageSetupProperties

from wbs_data_p1 import TASKS_P1P2
from wbs_data_p2 import (
    AI_CAPS, DELIVERABLES, MILESTONES, RISKS, TEAM, TASKS_CROSS, TASKS_P3P4,
)

OUT = (r"C:\Users\Administrator\WorkBuddy AI\2026-10-16-00-30-41"
       r"\output\ee8656b1-1ba7-4594-a748-5b72531b4c36"
       r"\定量药理学工作台实施工作计划_P1-P4拆分_融入AI能力.xlsx")

FONT = "微软雅黑"
# 清新绿（项目/任务主色）
C_GREEN_HEAD = "70AD47"; C_GREEN_DARK = "548235"; C_GREEN_LIGHT = "E2EFDA"; C_GREEN_BAND = "F0F7EC"
# AI 融入浅蓝（区分色）
C_BLUE_HEAD = "2E75B6"; C_BLUE_DARK = "1F4E79"; C_BLUE_LIGHT = "DDEBF7"; C_BLUE_BAND = "EAF1FA"
# 警示色
C_RED_TXT = "9C0006"; C_GRN_BG = "C6EFCE"; C_GRN_TXT = "006100"; C_YEL_BG = "FFEB9C"; C_RED_BG = "FFC7CE"; C_GRAY_BG = "D9D9D9"

_THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_MED = Side(style="medium", color=C_GREEN_HEAD)


# ---------------------------------------------------------------- 基础工具

def units(text):
    """按 Excel 列宽单位估算文本宽度（中文/全角字符=2，ASCII=1）"""
    return sum(2 if ord(ch) > 127 else 1 for ch in str(text))


def est_lines(text, width):
    if text in (None, ""):
        return 1
    return max(1, math.ceil(units(text) / max(4.0, width - 2)))


def row_height(pairs, min_h=20.0, cap=110.0):
    """pairs: [(text, effective_width), ...] → 行高（磅）"""
    lines = max((est_lines(t, w) for t, w in pairs), default=1)
    return min(cap, max(min_h, lines * 14.5 + 4))


def fill_range(ws, row, c1, c2, color):
    pf = PatternFill("solid", start_color=color)
    for col in range(c1, c2 + 1):
        ws.cell(row=row, column=col).fill = pf


def border_range(ws, row, c1, c2):
    for col in range(c1, c2 + 1):
        ws.cell(row=row, column=col).border = BORDER


def title_row(ws, text, last_col, dark=C_GREEN_DARK, height=34):
    ws.merge_cells(f"A1:{last_col}1")
    c = ws["A1"]
    c.value = text
    c.font = Font(name=FONT, size=14, bold=True, color="FFFFFF")
    c.alignment = Alignment(horizontal="center", vertical="center")
    fill_range(ws, 1, 1, ws[f"{last_col}1"].column, dark)
    ws.row_dimensions[1].height = height


def section_bar(ws, row, text, last_col, height=22):
    ws.merge_cells(f"A{row}:{last_col}{row}")
    c = ws[f"A{row}"]
    c.value = text
    c.font = Font(name=FONT, size=11, bold=True, color="FFFFFF")
    c.alignment = Alignment(horizontal="left", vertical="center")
    fill_range(ws, row, 1, ws[f"{last_col}{row}"].column, C_GREEN_DARK)
    ws.row_dimensions[row].height = height


def header_row(ws, headers, head_fill=C_GREEN_HEAD, height=24, font_size=10):
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=2, column=i, value=h)
        c.font = Font(name=FONT, size=font_size, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", start_color=head_fill)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BORDER
    ws.row_dimensions[2].height = height


def set_widths(ws, widths):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def setup_print(ws, area, landscape=False):
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_area = area
    ws.sheet_view.showGridLines = False


# ---------------------------------------------------------------- 1. 总览

def build_overview(wb):
    ws = wb["总览"]
    set_widths(ws, [14, 16, 13, 9, 10, 9, 26, 26])
    title_row(ws, "定量药理学工作台实施工作计划总览（P1–P4 拆分 · 融入 AI 能力）", "H")

    # 一、项目基本信息（锚点：行 2 节标题；数据行 3–10）
    section_bar(ws, 2, "一、项目基本信息", "H")
    info = [
        ("项目名称", "定量药理学工作台实施工作计划（P1–P4 拆分 · 融入 AI 能力）"),
        ("依据文档", "《定量药理学工作台设计方案（全部自研技术方案）V2.0》第 8 章（实施计划）与第 9 章（风险与对策）"),
        ("建设周期", "24 个月（第 1–24 月），P1–P4 四波次滚动交付，每波次 6 个月"),
        ("波次主题", "P1 底座 + 数据平台 + NCA → P2 核心建模引擎 → P3 高级模型 → P4 生态 + 申报"),
        ("团队规模", "41 人（方案 8.3 团队配置；AI 能力由既有角色承载，详见团队分工矩阵）"),
        ("任务规模", "101 项 WBS 任务（含 AI 能力融入 18 项），详见 WBS 任务总表"),
        ("AI 能力融入", "14 项能力 / 18 项任务：P1 AI 基础设施与治理、P2 IDP 与 AI 辅助建模、P3 LLM·RAG 与 AI 报告辅助、P4 AI 能力运营化"),
        ("交付与验收", "波次交付物 28 项；里程碑 5 个（M6 / M12 / M18 / M24 / PQ）；风险 16 项（原方案 12 + AI 专项 4）"),
    ]
    r = 3
    for label, value in info:
        c = ws.cell(row=r, column=1, value=label)
        c.font = Font(name=FONT, size=10, bold=True)
        c.fill = PatternFill("solid", start_color=C_GREEN_LIGHT)
        c.alignment = Alignment(horizontal="left", vertical="center")
        vc = ws.cell(row=r, column=2, value=value)
        vc.font = Font(name=FONT, size=10)
        vc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        border_range(ws, r, 1, 8)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
        ws.row_dimensions[r].height = row_height([(value, 109)])
        r += 1

    # 二、波次总览（锚点：行 12 节标题；表头行 13；数据行 14–18；合计行 19）
    section_bar(ws, 12, "二、波次总览", "H")
    heads = ["波次", "周期", "主题", "任务数", "交付物数", "AI任务数"]
    for i, h in enumerate(heads, start=1):
        c = ws.cell(row=13, column=i, value=h)
        c.font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", start_color=C_GREEN_HEAD)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BORDER
    gc = ws.cell(row=13, column=7, value="退出标准（最小可用能力集）")
    gc.font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
    gc.fill = PatternFill("solid", start_color=C_GREEN_HEAD)
    gc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.cell(row=13, column=8).fill = PatternFill("solid", start_color=C_GREEN_HEAD)
    border_range(ws, 13, 1, 8)
    ws.merge_cells("G13:H13")
    ws.row_dimensions[13].height = 24

    waves = [
        ("P1", "第 1–6 月", "底座 + 数据平台 + NCA",
         "基础设施上线；数据导入/标准化/审计闭环；治理底座（RBAC/ABAC/四眼/签名/QG0–QG2）可用；NCA 引擎通过基准验证；AI 基础设施与治理框架到位"),
        ("P2", "第 7–12 月", "核心建模引擎",
         "NLME 引擎（FO/FOCE/FOCE-I/SAEM + 协变量 + 全套诊断 + VPC）通过基准验证；PBPK 基础版可用；报告引擎；Python/R SDK；QG3–QG6 全链路贯通；IDP 与 AI 辅助建模交付"),
        ("P3", "第 13–18 月", "高级模型",
         "PBPK 完善版通过验证；PBBM 引擎上线并交付基准验证报告；贝叶斯引擎（TDM 个体化）通过验证；QSP 基础版（TGI 模型）上线；LLM 与知识平台交付"),
        ("P4", "第 19–24 月", "生态 + 申报",
         "QSP 完善版（免疫-肿瘤互作等）；优化算法库（贝叶斯优化/DoE）；注册申报支持（Define-XML/XSD 校验/申报包）；SDK 生态完善；平台运营化；AI 能力运营化"),
        ("跨波次", "第 1–24 月", "项目管理与组织保障",
         "项目管理与组织保障贯穿全程；里程碑评审按计划执行（M6 / M12 / M18 / M24 / PQ）"),
    ]
    r = 14
    for wave, period, theme, criteria in waves:
        ws.cell(row=r, column=1, value=wave).font = Font(name=FONT, size=10, bold=True)
        ws.cell(row=r, column=2, value=period)
        ws.cell(row=r, column=3, value=theme)
        ws.cell(row=r, column=4, value=f"=COUNTIF('WBS任务总表'!$C$3:$C$103,$A{r})")
        ws.cell(row=r, column=5, value=f"=COUNTIF('波次交付物'!$B$3:$B$30,$A{r})")
        ws.cell(row=r, column=6,
                value=f"=COUNTIFS('WBS任务总表'!$C$3:$C$103,$A{r},"
                      f"'WBS任务总表'!$Q$3:$Q$103,\"是\")")
        ws.cell(row=r, column=7, value=criteria)
        aligns = ["center", "center", "left", "center", "center", "center", "left"]
        for col in range(1, 8):
            c = ws.cell(row=r, column=col)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(horizontal=aligns[col - 1], vertical="center", wrap_text=True)
        for col in (4, 5, 6):
            ws.cell(row=r, column=col).number_format = "0"
        if r % 2 == 0:
            fill_range(ws, r, 1, 8, C_GREEN_BAND)
        border_range(ws, r, 1, 8)
        ws.merge_cells(start_row=r, start_column=7, end_row=r, end_column=8)
        ws.row_dimensions[r].height = row_height([(criteria, 52), (theme, 13)])
        r += 1

    # 合计行（行 19）
    ws.cell(row=19, column=1, value="合计")
    ws.cell(row=19, column=4, value="=SUM(D14:D18)")
    ws.cell(row=19, column=5, value="=SUM(E14:E18)")
    ws.cell(row=19, column=6, value="=SUM(F14:F18)")
    ws.cell(row=19, column=7, value="—")
    for col in range(1, 8):
        c = ws.cell(row=19, column=col)
        c.font = Font(name=FONT, size=10, bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.fill = PatternFill("solid", start_color=C_GREEN_LIGHT)
        c.border = Border(left=_THIN, right=_THIN, top=Side(style="medium", color=C_GREEN_DARK), bottom=_THIN)
    ws.cell(row=19, column=8).fill = PatternFill("solid", start_color=C_GREEN_LIGHT)
    ws.cell(row=19, column=8).border = Border(left=_THIN, right=_THIN, top=Side(style="medium", color=C_GREEN_DARK), bottom=_THIN)
    ws.merge_cells("G19:H19")
    ws.row_dimensions[19].height = 22

    # 三、关键统计（锚点：行 21 节标题；表头行 22；数据行 23–30）
    section_bar(ws, 21, "三、关键统计", "H")
    heads = ["指标", "数值"]
    for i, h in enumerate(heads, start=1):
        c = ws.cell(row=22, column=i, value=h)
        c.font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", start_color=C_GREEN_HEAD)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = BORDER
    nc = ws.cell(row=22, column=3, value="说明")
    nc.font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
    nc.fill = PatternFill("solid", start_color=C_GREEN_HEAD)
    nc.alignment = Alignment(horizontal="center", vertical="center")
    for col in range(3, 9):
        ws.cell(row=22, column=col).fill = PatternFill("solid", start_color=C_GREEN_HEAD)
    border_range(ws, 22, 1, 8)
    ws.merge_cells("C22:H22")
    ws.row_dimensions[22].height = 22

    kpis = [
        ("任务总数（WBS）", "=COUNTA('WBS任务总表'!$B$3:$B$103)", None,
         "WBS 任务总表数据行数（P1–P4 + 跨波次）"),
        ("AI 能力融入任务", "=COUNTIF('WBS任务总表'!$Q$3:$Q$103,\"是\")", None,
         "承接原方案既定 OCR 任务 1 项 + 本次融入 17 项"),
        ("AI 任务占比", "=IF(OR($B$23=\"\",$B$23=0),\"\",$B$24/$B$23)", "0.0%",
         "AI 任务数 / 任务总数"),
        ("波次交付物", "=COUNTA('波次交付物'!$A$3:$A$30)", None,
         "平台能力类 / 引擎类（含验证报告类）"),
        ("里程碑", "=COUNTA('里程碑与验收'!$A$3:$A$7)", None,
         "M6 / M12 / M18 / M24 / 平台整体验证（PQ）"),
        ("风险条目", "=COUNTA('风险与应对'!$A$3:$A$18)", None,
         "原方案 12 项 + AI 专项 4 项（R-13~R-16）"),
        ("团队人数", "=SUM('团队分工矩阵'!$B$3:$B$11)", None,
         "方案 8.3 团队配置"),
        ("建设周期（月）", 24, "0",
         "P1–P4 各 6 个月；跨波次任务贯穿全程"),
    ]
    r = 23
    for name, val, fmt, note in kpis:
        ws.cell(row=r, column=1, value=name).font = Font(name=FONT, size=10, bold=True)
        vc = ws.cell(row=r, column=2, value=val)
        vc.font = Font(name=FONT, size=10, bold=True)
        vc.alignment = Alignment(horizontal="center", vertical="center")
        if fmt:
            vc.number_format = fmt
        nc = ws.cell(row=r, column=3, value=note)
        nc.font = Font(name=FONT, size=10)
        nc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        if r % 2 == 0:
            fill_range(ws, r, 1, 8, C_GREEN_BAND)
        border_range(ws, r, 1, 8)
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
        ws.row_dimensions[r].height = row_height([(note, 93)])
        r += 1

    ws.sheet_properties.tabColor = C_GREEN_DARK
    setup_print(ws, "A1:H30")


# ---------------------------------------------------------------- 2. WBS 任务总表

WBS_HEADERS = ["序号", "WBS编号", "波次", "工作包", "任务名称", "领域", "交付物/产出", "前置任务",
               "负责人", "协作人", "开始月", "结束月", "工期(月)", "验收标准", "质量门", "优先级",
               "AI融入", "备注"] + [f"M{m}" for m in range(1, 25)]
WBS_WIDTHS = [5, 9, 8, 15, 32, 10, 38, 10, 13, 13, 7, 7, 7, 32, 9, 7, 7, 26] + [3.6] * 24
WBS_CENTER = {1, 2, 3, 6, 8, 9, 10, 11, 12, 13, 15, 16, 17}
WBS_WRAP = {4, 5, 7, 14, 18}


def build_wbs(wb, tasks):
    ws = wb.create_sheet("WBS任务总表")
    set_widths(ws, WBS_WIDTHS)
    title_row(ws, "WBS 任务总表（101 项任务，其中 AI 能力融入 18 项；右侧 M1–M24 为第 1–24 月甘特）", "AP")
    header_row(ws, WBS_HEADERS, height=26)
    for m in range(1, 25):  # 月份列表头字号收紧
        ws.cell(row=2, column=18 + m).font = Font(name=FONT, size=9, bold=True, color="FFFFFF")

    for i, t in enumerate(tasks):
        r = 3 + i
        band = C_GREEN_BAND if i % 2 == 1 else None
        values = [i + 1, t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7], t[8], t[9], t[10],
                  f'=IF(OR(K{r}="",L{r}=""),"",L{r}-K{r}+1)', t[11], t[12], t[13], t[14], t[15]]
        for col, val in enumerate(values, start=1):
            c = ws.cell(row=r, column=col, value=val)
            wrap = col in WBS_WRAP
            c.alignment = Alignment(horizontal="center" if col in WBS_CENTER else "left",
                                    vertical="center", wrap_text=wrap)
            c.font = Font(name=FONT, size=10)
            c.border = BORDER
            if col in (11, 12, 13):
                c.number_format = "0"
            if band:
                c.fill = PatternFill("solid", start_color=band)
        # 甘特列 M1–M24（S=19 … AP=42）
        m1, m2 = t[9], t[10]
        for m in range(1, 25):
            col = 18 + m
            c = ws.cell(row=r, column=col)
            c.border = Border(left=_MED if col == 19 else _THIN, right=_THIN, top=_THIN, bottom=_THIN)
            if m1 <= m <= m2:
                c.fill = PatternFill("solid", start_color=C_BLUE_LIGHT if t[14] == "是" else C_GREEN_LIGHT)
        ws.row_dimensions[r].height = row_height([
            (t[2], 15), (t[3], 32), (t[5], 38), (t[11], 32), (t[15], 26)])

    last = 2 + len(tasks)
    ws.freeze_panes = "F3"
    ws.auto_filter.ref = f"A2:AP{last}"
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.tabColor = C_GREEN_HEAD

    # 数据验证
    dv_wave = DataValidation(type="list", formula1='"P1,P2,P3,P4,跨波次"', allow_blank=True,
                             errorTitle="输入无效", error="波次须为 P1/P2/P3/P4/跨波次")
    dv_prio = DataValidation(type="list", formula1='"高,中,低"', allow_blank=True,
                             errorTitle="输入无效", error="优先级须为 高/中/低")
    dv_ai = DataValidation(type="list", formula1='"是,否"', allow_blank=True,
                           errorTitle="输入无效", error="AI 融入须为 是/否")
    for dv, rng in ((dv_wave, f"C3:C{last}"), (dv_prio, f"P3:P{last}"), (dv_ai, f"Q3:Q{last}")):
        dv.showErrorMessage = True
        ws.add_data_validation(dv)
        dv.add(rng)

    # 条件格式：AI 融入=是 → 蓝底蓝字；优先级=高 → 红字
    ws.conditional_formatting.add(
        f"Q3:Q{last}",
        CellIsRule(operator="equal", formula=['"是"'],
                   fill=PatternFill("solid", start_color=C_BLUE_LIGHT),
                   font=Font(name=FONT, size=10, bold=True, color=C_BLUE_DARK)))
    ws.conditional_formatting.add(
        f"P3:P{last}",
        CellIsRule(operator="equal", formula=['"高"'],
                   font=Font(name=FONT, size=10, bold=True, color=C_RED_TXT)))

    setup_print(ws, f"A1:R{last}", landscape=True)


# ---------------------------------------------------------------- 3. AI 能力规划

def build_ai_caps(wb):
    ws = wb.create_sheet("AI能力规划")
    set_widths(ws, [8, 26, 8, 12, 40, 36])
    title_row(ws, "AI 能力规划（14 项能力；对齐“全部自研”约束）", "F", dark=C_BLUE_DARK)
    header_row(ws, ["编号", "AI 能力", "波次", "关联任务", "能力范围", "治理与合规"],
               head_fill=C_BLUE_HEAD)
    for i, cap in enumerate(AI_CAPS):
        r = 3 + i
        for col, val in enumerate(cap, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 3, 4) else "left",
                vertical="center", wrap_text=col in (2, 5, 6))
            c.border = BORDER
            if i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_BLUE_BAND)
        ws.cell(row=r, column=3).fill = PatternFill("solid", start_color=C_BLUE_LIGHT)
        ws.row_dimensions[r].height = row_height([(cap[1], 26), (cap[4], 40), (cap[5], 36)])
    last = 2 + len(AI_CAPS)
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:F{last}"
    ws.sheet_properties.tabColor = C_BLUE_HEAD
    setup_print(ws, f"A1:F{last}")


# ---------------------------------------------------------------- 4. 里程碑与验收

def build_milestones(wb):
    ws = wb.create_sheet("里程碑与验收")
    set_widths(ws, [8, 24, 10, 8, 46, 10, 14, 20, 9])
    title_row(ws, "里程碑与验收（M6 / M12 / M18 / M24 / 平台整体验证 PQ）", "I")
    header_row(ws, ["编号", "里程碑", "时点", "波次", "退出标准（最小可用能力集）", "质量门",
                    "评审方", "证据类型", "状态"])
    for i, ms in enumerate(MILESTONES):
        r = 3 + i
        for col, val in enumerate(ms, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 3, 4, 6, 9) else "left",
                vertical="center", wrap_text=col in (2, 5, 7, 8))
            c.border = BORDER
            if i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_GREEN_BAND)
        ws.row_dimensions[r].height = row_height([(ms[1], 24), (ms[4], 46), (ms[7], 20)])
    last = 2 + len(MILESTONES)
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:I{last}"
    ws.sheet_properties.tabColor = C_GREEN_HEAD
    dv = DataValidation(type="list", formula1='"未开始,进行中,已完成,逾期"', allow_blank=True,
                        errorTitle="输入无效", error="状态须为 未开始/进行中/已完成/逾期")
    dv.showErrorMessage = True
    ws.add_data_validation(dv)
    dv.add(f"I3:I{last}")
    ws.conditional_formatting.add(
        f"I3:I{last}",
        CellIsRule(operator="equal", formula=['"已完成"'],
                   fill=PatternFill("solid", start_color=C_GRN_BG),
                   font=Font(name=FONT, size=10, color=C_GRN_TXT)))
    ws.conditional_formatting.add(
        f"I3:I{last}",
        CellIsRule(operator="equal", formula=['"进行中"'],
                   fill=PatternFill("solid", start_color=C_YEL_BG)))
    ws.conditional_formatting.add(
        f"I3:I{last}",
        CellIsRule(operator="equal", formula=['"逾期"'],
                   fill=PatternFill("solid", start_color=C_RED_BG),
                   font=Font(name=FONT, size=10, color=C_RED_TXT)))
    setup_print(ws, f"A1:I{last}")


# ---------------------------------------------------------------- 5. 波次交付物

def build_deliverables(wb):
    ws = wb.create_sheet("波次交付物")
    set_widths(ws, [10, 8, 12, 30, 44, 12, 10, 9])
    title_row(ws, "波次交付物（28 项：平台能力类 / 引擎类 / 验证报告类）", "H")
    header_row(ws, ["编号", "波次", "类别", "交付物", "内容", "关联任务", "质量门", "状态"])
    for i, d in enumerate(DELIVERABLES):
        r = 3 + i
        for col, val in enumerate(d, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 2, 3, 6, 7, 8) else "left",
                vertical="center", wrap_text=col in (4, 5))
            c.border = BORDER
            if i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_GREEN_BAND)
        ws.row_dimensions[r].height = row_height([(d[3], 30), (d[4], 44)])
    last = 2 + len(DELIVERABLES)
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:H{last}"
    ws.sheet_properties.tabColor = C_GREEN_HEAD
    dv = DataValidation(type="list", formula1='"未开始,进行中,已完成,逾期"', allow_blank=True,
                        errorTitle="输入无效", error="状态须为 未开始/进行中/已完成/逾期")
    dv.showErrorMessage = True
    ws.add_data_validation(dv)
    dv.add(f"H3:H{last}")
    for value, bg, txt in (("已完成", C_GRN_BG, C_GRN_TXT), ("进行中", C_YEL_BG, None),
                           ("逾期", C_RED_BG, C_RED_TXT)):
        ws.conditional_formatting.add(
            f"H3:H{last}",
            CellIsRule(operator="equal", formula=[f'"{value}"'],
                       fill=PatternFill("solid", start_color=bg),
                       font=Font(name=FONT, size=10, color=txt) if txt else None))
    setup_print(ws, f"A1:H{last}")


# ---------------------------------------------------------------- 6. 团队分工矩阵

def build_team(wb):
    ws = wb.create_sheet("团队分工矩阵")
    set_widths(ws, [16, 8, 34, 34, 30])
    title_row(ws, "团队分工矩阵（41 人；AI 能力由既有角色承载）", "E")
    header_row(ws, ["角色", "人数", "职责", "AI 相关职责", "主要任务（WBS）"])
    for i, role in enumerate(TEAM):
        r = 3 + i
        for col, val in enumerate(role, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10, bold=(col == 1))
            c.alignment = Alignment(
                horizontal="center" if col in (1, 2) else "left",
                vertical="center", wrap_text=col in (3, 4, 5))
            c.border = BORDER
            if col == 2:
                c.number_format = "0"
            if i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_GREEN_BAND)
        ws.row_dimensions[r].height = row_height([(role[2], 34), (role[3], 34), (role[4], 30)])
    total_row = 3 + len(TEAM)  # 行 12
    ws.cell(row=total_row, column=1, value="合计")
    ws.cell(row=total_row, column=2, value=f"=SUM(B3:B{total_row - 1})")
    ws.cell(row=total_row, column=2).number_format = "0"
    ws.cell(row=total_row, column=3, value="—")
    ws.cell(row=total_row, column=4, value="—")
    ws.cell(row=total_row, column=5, value="—")
    for col in range(1, 6):
        c = ws.cell(row=total_row, column=col)
        c.font = Font(name=FONT, size=10, bold=True)
        c.alignment = Alignment(horizontal="center" if col in (1, 2, 3, 4, 5) else "left",
                                vertical="center")
        c.fill = PatternFill("solid", start_color=C_GREEN_LIGHT)
        c.border = Border(left=_THIN, right=_THIN, top=Side(style="medium", color=C_GREEN_DARK),
                          bottom=_THIN)
    ws.row_dimensions[total_row].height = 22
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:E{total_row - 1}"
    ws.sheet_properties.tabColor = C_GREEN_HEAD
    setup_print(ws, f"A1:E{total_row}")


# ---------------------------------------------------------------- 7. 风险与应对

def build_risks(wb):
    ws = wb.create_sheet("风险与应对")
    set_widths(ws, [8, 10, 24, 18, 44, 16, 14, 9])
    title_row(ws, "风险与应对（16 项：原方案 12 项 + AI 专项 4 项）", "H")
    header_row(ws, ["编号", "类别", "风险描述", "影响", "缓解措施", "关联任务", "责任角色", "状态"])
    for i, rk in enumerate(RISKS):
        r = 3 + i
        is_ai = rk[1] == "AI"
        for col, val in enumerate(rk, start=1):
            c = ws.cell(row=r, column=col, value=val)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(
                horizontal="center" if col in (1, 2, 6, 7, 8) else "left",
                vertical="center", wrap_text=col in (3, 4, 5, 6))
            c.border = BORDER
            if i % 2 == 1:
                c.fill = PatternFill("solid", start_color=C_GREEN_BAND)
        if is_ai:  # AI 专项风险类别单元格浅蓝区分
            ws.cell(row=r, column=2).fill = PatternFill("solid", start_color=C_BLUE_LIGHT)
            ws.cell(row=r, column=2).font = Font(name=FONT, size=10, bold=True, color=C_BLUE_DARK)
        ws.row_dimensions[r].height = row_height([(rk[2], 24), (rk[3], 18), (rk[4], 44), (rk[5], 16)])
    last = 2 + len(RISKS)
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:H{last}"
    ws.sheet_properties.tabColor = C_GREEN_HEAD
    dv = DataValidation(type="list", formula1='"跟踪中,已缓解,已关闭"', allow_blank=True,
                        errorTitle="输入无效", error="状态须为 跟踪中/已缓解/已关闭")
    dv.showErrorMessage = True
    ws.add_data_validation(dv)
    dv.add(f"H3:H{last}")
    ws.conditional_formatting.add(
        f"H3:H{last}",
        CellIsRule(operator="equal", formula=['"已缓解"'],
                   fill=PatternFill("solid", start_color=C_GRN_BG),
                   font=Font(name=FONT, size=10, color=C_GRN_TXT)))
    ws.conditional_formatting.add(
        f"H3:H{last}",
        CellIsRule(operator="equal", formula=['"已关闭"'],
                   fill=PatternFill("solid", start_color=C_GRAY_BG)))
    setup_print(ws, f"A1:H{last}")


# ---------------------------------------------------------------- 8. 编制说明

NOTES = [
    ("文档性质", "本工作簿为《定量药理学工作台设计方案（全部自研技术方案）V2.0》第 8 章实施计划"
     "（P1–P4 波次，24 个月）与第 9 章风险对策的任务级拆分（WBS），并融入 AI 能力（本次设计增量）。"),
    ("数据来源", "任务与交付物口径源自设计方案 8.1/8.2 节；里程碑与验收源自 8.4 节；风险 R-1~R-12 "
     "源自第 9 章（12 项原方案识别项）；团队配置源自 8.3 节（41 人）。"),
    ("排期口径", "开始月/结束月为建议值，锚定波次区间（P1=第 1–6 月、P2=第 7–12 月、P3=第 13–18 月、"
     "P4=第 19–24 月；跨波次任务贯穿第 1–24 月）。任务级细排期需结合实际资源与 8.3.3 人月分配"
     "（设计方案中为 [待填写]）细化。"),
    ("AI 能力融入", "共 14 项 AI 能力、18 项 AI 任务（P1 4 项 / P2 5 项 / P3 5 项 / P4 4 项）、"
     "4 项 AI 专项风险（R-13~R-16）。其中 OCR 流水线（2.7.1）承接原方案既定 AI 技术路线，其余为本次融入。"
     "对齐“全部自研”约束：自部署开源模型、不调用外部 AI API、AI 输出纳入四眼复核、"
     "模型纳入治理与 QG4 类验证。"),
    ("状态口径", "里程碑与交付物状态：未开始/进行中/已完成/逾期（条件格式：已完成=绿、进行中=黄、逾期=红）。"
     "风险状态：跟踪中/已缓解/已关闭（已缓解=绿、已关闭=灰）。"),
    ("甘特口径", "WBS 任务总表右侧 M1–M24 列为第 1–24 月：绿色填充=原方案任务周期，"
     "蓝色填充=AI 能力融入任务周期。"),
    ("领域代码", "INF 基础设施；RUN 运行调度；DAT 数据平台；EXT 数据导入；GOV 治理合规；"
     "NCA 非房室分析；PMX 非线性混合效应（NLME）；PBP 生理药代动力学（PBPK）；"
     "PBBM 基于生理的生物药剂学模型；QSP 定量系统药理学；CTS 计算科学（求解器/算法库）；"
     "REP 报告；ANA 分析 SDK；REG 注册申报；PRJ 项目管理；DOC 文档处理；MOD 建模；"
     "组织；跨域；AI-INF/AI-DAT/AI-GOV/AI-LLM 为 AI 能力域。"),
    ("[待填写] 项", "设计方案 8.3.3 各波次人月分配、8.3.4 各波次算力与存储规格、7.1.4 相关性能阈值"
     "仍为 [待填写]，本工作簿沿用该标记；补充后应回填对应任务备注与风险 R-13 缓解措施。"),
    ("维护约定", "任务、里程碑、交付物与风险的变更须经波次评审同步更新本工作簿；AI 任务与能力变更"
     "须同步更新 AI 治理记录（模型仓库/血缘/评估记录），并复评风险 R-13~R-16。"),
    ("编制信息", "编制日期：2026-10-16；依据文档版本：V2.0（深化版）。"),
]


def build_notes(wb):
    ws = wb.create_sheet("编制说明")
    set_widths(ws, [16, 110])
    title_row(ws, "编制说明", "B")
    header_row(ws, ["主题", "说明"])
    for i, (topic, text) in enumerate(NOTES):
        r = 3 + i
        c = ws.cell(row=r, column=1, value=topic)
        c.font = Font(name=FONT, size=10, bold=True)
        c.fill = PatternFill("solid", start_color=C_GREEN_LIGHT)
        c.alignment = Alignment(horizontal="left", vertical="center")
        c.border = BORDER
        vc = ws.cell(row=r, column=2, value=text)
        vc.font = Font(name=FONT, size=10)
        vc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        vc.border = BORDER
        ws.row_dimensions[r].height = row_height([(text, 110)])
    ws.freeze_panes = "A3"
    ws.sheet_properties.tabColor = "808080"
    setup_print(ws, f"A1:B{2 + len(NOTES)}")


# ---------------------------------------------------------------- 主流程

def main():
    tasks = TASKS_P1P2 + TASKS_P3P4 + TASKS_CROSS
    # 数据完整性断言
    assert len(tasks) == 101, f"任务总数 {len(tasks)} != 101"
    assert all(len(t) == 16 for t in tasks), "任务元组字段数须为 16"
    for wave, n in (("P1", 28), ("P2", 28), ("P3", 21), ("P4", 20), ("跨波次", 4)):
        assert sum(1 for t in tasks if t[1] == wave) == n, f"{wave} 任务数不符"
    assert sum(1 for t in tasks if t[14] == "是") == 18, "AI 任务数须为 18"
    assert len(MILESTONES) == 5 and len(DELIVERABLES) == 28
    assert len(TEAM) == 9 and sum(t[1] for t in TEAM) == 41
    assert len(RISKS) == 16 and sum(1 for r in RISKS if r[1] == "AI") == 4
    assert len(AI_CAPS) == 14

    wb = Workbook()
    wb.active.title = "总览"
    build_overview(wb)
    build_wbs(wb, tasks)
    build_ai_caps(wb)
    build_milestones(wb)
    build_deliverables(wb)
    build_team(wb)
    build_risks(wb)
    build_notes(wb)

    wb.properties.title = "定量药理学工作台实施工作计划（P1–P4 拆分 · 融入 AI 能力）"
    wb.properties.subject = "依据 V2.0 设计方案第 8/9 章任务级拆分"
    wb.save(OUT)
    print(f"saved: {OUT}")
    print(f"sheets: {wb.sheetnames}")
    print(f"tasks: {len(tasks)} (AI: 18) | deliverables: 28 | milestones: 5 | risks: 16 | team: 41")


if __name__ == "__main__":
    main()
