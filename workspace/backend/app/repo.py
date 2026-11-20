"""取或 404 单源（architecture.md §5.2「repo 层」）。

原状：同一个「db.get(X, id) → None 则 404」在 batches/contracts 两个 router 各写
一份，uploads/export 内联手写同款，results 的 Grade 版单处，roster 的 Roster 版
内联——七处八份。

约束：本模块**只做「取或 404」**，不做业务规则（running 禁删、契约确认门、
建批次这类状态机一律留在 router/service）。404 的 code 与文案与原各处逐字一致，
错误响应体不变（纯重构，行为零变更）。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Batch, Grade, Roster


def get_batch_or_404(db: Session, batch_id: int) -> Batch:
    """按 id 取批次；不存在抛 404 batch_not_found。"""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)
    return batch


def get_grade_or_404(db: Session, grade_id: int) -> Grade:
    """按 id 取评分记录；不存在抛 404 grade_not_found。"""
    grade = db.get(Grade, grade_id)
    if grade is None:
        raise AppError("grade_not_found", f"评分记录不存在: {grade_id}", status_code=404)
    return grade


def get_roster_or_404(db: Session, roster_id: int) -> Roster:
    """按 id 取花名册；不存在抛 404 roster_not_found。"""
    roster = db.get(Roster, roster_id)
    if roster is None:
        raise AppError("roster_not_found", f"花名册不存在: {roster_id}", status_code=404)
    return roster
