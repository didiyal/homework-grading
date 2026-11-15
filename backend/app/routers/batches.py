"""批次端点：建批次门闩（FR-04）与批次概览。

- POST /api/batches：输入 batch_id，校验 Batch 记录里三材料路径齐备
  （作业要求 / 学生提交包 / 花名册），缺哪项报哪项；齐备返回 pending 状态。
- GET /api/batches/{id}：批次概览（三材料有无、状态）。

门闩语义（FR-04）：三项材料齐备前不允许进入后续批改流程；这里只做「齐备性」
校验，真正的开批（start）在 Step 5 加契约确认门。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import Batch

router = APIRouter(prefix="/api/batches", tags=["batches"])

# 门闩检查项：Batch 字段 → 中文材料名（缺哪项报哪项）
_GATE_ITEMS: list[tuple[str, str]] = [
    ("assignment_file_path", "作业要求"),
    ("submissions_zip_path", "学生提交包"),
    ("roster_path", "花名册"),
]


class CreateBatchIn(BaseModel):
    """建批次入参：三材料已上传后的批次 id。"""

    batch_id: int


@router.post("")
def create_batch(payload: CreateBatchIn, db: Session = Depends(get_db)) -> dict:
    """建批次门闩：三材料齐备才放行（FR-04）。"""
    batch = db.get(Batch, payload.batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {payload.batch_id}", status_code=404)

    missing = [label for field, label in _GATE_ITEMS if not getattr(batch, field)]
    if missing:
        raise AppError(
            "materials_missing",
            f"缺少材料: {'、'.join(missing)}",
            status_code=400,
        )

    # 齐备即确认批次处于可批改初始态（保持 pending，start 在 Step 5）
    return {"ok": True, "batch_id": batch.id, "status": batch.status or "pending"}


@router.get("/{batch_id}")
def get_batch(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """批次概览：三材料有无 + 状态（前端上传页据此置灰「开始批改」）。"""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    return {
        "ok": True,
        "batch_id": batch.id,
        "name": batch.name,
        "status": batch.status,
        "materials": {
            "assignment": bool(batch.assignment_file_path),
            "submissions": bool(batch.submissions_zip_path),
            "roster": bool(batch.roster_path),
        },
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
    }
