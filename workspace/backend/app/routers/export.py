# -*- coding: utf-8 -*-
"""导出与统计端点（Step 7，FR-22/23）。

- GET /api/batches/{id}/export.xlsx：调 build_excel 生成三 Sheet 成绩簿，
  FileResponse 流式下载（中文文件名按 RFC 5987 URL 编码，兼容浏览器下载）；
- GET /api/batches/{id}/stats：调 build_stats 返回统计 JSON（并写 BatchStat.snapshot）。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.engine.tools.build_excel import build_excel
from app.engine.tools.stats_report import build_stats
from app.errors import AppError
from app.models import Batch

router = APIRouter(prefix="/api/batches", tags=["export"])


@router.get("/{batch_id}/export.xlsx")
def export_xlsx(batch_id: int, db: Session = Depends(get_db)) -> FileResponse:
    """一键导出 Excel（FR-22）：三 Sheet（批改明细/缺交名单/复核清单），
    含老师的人工改分（成绩列取 final_score）。

    文件名中文 → filename*（RFC 5987）URL 编码；filename 兜底 ASCII 名防旧客户端乱码。
    """
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    path = build_excel(batch_id, db)
    download_name = path.name
    ascii_fallback = f"grading-{batch_id}.xlsx"
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            # RFC 5987：filename* 编码 UTF-8 文件名；filename 给 ASCII 兜底
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_fallback}\"; "
                f"filename*=UTF-8''{quote(download_name)}"
            ),
        },
    )


@router.get("/{batch_id}/stats")
def get_stats(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """统计报表（FR-23）：提交/缺交、最高/最低/均分、分段分布、异常计数、待复核数。"""
    stats = build_stats(batch_id, db)
    return {"ok": True, **stats}
