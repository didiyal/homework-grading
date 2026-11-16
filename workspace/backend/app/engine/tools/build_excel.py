# -*- coding: utf-8 -*-
"""成绩 Excel 生成（Step 7 前半，FR-22）：三 Sheet 输出。

行为基准：移植自 skill `assignment-grading/scripts/build_xlsx.py`
（C:\\Users\\Administrator\\.claude\\skills\\assignment-grading\\scripts\\build_xlsx.py），
三 Sheet 结构、表头样式（蓝底白字 4472C4）、高亮规范与该脚本保持一致：

- Sheet1 批改明细：学号|姓名|成绩|评分依据|评语|文档情况|异常标注；
  成绩列取 Grade.final_score（有人工改分即人工分，否则机器分，FR-22「导出包含人工改分」）；
  仅基础分行（base_only=true）整行黄底 FFFFFF00；failed 行红字标注（FF0000）；
- Sheet2 缺交名单：Student.status=missing 的行，整行橙底 FFC000
  （skill 原为 FCE4D6 浅橙，本版按任务卡要求加深为 FFC000——结构行为不变）；
- Sheet3 复核清单：学号|姓名|复核原因|当前成绩|文档情况|异常标注，
  口径同 GET /api/batches/{id}/review（failed 或异常标注非空）。

数据源为库内 Grade/Student（非 scores.json），入口签名按任务卡：
    build_excel(batch_id, db, out_path=None) -> Path
out_path 缺省写到 data/outputs/{batch_id}/批改明细-<批次名>-<日期>.xlsx。
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Batch, Student
from app.services.review import batch_rows, need_review, parse_notes, review_reason
from app.services.storage import resolve_data_path

# —— 高亮规范（与 skill build_xlsx.py 对齐；FFFF00=黄 / FFC000=橙）——
HDR_FILL = PatternFill("solid", fgColor="4472C4")   # 表头蓝底白字（skill 同款）
BASE_FILL = PatternFill("solid", fgColor="FFFFFF00")  # 仅基础分整行黄底
MISS_FILL = PatternFill("solid", fgColor="FFC000")   # 缺交整行橙底
FAIL_FONT = Font(color="FF0000", bold=True)          # failed 行红字
THIN = Side(style="thin", color="BBBBBB")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HDR_FONT = Font(bold=True, color="FFFFFF", size=10)
CENTER = Alignment(horizontal="center", vertical="center")
WRAP = Alignment(wrap_text=True, vertical="top")

# 三个 Sheet 的列定义（列名与 skill 结构对应；明细按 FR-22 增「文档情况」列）
DETAIL_COLS = ["学号", "姓名", "成绩", "评分依据", "评语", "文档情况", "异常标注"]
MISSING_COLS = ["学号", "姓名", "状态"]
REVIEW_COLS = ["学号", "姓名", "复核原因", "当前成绩", "文档情况", "异常标注"]


def _style_header(ws, cols: list[str], widths: list[int]) -> None:
    """表头样式（skill style_sheet 同款）：蓝底白字加粗、列宽、冻结首行。"""
    ws.append(cols)
    for j in range(1, len(cols) + 1):
        c = ws.cell(row=1, column=j)
        c.fill, c.font, c.alignment, c.border = HDR_FILL, HDR_FONT, CENTER, BORDER
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 22


def _default_out_path(db: Session, batch_id: int) -> Path:
    """缺省输出路径：data/outputs/{batch_id}/批改明细-<批次名>-<日期>.xlsx。"""
    batch = db.get(Batch, batch_id)
    name = batch.name if batch is not None else f"batch{batch_id}"
    # 文件名里的路径非法字符兜底替换（Windows 不允许 \\ / : * ? " < > |）
    safe_name = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in name)
    out_dir = resolve_data_path(f"outputs/{batch_id}")
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / f"批改明细-{safe_name}-{date.today().isoformat()}.xlsx"


def build_excel(batch_id: int, db: Session, out_path: str | Path | None = None) -> Path:
    """三 Sheet 成绩 Excel 主入口（FR-22）。

    返回落盘绝对路径；批次不存在 → AppError 404（与 results 端点同口径）。
    """
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    path = Path(out_path) if out_path else _default_out_path(db, batch_id)
    path.parent.mkdir(parents=True, exist_ok=True)

    grades = batch_rows(db, batch_id)

    wb = Workbook()

    # —— Sheet1 批改明细 ——
    ws1 = wb.active
    ws1.title = "批改明细"
    _style_header(ws1, DETAIL_COLS, [13, 10, 8, 36, 36, 14, 20])
    for ri, g in enumerate(grades, 2):
        student = g.student
        values = [
            student.sid,
            student.name,
            g.final_score,
            g.score_basis or "",
            g.comment or "",
            g.doc_status or "",
            "；".join(parse_notes(g.abnormal_notes)),
        ]
        for j, val in enumerate(values, 1):
            cell = ws1.cell(row=ri, column=j, value=val)
            cell.border, cell.alignment = BORDER, WRAP
        # 高亮（skill 口径）：仅基础分行整行黄底；failed 行整行红字标注
        if g.base_only:
            for j in range(1, len(DETAIL_COLS) + 1):
                ws1.cell(row=ri, column=j).fill = BASE_FILL
        if g.status == "failed":
            for j in range(1, len(DETAIL_COLS) + 1):
                ws1.cell(row=ri, column=j).font = FAIL_FONT

    # —— Sheet2 缺交名单（花名册 − 已交；Student.status 由对账服务维护）——
    missing_students = (
        db.query(Student)
        .filter(Student.batch_id == batch_id, Student.status == "missing")
        .order_by(Student.sid)
        .all()
    )
    ws2 = wb.create_sheet("缺交名单")
    _style_header(ws2, MISSING_COLS, [13, 10, 10])
    for ri, s in enumerate(missing_students, 2):
        for j, val in enumerate([s.sid, s.name, "缺交"], 1):
            cell = ws2.cell(row=ri, column=j, value=val)
            cell.border, cell.alignment = BORDER, WRAP
            cell.fill = MISS_FILL  # 缺交整行橙底（skill 缺交行着色规范）

    # —— Sheet3 复核清单（口径 = review 单源：failed 或 abnormal_notes 非空）——
    review_grades = [g for g in grades if need_review(g)]
    ws3 = wb.create_sheet("复核清单")
    _style_header(ws3, REVIEW_COLS, [13, 10, 32, 10, 14, 20])
    for ri, g in enumerate(review_grades, 2):
        values = [
            g.student.sid,
            g.student.name,
            review_reason(g),
            g.final_score,
            g.doc_status or "",
            "；".join(parse_notes(g.abnormal_notes)),
        ]
        for j, val in enumerate(values, 1):
            cell = ws3.cell(row=ri, column=j, value=val)
            cell.border, cell.alignment = BORDER, WRAP

    wb.save(path)
    return path
