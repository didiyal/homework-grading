# -*- coding: utf-8 -*-
"""结果查看与改分端点（Step 6，FR-19/20/21）。

- GET   /api/batches/{id}/results：结果列表（FR-19）——学号/姓名/成绩/评分依据/评语/
  文档情况/异常标注/批改状态；仅基础分行带 base_only=true（前端整行高亮）；
  支持 ?status=failed 过滤（复核页数据源之一）；
- PATCH /api/grades/{grade_id}：人工改分/评语（FR-20）——**不覆盖机器分**：
  machine_score 原值不动，写 GradeRevision(old_machine_score/old_final/new_score/
  new_comment/revised_at) 留痕，更新 Grade.final_score/comment；分数 0-100 越界 400；
- GET   /api/batches/{id}/review：复核清单（FR-21）——status=failed 或
  abnormal_notes 非空的学生汇总（口径单源 = services/review）；
- GET   /api/grades/{grade_id}/submission-file：下载该生提交作业原文件
  （2026-11-19 用户反馈：复核时需对照原作业；文件 = parse_zip 解压产物
  data/uploads/{batch_id}/_extracted/ 下该生主文件）。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import Grade, GradeRevision, Submission
from app.services.review import batch_rows, parse_notes, review_reason, review_rows
from app.services.storage import resolve_data_path

router = APIRouter(prefix="/api", tags=["results"])

# 人工分合法区间（FR-20 校验口径：0-100，越界 AppError 400）
SCORE_MIN, SCORE_MAX = 0, 100


def _grade_or_404(db: Session, grade_id: int) -> Grade:
    grade = db.get(Grade, grade_id)
    if grade is None:
        raise AppError("grade_not_found", f"评分记录不存在: {grade_id}", status_code=404)
    return grade


def _grade_to_row(grade: Grade) -> dict:
    """Grade+Student → 结果行（FR-19 展示口径；abnormal_notes 解为 JSON 列表）。"""
    student = grade.student
    return {
        "grade_id": grade.id,
        "student_id": student.id,
        "sid": student.sid,
        "name": student.name,
        "final_score": grade.final_score,
        "machine_score": grade.machine_score,
        "base_only": bool(grade.base_only),
        "doc_status": grade.doc_status,
        "abnormal_notes": parse_notes(grade.abnormal_notes),
        "comment": grade.comment,
        "score_basis": grade.score_basis,
        "status": grade.status,
        "error_message": grade.error_message,
    }


@router.get("/batches/{batch_id}/results")
def list_results(
    batch_id: int,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """结果列表（FR-19）：按学号排序；?status=failed 只看失败行（复核入口）。

    仅基础分行 base_only=true —— 前端据此整行高亮（FR-19「仅得基础分的行整行高亮」）。
    """
    grades = batch_rows(db, batch_id)
    if status is not None:
        grades = [g for g in grades if g.status == status]
    return {
        "ok": True,
        "batch_id": batch_id,
        "total": len(grades),
        "results": [_grade_to_row(g) for g in grades],
    }


class GradePatchIn(BaseModel):
    """改分入参：new_score / new_comment 至少给一个（FR-20 人工分与评语均可改）。

    new_score 不用 pydantic ge/le 拦——那会返回 422；FR-20 口径要求
    越界分走 AppError 400（统一 {"ok":false,"code":...} 响应），校验在路由内做。
    """

    new_score: int | None = None
    new_comment: str | None = None


@router.patch("/grades/{grade_id}")
def patch_grade(grade_id: int, payload: GradePatchIn, db: Session = Depends(get_db)) -> dict:
    """人工改分留痕（FR-20）：

    - machine_score 永不覆盖（ER 约束「人工改分不覆盖机器分」）；
    - GradeRevision 追加一条（old_machine_score/old_final/new_score/new_comment/
      revised_at，revised_by 默认 teacher）；
    - Grade.final_score / comment 即时更新（导出与结果页取 final_score，FR-22 生效）；
    - 分数越界（pydantic ge/le 之外再显式拦 None 情形）→ AppError 400。
    """
    grade = _grade_or_404(db, grade_id)

    if payload.new_score is None and payload.new_comment is None:
        raise AppError(
            "empty_grade_patch",
            "new_score 与 new_comment 至少提供一项",
            status_code=400,
        )

    new_score = payload.new_score
    if new_score is not None and not (SCORE_MIN <= new_score <= SCORE_MAX):
        # pydantic 已拦大部分；显式兜底保证任何调用路径都有统一 400 口径
        raise AppError(
            "score_out_of_range",
            f"成绩须在 {SCORE_MIN}-{SCORE_MAX} 之间",
            status_code=400,
        )

    revision = GradeRevision(
        grade_id=grade.id,
        old_machine_score=grade.machine_score,  # 原机器分留痕可见（FR-20）
        old_final=grade.final_score,
        new_score=new_score if new_score is not None else int(grade.final_score or 0),
        new_comment=payload.new_comment if payload.new_comment is not None else grade.comment,
        revised_by="teacher",
    )
    db.add(revision)

    if new_score is not None:
        grade.final_score = new_score
    if payload.new_comment is not None:
        grade.comment = payload.new_comment
    db.commit()

    return {
        "ok": True,
        "grade_id": grade.id,
        "machine_score": grade.machine_score,
        "final_score": grade.final_score,
        "comment": grade.comment,
        "revision_id": revision.id,
    }


@router.get("/batches/{batch_id}/review")
def list_review(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """复核清单（FR-21）：status=failed 或 abnormal_notes 非空的学生汇总。

    failed 行的「失败原因」取 error_message；done 行取异常标注拼接。
    """
    grades = review_rows(db, batch_id)
    items = [
        {
            "grade_id": g.id,
            "sid": g.student.sid,
            "name": g.student.name,
            "final_score": g.final_score,
            "machine_score": g.machine_score,
            "doc_status": g.doc_status,
            "abnormal_notes": parse_notes(g.abnormal_notes),
            "review_reason": review_reason(g),
            "status": g.status,
            "error_message": g.error_message,
        }
        for g in grades
    ]
    return {
        "ok": True,
        "batch_id": batch_id,
        "total": len(items),
        "review": items,
    }


@router.get("/grades/{grade_id}/submission-file")
def download_submission(grade_id: int, db: Session = Depends(get_db)) -> FileResponse:
    """下载该生提交作业原文件（2026-11-19 用户反馈：复核时需对照原作业）。

    - grade → student → submission（每生 1 行，parse_and_persist upsert 保证）；
    - 文件 = resolve_data_path(submission.file_path)（_extracted/ 解压产物主文件）；
    - 文件名含中文（雨课堂原文件名），RFC 5987 filename* 编码（同 export.py 口径）；
    - 文件丢失（手动清理/中断）→ 404 submission_file_missing（前端提示重传材料）。
    """
    grade = _grade_or_404(db, grade_id)
    sub = (
        db.query(Submission)
        .filter(Submission.student_id == grade.student_id)
        .first()
    )
    if sub is None:
        raise AppError(
            "submission_missing",
            f"学生 {grade.student.sid} 无提交记录",
            status_code=404,
        )

    path = resolve_data_path(sub.file_path)
    if not path.is_file():
        raise AppError(
            "submission_file_missing",
            f"提交文件不存在（可能已被清理）: {sub.file_path}",
            status_code=404,
        )

    download_name = path.name
    ascii_fallback = f"submission-{grade.student.sid}{path.suffix}"
    return FileResponse(
        path,
        headers={
            # RFC 5987：filename* 编码 UTF-8 文件名；filename 给 ASCII 兜底
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_fallback}\"; "
                f"filename*=UTF-8''{quote(download_name)}"
            ),
        },
    )
