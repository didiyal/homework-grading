"""批次端点：建批次门闩（FR-04）、解析入库、发起批改与进度轮询（FR-11/12/13）。

- POST /api/batches：输入 batch_id，校验 Batch 记录里三材料路径齐备
  （作业要求 / 学生提交包 / 花名册），缺哪项报哪项；齐备返回 pending 状态。
- POST /api/batches/{id}/parse：先解析提交包入库（Student/Submission），
  供对账联动与预览；start 的固定计划内会幂等重解析，未预 parse 也能直接 start
  （设计取舍注明：独立端点 = 老师在契约配置前就能看到名单/对账）。
- POST /api/batches/{id}/start：发起后台批改（契约未确认 403；已在跑 409）。
- GET  /api/batches/{id}/progress：进度轮询 {status, done, total, current_sid, failures}。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.engine.planner.fixed import parse_and_persist
from app.errors import AppError
from app.models import Batch
from app.services.grading_runner import read_progress, start_batch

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


def _get_batch_or_404(db: Session, batch_id: int) -> Batch:
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)
    return batch


@router.post("")
def create_batch(payload: CreateBatchIn, db: Session = Depends(get_db)) -> dict:
    """建批次门闩：三材料齐备才放行（FR-04）。"""
    batch = _get_batch_or_404(db, payload.batch_id)

    missing = [label for field, label in _GATE_ITEMS if not getattr(batch, field)]
    if missing:
        raise AppError(
            "materials_missing",
            f"缺少材料: {'、'.join(missing)}",
            status_code=400,
        )

    # 齐备即确认批次处于可批改初始态（保持 pending，start 在下面 start 端点）
    return {"ok": True, "batch_id": batch.id, "status": batch.status or "pending"}


@router.get("/{batch_id}")
def get_batch(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """批次概览：三材料有无 + 状态（前端上传页据此置灰「开始批改」）。"""
    batch = _get_batch_or_404(db, batch_id)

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


@router.post("/{batch_id}/parse")
def parse_batch(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """解析提交包入库（start 前置，可与 start 解耦使用）：Student/Submission 幂等 upsert。

    - 提交包缺失 400；解析结果计入 {parsed, students, skipped, records_names}；
    - 名单外/无法识别（sid=''）的记录不入库，计 skipped（FR-07 口径见 planner 注释）；
    - 与固定计划共用 parse_and_persist：未走此端点直接 start 也能自动解析（幂等）。
    """
    batch = _get_batch_or_404(db, batch_id)
    if not batch.submissions_zip_path:
        raise AppError("materials_missing", "批次缺少学生提交包，无法解析", status_code=400)

    result = parse_and_persist(batch, db)
    return {
        "ok": True,
        "batch_id": batch_id,
        "parsed": result["parsed"],
        "students": result["students"],
        "skipped": result["skipped"],
        "records": sorted(result["records"].keys()),
    }


@router.post("/{batch_id}/start")
def start_batch_route(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """发起批改（FR-09 契约门 + FR-11）：契约未确认 403；已 running 409；其余触发后台线程。

    线程内用独立 Session 跑固定计划（grading_runner.start_batch），本请求立即返回
    running，前端随后轮询 progress（FR-11，2s 间隔）。
    """
    _get_batch_or_404(db, batch_id)
    result = start_batch(batch_id, db)
    return {"ok": True, **result}


@router.get("/{batch_id}/progress")
def batch_progress(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """进度轮询（FR-11/12/13）：状态机 + 计数 + 当前学号 + 失败清单。"""
    _get_batch_or_404(db, batch_id)
    data = read_progress(db, batch_id)
    return {"ok": True, **data}
