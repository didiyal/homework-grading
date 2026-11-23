"""花名册端点（FR-05/06/07）：名单预览 + 对账查询。

两个 GET 均严格只读（P-021：GET 不得有写副作用，避免与批改线程并发写
同一批次触发唯一键冲突）：
- GET /api/rosters/{roster_id}：名单预览——总数 + 学号/姓名列表（FR-05）；
  名单落库统一由写路径（POST parse / 批改计划的对账持久化）完成；
- GET /api/batches/{batch_id}/reconciliation：纯读对账，返回
  present / missing / extra 三分组（FR-06/07），不写 Student.status。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.engine.tools.roster import parse_roster
from app.repo import get_roster_or_404
from app.services.reconciliation import compute_reconciliation
from app.services.storage import resolve_data_path

router = APIRouter(prefix="/api", tags=["roster"])


@router.get("/rosters/{roster_id}")
def get_roster(roster_id: int, db: Session = Depends(get_db)) -> dict:
    """名单预览（FR-05）：total + students 列表（学号/姓名，花名册行序）。

    纯读：RosterStudent 的落库由 persist_reconciliation（parse / 批改计划）承接，
    本端点不写任何数据库行（P0-2：下游无「必须预览即落库」的读依赖）。
    """
    roster = get_roster_or_404(db, roster_id)

    # 解析 xlsx（缺列/空表抛 FR-03 口径的 400）
    rows = parse_roster(resolve_data_path(roster.file_path))

    return {
        "ok": True,
        "roster_id": roster.id,
        "batch_id": roster.batch_id,
        "total": len(rows),
        "students": rows,
    }


@router.get("/batches/{batch_id}/reconciliation")
def get_reconciliation(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """只读对账：返回三分组（FR-06/07），不写 Student.status（P-021）。"""
    result = compute_reconciliation(db, batch_id)
    return {"ok": True, **result}
