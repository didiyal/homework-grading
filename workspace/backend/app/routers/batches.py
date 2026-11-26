"""批次端点：建批次门闩（FR-04）、解析入库、发起批改与进度轮询（FR-11/12/13）。

- POST /api/batches：输入 batch_id，校验 Batch 记录里三材料路径齐备
  （作业要求 / 学生提交包 / 花名册），缺哪项报哪项；齐备返回 pending 状态。
- GET  /api/batches：批次列表（页 0 数据源，created_at 倒序 + 每批学生数聚合）。
- PATCH /api/batches/{id}：批次重命名（任意状态可改，改名无害）。
- DELETE /api/batches/{id}：删除批次（running 禁删；ORM 级联清子表 + 磁盘文件清理）。
- POST /api/batches/{id}/parse：先解析提交包入库（Student/Submission），
  供对账联动与预览；start 的固定计划内会幂等重解析，未预 parse 也能直接 start
  （设计取舍注明：独立端点 = 老师在契约配置前就能看到名单/对账）。
- POST /api/batches/{id}/start：发起后台批改（契约未确认 403；已在跑 409）。
- GET  /api/batches/{id}/progress：进度轮询
  {status, done, total, current_sid, failures, error}（error = 批次级失败原因）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.constants import BatchStatus
from app.db import get_db
from app.engine.planner.fixed import parse_and_persist
from app.errors import AppError
from app.models import Batch, Student
from app.repo import get_batch_or_404
from app.services.grading_runner import read_progress, start_batch
from app.services.storage import delete_batch_files, resolve_data_path

router = APIRouter(prefix="/api/batches", tags=["batches"])

# 作业要求 DOCX 文本预览上限：防止异常文档占满内存或撑爆响应。
_MAX_ASSIGNMENT_PARAGRAPHS = 500
_MAX_ASSIGNMENT_CHARS = 50000

# 门闩检查项：Batch 字段 → 中文材料名（缺哪项报哪项）
_GATE_ITEMS: list[tuple[str, str]] = [
    ("assignment_file_path", "作业要求"),
    ("submissions_zip_path", "学生提交包"),
    ("roster_path", "花名册"),
]

# 列表端点 ?status= 的合法取值（与 Batch.status 状态机一致，单源见 constants）
_VALID_STATUSES = BatchStatus.ALL


class CreateBatchIn(BaseModel):
    """建批次入参：三材料已上传后的批次 id。"""

    batch_id: int


class RenameBatchIn(BaseModel):
    """重命名入参：name 必填字符串；strip/空串/长度校验在路由层显式做，
    保证空串返回 400 invalid_batch_name（而非 pydantic 默认 422）。"""

    name: str


def _materials_dict(batch: Batch) -> dict:
    """三材料有无投影（列表行与详情共用，同 GET /{id} 口径）。"""
    return {
        "assignment": bool(batch.assignment_file_path),
        "submissions": bool(batch.submissions_zip_path),
        "roster": bool(batch.roster_path),
    }


@router.post("")
def create_batch(payload: CreateBatchIn, db: Session = Depends(get_db)) -> dict:
    """建批次门闩：三材料齐备才放行（FR-04）。"""
    batch = get_batch_or_404(db, payload.batch_id)

    missing = [label for field, label in _GATE_ITEMS if not getattr(batch, field)]
    if missing:
        raise AppError(
            "materials_missing",
            f"缺少材料: {'、'.join(missing)}",
            status_code=400,
        )

    # 齐备即确认批次处于可批改初始态（保持 pending，start 在下面 start 端点）
    return {"ok": True, "batch_id": batch.id, "status": batch.status or "pending"}


@router.get("")
def list_batches(status: str | None = None, db: Session = Depends(get_db)) -> dict:
    """批次列表（页 0 数据源）：created_at 倒序（新批次在前）+ 可选状态过滤。

    - 每行含 materials 三材料 bool（同 GET /{id} 口径）与 students_count；
    - students_count 用一次 group by 聚合取全量（禁止循环 N+1）；
    - 非法 status 值 → 400 invalid_status（防止静默空结果让前端误判「没有批次」）。
    """
    if status is not None and status not in _VALID_STATUSES:
        raise AppError(
            "invalid_status",
            f"非法状态过滤值: {status}，可选 {'/'.join(_VALID_STATUSES)}",
            status_code=400,
        )

    query = db.query(Batch)
    if status is not None:
        query = query.filter(Batch.status == status)
    batches = query.order_by(Batch.created_at.desc(), Batch.id.desc()).all()

    # 一次聚合查询拿各批次学生数（batch_id → count），避免逐批 N+1
    counts = dict(
        db.query(Student.batch_id, func.count(Student.id))
        .group_by(Student.batch_id)
        .all()
    )

    return {
        "ok": True,
        "batches": [
            {
                "batch_id": b.id,
                "name": b.name,
                "status": b.status,
                "materials": _materials_dict(b),
                "students_count": counts.get(b.id, 0),
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in batches
        ],
    }


@router.get("/{batch_id}")
def get_batch(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """批次概览：三材料有无 + 状态（前端上传页据此置灰「开始批改」）。"""
    batch = get_batch_or_404(db, batch_id)

    return {
        "ok": True,
        "batch_id": batch.id,
        "name": batch.name,
        "status": batch.status,
        "source": batch.source,
        "yuketang_classroom_id": batch.yuketang_classroom_id,
        "yuketang_exam_id": batch.yuketang_exam_id,
        "materials": _materials_dict(batch),
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
    }


@router.get("/{batch_id}/assignment-content")
def get_assignment_content(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """读取批次作业要求 DOCX 的纯文本段落（契约页「打开试卷」只读预览）。

    手动批次与雨课堂导入批次共用此端点；无材料记录或磁盘文件均返回 404。
    非空段落最多 500 段、合计最多 50000 字，超出时截断并置 truncated=true。
    """
    from docx import Document

    batch = get_batch_or_404(db, batch_id)
    if not batch.assignment_file_path:
        raise AppError("assignment_not_found", "该批次无作业要求材料", status_code=404)

    path = resolve_data_path(batch.assignment_file_path)
    if not path.is_file():
        raise AppError("assignment_not_found", "该批次无作业要求材料", status_code=404)
    if path.suffix.lower() != ".docx":
        raise AppError(
            "assignment_preview_unsupported",
            "当前仅支持预览 DOCX 格式的作业要求",
            status_code=415,
        )

    try:
        document = Document(path)
    except Exception as exc:  # noqa: BLE001  损坏/非标准 DOCX 统一转成可读业务错误
        raise AppError(
            "assignment_content_invalid",
            "作业要求 DOCX 无法解析，请重新上传有效文件",
            status_code=422,
        ) from exc

    paragraphs: list[str] = []
    total_chars = 0
    truncated = False
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        if len(paragraphs) >= _MAX_ASSIGNMENT_PARAGRAPHS or total_chars >= _MAX_ASSIGNMENT_CHARS:
            truncated = True
            break
        remaining = _MAX_ASSIGNMENT_CHARS - total_chars
        if len(text) > remaining:
            paragraphs.append(text[:remaining])
            truncated = True
            break
        paragraphs.append(text)
        total_chars += len(text)

    return {"ok": True, "paragraphs": paragraphs, "truncated": truncated}


@router.patch("/{batch_id}")
def rename_batch(batch_id: int, payload: RenameBatchIn, db: Session = Depends(get_db)) -> dict:
    """批次重命名（页 0 操作列）：任意状态可改名——改名不影响任何批改状态与数据。"""
    batch = get_batch_or_404(db, batch_id)

    name = payload.name.strip()
    # 显式空串/超长检查返回 400 invalid_batch_name（pydantic 层不拦，见 RenameBatchIn 注释）
    if not name or len(name) > 128:
        raise AppError(
            "invalid_batch_name",
            "批次名需为 1~128 个字符（strip 后非空）",
            status_code=400,
        )

    batch.name = name
    db.commit()
    return {"ok": True, "batch_id": batch.id, "name": batch.name}


@router.delete("/{batch_id}")
def delete_batch(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """删除批次（页 0 操作列）：running 禁删（批改中删了线程还在写库）；其余状态放行。

    删除语义：
    - 子表靠 DB 级 ondelete=CASCADE 跟删（models.py 十表 FK 全带 ondelete；
      Student/Submission/Grade/GradeRevision/ScoringContract/Roster/RosterStudent/
      BatchStat 级联，llm_calls SET NULL 留痕）；测试用 SQLite 需 conftest 打开
      PRAGMA foreign_keys 才与生产 InnoDB 行为一致（见 tests/conftest.py）；
    - 磁盘文件（uploads/{batch_id}/ 含 _extracted、outputs/{batch_id}/ 导出件）
      由 delete_batch_files 统一清理，目录不存在静默跳过。
    """
    batch = get_batch_or_404(db, batch_id)

    if batch.status == BatchStatus.RUNNING:
        raise AppError(
            "batch_already_running",
            f"批次 {batch_id} 正在批改中，禁止删除",
            status_code=409,
        )

    db.delete(batch)  # 级联删子表（DB 层 ondelete=CASCADE）
    db.commit()

    # DB 记录提交后再清磁盘：文件清理失败不回滚已删记录（磁盘清理幂等可重试）
    delete_batch_files(batch_id)

    return {"ok": True, "deleted_batch_id": batch_id}


@router.post("/{batch_id}/parse")
def parse_batch(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """解析提交包入库（start 前置，可与 start 解耦使用）：Student/Submission 幂等 upsert。

    - 提交包缺失 400；解析结果计入 {parsed, students, skipped, records_names}；
    - 名单外/无法识别（sid=''）的记录不入库，计 skipped（FR-07 口径见 planner 注释）；
    - 与固定计划共用 parse_and_persist：未走此端点直接 start 也能自动解析（幂等）。
    """
    batch = get_batch_or_404(db, batch_id)
    # 状态门优先于材料门（避免 running 时误报材料缺失）：本卡让 parse 前清空
    # uploads/{bid}/_extracted/ 重建，批改线程正在读取其中的解压产物；running 时
    # 再触发 parse 会删掉这些文件（单生解析/读图路径中断），故与材料删除端点
    # 同口径拒绝（409 batch_already_running）。
    if batch.status == BatchStatus.RUNNING:
        raise AppError(
            "batch_already_running",
            f"批次 {batch_id} 正在批改中，禁止重新解析",
            status_code=409,
        )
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
    get_batch_or_404(db, batch_id)
    result = start_batch(batch_id, db)
    return {"ok": True, **result}


@router.get("/{batch_id}/progress")
def batch_progress(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """进度轮询（FR-11/12/13）：状态机 + 计数 + 当前学号 + 失败清单 + 批次级失败原因。"""
    get_batch_or_404(db, batch_id)
    data = read_progress(db, batch_id)
    return {"ok": True, **data}
