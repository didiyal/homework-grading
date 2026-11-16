"""花名册端点（FR-05/06/07）：名单预览 + 对账查询。

- GET /api/rosters/{roster_id}：名单预览——总数 + 学号/姓名列表（FR-05）；
  首次预览时顺带把名单落 RosterStudent（预览即可当对账数据源，幂等）；
- GET /api/batches/{batch_id}/reconciliation：触发对账并返回
  present / missing / extra 三分组（FR-06/07），结果写回 Student.status。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.engine.tools.roster import parse_roster
from app.errors import AppError
from app.models import Roster, RosterStudent
from app.services.reconciliation import reconcile
from app.services.storage import resolve_data_path

router = APIRouter(prefix="/api", tags=["roster"])


@router.get("/rosters/{roster_id}")
def get_roster(roster_id: int, db: Session = Depends(get_db)) -> dict:
    """名单预览（FR-05）：total + students 列表（学号/姓名，花名册行序）。"""
    roster = db.get(Roster, roster_id)
    if roster is None:
        raise AppError("roster_not_found", f"花名册不存在: {roster_id}", status_code=404)

    # 解析 xlsx（缺列/空表抛 FR-03 口径的 400）
    rows = parse_roster(resolve_data_path(roster.file_path))

    # 幂等落 RosterStudent：预览即固化名单（重传名册会新建 Roster 记录，互不影响）
    for row in rows:
        rs = (
            db.query(RosterStudent)
            .filter(RosterStudent.roster_id == roster.id, RosterStudent.sid == row["sid"])
            .first()
        )
        if rs is None:
            db.add(RosterStudent(roster_id=roster.id, sid=row["sid"], name=row["name"]))
        else:
            rs.name = row["name"]
    db.commit()

    return {
        "ok": True,
        "roster_id": roster.id,
        "batch_id": roster.batch_id,
        "total": len(rows),
        "students": rows,
    }


@router.get("/batches/{batch_id}/reconciliation")
def get_reconciliation(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """触发对账并返回三分组（FR-06/07）；结果同步写回 Student.status。"""
    result = reconcile(db, batch_id)
    return {"ok": True, **result}
