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

import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.constants import SCORE_MAX, SCORE_MIN
from app.db import get_db
from app.engine.tools.parse_zip import DEFAULT_ID_RE, build_record
from app.errors import AppError
from app.models import Grade, GradeRevision, Submission
from app.repo import get_grade_or_404
from app.services.file_response import attachment_response
from app.services.review import batch_rows, parse_notes, review_reason, review_rows
from app.services.storage import resolve_data_path

router = APIRouter(prefix="/api", tags=["results"])

# ---------- P-022：作业预览（只读复核）----------
# 预览正文响应上限：超过只截响应，text_len 仍给全文真实长度（前端提示下载原文件）
_PREVIEW_TEXT_MAX = 60000
# 允许列举/提供的内嵌图扩展名（parse 阶段 _extract_docx_media 落盘产物）
_PREVIEW_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
# 媒体端点 Content-Type（不用 mimetypes：Windows 下会读注册表，结果不稳定）
_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".webp": "image/webp",
}


def _submission_or_404(db: Session, grade: Grade) -> Submission:
    """grade → student → submission（每生 1 行，parse_and_persist upsert 保证）。"""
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
    return sub


def _submission_file_or_404(sub: Submission) -> Path:
    """提交主文件绝对路径；文件丢失（手动清理/中断）→ 404 submission_file_missing。"""
    path = resolve_data_path(sub.file_path)
    if not path.is_file():
        raise AppError(
            "submission_file_missing",
            f"提交文件不存在（可能已被清理）: {sub.file_path}",
            status_code=404,
        )
    return path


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
    grade = get_grade_or_404(db, grade_id)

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
    grade = get_grade_or_404(db, grade_id)
    sub = _submission_or_404(db, grade)
    path = _submission_file_or_404(sub)

    ascii_fallback = f"submission-{grade.student.sid}{path.suffix}"
    return attachment_response(path, ascii_fallback=ascii_fallback)


@router.get("/grades/{grade_id}/preview")
def preview_submission(grade_id: int, db: Session = Depends(get_db)) -> dict:
    """作业预览（P-022）：模型实际看到的内容 = 同一解析管线重放的全文 + 内嵌图。

    - 只读：不写库、不写 data/uploads/{batch}/_extracted/（D-2026-11-23-26）；
    - 重放方式：把主文件 copy 到 tempfile 目录后 build_record(原 basename, 临时路径,
      DEFAULT_ID_RE)——build_record 的内嵌图落盘目录 = dirname(path)，因此只落在
      临时目录，`finally` 整目录删除，绝不污染批次 _extracted；
    - text 上限 60000 字符（超出 truncated=true，text_len 仍给全文真实长度）；
    - images 只列举批次 _extracted 下 parse 阶段已落盘的 `<主文件 stem>-media-*`，
      不创建任何文件；url 指向本文件的媒体端点；
    - 404 语义沿用下载端点：submission_missing / submission_file_missing。
    """
    grade = get_grade_or_404(db, grade_id)
    sub = _submission_or_404(db, grade)
    path = _submission_file_or_404(sub)

    original_name = path.name
    tmp_dir = tempfile.mkdtemp(prefix="grade-preview-")
    try:
        tmp_path = Path(tmp_dir) / original_name
        shutil.copy2(path, tmp_path)
        rec = build_record(original_name, str(tmp_path), re.compile(DEFAULT_ID_RE))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    full_text = rec.text or ""
    text_len = len(full_text)
    truncated = text_len > _PREVIEW_TEXT_MAX
    text = full_text[:_PREVIEW_TEXT_MAX] if truncated else full_text

    # 内嵌图只列举既有落盘产物（parse 阶段写入），本端点不创建任何文件
    stem = Path(sub.file_path).stem
    prefix = f"{stem}-media-"
    images: list[dict] = []
    extracted_dir = path.parent
    if extracted_dir.is_dir():
        for entry in sorted(extracted_dir.iterdir(), key=lambda p: p.name):
            if (
                entry.is_file()
                and entry.name.startswith(prefix)
                and entry.suffix.lower() in _PREVIEW_IMAGE_EXTS
            ):
                images.append(
                    {
                        "name": entry.name,
                        "url": f"/api/grades/{grade.id}/media/{quote(entry.name, safe='')}",
                    }
                )

    return {
        "ok": True,
        "grade_id": grade.id,
        "sid": grade.student.sid,
        "name": grade.student.name,
        "file_name": original_name,
        "ext": sub.ext or path.suffix.lower(),
        "text": text,
        "text_len": text_len,
        "truncated": truncated,
        "parse_note": rec.parse_note or None,
        "doc_status": grade.doc_status,
        "images": images,
    }


# filename 用 path 转换器：让 `%2e%2e%2f` 解码后的 `../` 进入本端点显式拒绝（400），
# 而不是落到 SPA 回落（默认 {filename} 不匹配含 / 的路径）。
@router.get("/grades/{grade_id}/media/{filename:path}")
def get_grade_media(
    grade_id: int, filename: str, db: Session = Depends(get_db)
) -> FileResponse:
    """预览内嵌图（P-022，只读）：按后缀给 media_type，浏览器内联显示。

    - 合法名 = `<该生提交主文件 stem>-media-<任意段>.<图片后缀>`（stem 用 re.escape
      拼正则：文件名可能含中文/#/@/-；<任意段>与预览 images 列举口径一致）；
    - resolve() 后必须仍在提交所属 _extracted 目录内（防 ../ 穿越）；
    - 不合法名 → 400 invalid_media_name；文件不存在 → 404 media_not_found。
    """
    grade = get_grade_or_404(db, grade_id)
    sub = _submission_or_404(db, grade)

    # 路径分隔符/穿越标记先显式拒绝（路由通常已挡 /，%2e%2e%2f 解码后仍要兜底）
    if "/" in filename or "\\" in filename or ".." in filename:
        raise AppError(
            "invalid_media_name",
            f"非法媒体文件名: {filename}",
            status_code=400,
        )

    stem = Path(sub.file_path).stem
    pattern = re.compile(
        rf"^{re.escape(stem)}-media-[^/\\]+\.(?:png|jpg|jpeg|gif|bmp|webp)$",
        re.I,
    )
    if not pattern.match(filename):
        raise AppError(
            "invalid_media_name",
            f"非法媒体文件名: {filename}",
            status_code=400,
        )

    extracted_dir = resolve_data_path(sub.file_path).parent.resolve()
    media_path = (extracted_dir / filename).resolve()
    try:
        media_path.relative_to(extracted_dir)
    except ValueError:
        # resolve 后越出 _extracted（防御符号链接/异常路径）→ 非法名
        raise AppError(
            "invalid_media_name",
            f"非法媒体文件名: {filename}",
            status_code=400,
        ) from None

    if not media_path.is_file():
        raise AppError(
            "media_not_found",
            f"媒体文件不存在: {filename}",
            status_code=404,
        )

    media_type = _MEDIA_TYPES.get(media_path.suffix.lower(), "application/octet-stream")
    return FileResponse(
        media_path,
        media_type=media_type,
        filename=filename,
        content_disposition_type="inline",
    )
