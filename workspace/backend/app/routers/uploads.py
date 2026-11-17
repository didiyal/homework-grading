"""三材料上传端点（FR-01/02/03）+ 单材料删除端点。

- POST /api/uploads/assignment：作业要求，仅 .docx/.pdf/.md/.txt 单文件；
- POST /api/uploads/submissions：学生提交包，仅 .zip 单文件；
- POST /api/uploads/roster：花名册，仅 .xlsx 单文件（缺「学号/姓名」列的校验在 Step 2 解析时做）；
- 大小上限 200MB；校验失败返回明确错误（415 格式 / 413 大小）；
- DELETE /api/uploads/{batch_id}/{kind}：删除某一材料（清路径 + 删磁盘文件 +
  roster 连带走名册记录），running 批次 409 禁删（批改中删材料会崩管线），
  done/interrupted/pending/failed 可删——老师改材料后重新批改是合理路径
  （start 会全量重批）。

批次归属规则：三种材料都可选传 batch_id 挂到已建批次；不传则自动新建一个
Batch(status=pending) 作为归属。文件路径写回 Batch 的对应字段（roster 建
Roster 记录并同步写 Batch.roster_path，供门闩校验）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import Batch, Roster
from app.services.storage import delete_upload_file, save_upload

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

# 三材料的中文名（错误提示与门闩消息共用）
KIND_LABEL = {
    "assignment": "作业要求",
    "submissions": "学生提交包",
    "roster": "花名册",
}


def _get_or_create_batch(db: Session, batch_id: int | None, kind: str) -> Batch:
    """按可选 batch_id 取批次；不传则新建 pending 批次（默认名 = 材料名+日期）。"""
    if batch_id is None:
        batch = Batch(name=f"未命名批次-{KIND_LABEL[kind]}")
        db.add(batch)
        db.flush()  # 拿到自增 id，落盘目录要用
        return batch
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)
    return batch


def _upload_and_bind(
    db: Session,
    kind: str,
    file: UploadFile,
    batch_id: int | None,
) -> dict:
    """公共流程：定位批次 → 落盘 → 路径写回 → 返回统一 JSON。"""
    batch = _get_or_create_batch(db, batch_id, kind)

    # 落盘（校验失败抛 413/415，此时新批次尚未 commit，请求结束即回滚不留脏记录）
    rel_path = save_upload(batch.id, kind, file)
    size = file.size

    # 路径写回：assignment/submissions 直接进 Batch 字段；roster 建 Roster 记录并关联
    extra: dict = {}
    if kind == "assignment":
        batch.assignment_file_path = rel_path
    elif kind == "submissions":
        batch.submissions_zip_path = rel_path
    else:  # roster
        roster = Roster(batch_id=batch.id, file_path=rel_path)
        db.add(roster)
        db.flush()
        batch.roster_path = rel_path  # 同步写 Batch 字段，门闩只看 Batch
        extra["roster_id"] = roster.id  # Step 2：回传 roster_id 供预览端点用

    db.commit()
    return {"batch_id": batch.id, "file": rel_path, "size": size, **extra}


@router.post("/assignment")
def upload_assignment(
    file: UploadFile = File(...),
    batch_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """上传作业要求文件（FR-01：docx/pdf/md/txt 单文件）。"""
    return {"ok": True, **_upload_and_bind(db, "assignment", file, batch_id)}


@router.post("/submissions")
def upload_submissions(
    file: UploadFile = File(...),
    batch_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """上传学生提交压缩包（FR-02：仅 zip 单包）。"""
    return {"ok": True, **_upload_and_bind(db, "submissions", file, batch_id)}


@router.post("/roster")
def upload_roster(
    file: UploadFile = File(...),
    batch_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """上传花名册 Excel（FR-03：仅 xlsx；列校验在 Step 2 解析时做）。"""
    return {"ok": True, **_upload_and_bind(db, "roster", file, batch_id)}


@router.delete("/{batch_id}/{kind}")
def delete_material(batch_id: int, kind: str, db: Session = Depends(get_db)) -> dict:
    """删除批次某一材料（老师改材料重传的前置动作；前端上传页删除按钮调用）。

    语义：
    - assignment / submissions：清 Batch 对应路径字段 + 删磁盘文件
      （submissions 连带删 _extracted/ 解压产物，避免孤儿目录）；
    - roster：删该批次 Roster 行（RosterStudent 靠 DB 级 ondelete=CASCADE 跟删）+
      清 Batch.roster_path + 删磁盘文件；
    - 文件不存在 / 路径本来就空 → 静默跳过（幂等，重复删除仍 ok）；
    - 门闩：批次 running → 409 禁改（批改线程正在读材料，删了会崩管线）；
      done/interrupted/pending/failed 放行——改材料后重新批改是合理路径。

    注意：材料删除后 Student.status（对账结果）会过期——不在此处主动重算，
    下次 parse / reconcile（start 全量重批）自动刷新。
    """
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    if kind not in KIND_LABEL:
        raise AppError(
            "invalid_kind",
            f"未知的材料类型: {kind}，可选 assignment/submissions/roster",
            status_code=400,
        )

    if batch.status == "running":
        raise AppError(
            "batch_already_running",
            f"批次 {batch_id} 正在批改中，禁止修改材料",
            status_code=409,
        )

    if kind == "assignment":
        delete_upload_file(batch.assignment_file_path)
        batch.assignment_file_path = None
    elif kind == "submissions":
        delete_upload_file(batch.submissions_zip_path, with_extracted=True)
        batch.submissions_zip_path = None
    else:  # roster
        # 删该批次名册记录（RosterStudent 级联跟删），路径字段一并清
        for roster in db.query(Roster).filter(Roster.batch_id == batch_id).all():
            db.delete(roster)
        delete_upload_file(batch.roster_path)
        batch.roster_path = None

    db.commit()
    return {"ok": True, "batch_id": batch_id, "kind": kind, "removed": True}
