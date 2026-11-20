# -*- coding: utf-8 -*-
"""复核口径单源（FR-21，results/build_excel/stats_report 三处共用）。

复核清单口径（与 task-breakdown Step 6 一致）：
  一名学生进入复核清单 ⇔ 该生 Grade.status == 'failed'（批改失败，FR-12/21）
  或 abnormal_notes 非空（文档判定异常/解析备注等留痕）。

复用原因：Step 6 的复核端点、Step 7 的 Excel Sheet3 与统计「待复核数」
必须用同一口径，否则三处数字会对不上（skill 第 9 步指标的隐含约束）。
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session, joinedload

from app.constants import GradeStatus
from app.models import Grade, Student

# Grade.status 取值（单生状态机，见 models.Grade 注释）。
# 从 constants re-export：本模块是复核口径单源，stats_report.py 等调用方
# 仍按 `from app.services.review import GRADE_FAILED` 导入，调用方无需改动。
GRADE_DONE = GradeStatus.DONE
GRADE_FAILED = GradeStatus.FAILED


def parse_notes(raw: str | None) -> list[str]:
    """Grade.abnormal_notes（JSON 文本）→ list[str]；脏数据兜底为空列表。

    - None/空串 → []；
    - 合法 JSON 数组 → 原样；
    - 非 JSON 文本（防御手工插库）→ 当作单条标注包成列表（留痕不丢）。
    """
    text = (raw or "").strip()
    if not text:
        return []
    try:
        val = json.loads(text)
    except ValueError:
        return [text]
    return list(val) if isinstance(val, list) else [str(val)]


def need_review(grade: Grade | None) -> bool:
    """复核判定（口径单源）：批改失败 或 异常标注非空。"""
    if grade is None:
        return False
    if grade.status == GRADE_FAILED:
        return True
    return bool(parse_notes(grade.abnormal_notes))


def review_reason(grade: Grade) -> str:
    """复核原因文本（Excel Sheet3「复核原因」列）：
    failed 优先展示失败原因；否则拼接异常标注。"""
    if grade.status == GRADE_FAILED:
        return (grade.error_message or "批改失败").strip()
    return "；".join(parse_notes(grade.abnormal_notes))


def _grade_query(db: Session, batch_id: int):
    """批次内 Grade 查询（join Student 到批次 + 预加载 Student 防 N+1）。"""
    return (
        db.query(Grade)
        .join(Student, Grade.student_id == Student.id)
        .filter(Student.batch_id == batch_id)
        .options(joinedload(Grade.student))
    )


def batch_rows(db: Session, batch_id: int) -> list[Grade]:
    """批次全部结果行（Grade + Student），按学号排序（确定性输出）。"""
    return _grade_query(db, batch_id).order_by(Student.sid).all()


def review_rows(db: Session, batch_id: int) -> list[Grade]:
    """复核清单行（need_review 口径过滤），按学号排序。"""
    grades = batch_rows(db, batch_id)
    return [g for g in grades if need_review(g)]
