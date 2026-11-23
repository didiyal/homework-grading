# -*- coding: utf-8 -*-
"""批改运行器（Step 5，architecture §3.6 并发模型）。

- start_batch：批次级门闩（契约确认门 403 / 已在跑 409 / 材料齐备）→ status=running
  → threading.Thread(daemon=True) 后台执行 run_batch_plan；
- 线程内独立 Session（不复用请求会话；每生 commit 即时可见，FR-11 轮询数据源）；
- 批次状态机：pending → running → done / interrupted / failed（FR-13 中断语义）；
- 恢复：服务重启（main.py startup）把所有 status=running 的批次标 interrupted——
  线程随进程终止，库里的 running 是「死亡运行态」，重启即失联（可重新发起）。
"""
from __future__ import annotations

import logging
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.constants import BatchStatus
from app.db import SessionLocal
from app.engine.planner.fixed import (
    PlanServices,
    _load_progress,
    error_text,
    mark_batch_failed,
    run_batch_plan,
)
from app.errors import AppError
from app.models import Batch, Student
from app.repo import get_batch_or_404

logger = logging.getLogger("grading.runner")

# 可发起批改的状态（FR-13：interrupted 批次可重新发起；2026-11-19 done 加入——
# 用户拍板重批语义：解析修复/契约调整后全量重跑。run_batch_plan 入口先清本批
# 旧 Grade 再全量重批（幂等），重批安全；改分留痕 GradeRevision 随 Grade 级联清空，
# 重批会覆盖人工分——前端按钮以 Modal.confirm 明确提示）。
# P-021 补充：failed 也加入（失败批次与中断批次同语义：可重新发起，
# run_batch_plan 会重置进度与旧 Grade；只有 running 仍是 409 门闩）。
STARTABLE = BatchStatus.STARTABLE

# 进程内运行中的批次（batch_id → Thread）：防同进程双开；重启后自然清空
_ACTIVE: dict[int, threading.Thread] = {}
_LOCK = threading.Lock()


def _thread_target(batch_id: int, session_factory: sessionmaker, services: PlanServices | None) -> None:
    """线程体：独立 Session 跑完整固定计划，异常兜底把批次标 failed。"""
    db = session_factory()
    try:
        run_batch_plan(batch_id, db, services)
    except Exception as exc:  # noqa: BLE001  批次级失败（parse/契约/DB 等整批性错误）
        try:
            db.rollback()
            mark_batch_failed(db, batch_id, error_text(exc))
        except Exception:  # noqa: BLE001  兜底失败只打日志（库不可达时无可写）
            logger.exception("批次 %s 失败状态写库失败", batch_id)
        logger.exception("批次 %s 批改线程异常终止", batch_id)
    finally:
        db.close()
        with _LOCK:
            _ACTIVE.pop(batch_id, None)


def start_batch(
    batch_id: int,
    db: Session,
    services: PlanServices | None = None,
    session_factory: sessionmaker | None = None,
) -> dict:
    """发起批改（POST /api/batches/{id}/start 的实现，FR-11 门闩 + FR-09 契约门）。

    门闩次序：批次存在 → 契约 confirmed_by_teacher（未确认 403）→ 三材料齐备
    → status 可发起（pending/interrupted/done/failed；running 409）→ 置 running 后启线程。

    失败批次与中断批次同语义：可重新发起，run_batch_plan 会重置进度与旧 Grade。

    - services：计划依赖（测试注入 stub；None = 真实现）；
    - session_factory：线程会话工厂（测试注入与夹具同库的 sessionmaker；
      None = 生产 SessionLocal）。
    """
    batch = get_batch_or_404(db, batch_id)

    from app.models import ScoringContract

    contract = db.query(ScoringContract).filter(ScoringContract.batch_id == batch_id).first()
    if contract is None or not contract.confirmed_by_teacher:
        raise AppError(
            "contract_not_confirmed",
            "评分契约未经老师二次确认，不能开始批改",
            status_code=403,
        )

    missing = [
        label
        for field, label in (
            ("assignment_file_path", "作业要求"),
            ("submissions_zip_path", "学生提交包"),
            ("roster_path", "花名册"),
        )
        if not getattr(batch, field)
    ]
    if missing:
        raise AppError("materials_missing", f"缺少材料: {'、'.join(missing)}", status_code=400)

    if batch.status not in STARTABLE:
        raise AppError(
            "batch_already_running"
            if batch.status == BatchStatus.RUNNING
            else "batch_not_startable",
            f"批次当前状态为 {batch.status}，不能发起批改",
            status_code=409,
        )

    with _LOCK:
        if batch_id in _ACTIVE and _ACTIVE[batch_id].is_alive():
            raise AppError("batch_already_running", "批次已在批改中", status_code=409)

    factory = session_factory or SessionLocal

    # 先置 running 再启线程：启动前可见（restart 恢复语义也依赖库内状态）
    batch.status = BatchStatus.RUNNING
    db.commit()

    thread = threading.Thread(
        target=_thread_target,
        args=(batch_id, factory, services),
        name=f"grading-batch-{batch_id}",
        daemon=True,  # 主进程退出即终止：重启后 running 批次标 interrupted（FR-13）
    )
    with _LOCK:
        _ACTIVE[batch_id] = thread
    thread.start()

    return {"batch_id": batch_id, "status": batch.status}


def read_progress(db: Session, batch_id: int) -> dict:
    """进度读取（GET /{id}/progress 的数据组装，FR-11/12/13）。

    返回 {status, done, total, current_sid, failures, error}；BatchStat.snapshot
    缺行时按 total=students 数兜底（未开批也能给出轮询结构）。error 为批次级
    失败原因（mark_batch_failed 写入 snapshot['error']），无记录时为 None；
    start 重置快照时自然清空，无需额外处理。

    done 态兜底（2026-11-19，P-007）：批改完成后 stats_report 用统计快照**覆盖**
    BatchStat 同一行（1 批次 1 份最新快照设计），进度字段 done/total 随之归零——
    老师回看已完成批次时进度页显示「0/0」且已批名单为空。兜底：done 态且无进度
    计数时，total 取该批 Student 数、done 取「done+failed 之外的已完成评分数」
    （即 total - missing；failures 由前端单独渲染）。
    """
    batch = get_batch_or_404(db, batch_id)

    progress = _load_progress(db, batch_id)
    student_count = len(
        db.execute(select(Student.id).where(Student.batch_id == batch_id)).all()
    )
    if progress["total"] == 0 and batch.status in (
        BatchStatus.PENDING,
        BatchStatus.INTERRUPTED,
        BatchStatus.DONE,
    ):
        progress["total"] = student_count
    if batch.status == BatchStatus.DONE and not progress.get("done"):
        # 统计快照覆盖后的 done 回填：有 Submission 的学生即已批（失败行也在内，
        # 前端按 failures 明细拆分展示）。回看语义 = 整批已完成。
        progress["done"] = student_count

    return {
        "status": batch.status,
        "done": int(progress.get("done") or 0),
        "total": int(progress.get("total") or 0),
        "current_sid": progress.get("current_sid"),
        "failures": list(progress.get("failures") or []),
        "error": progress.get("error"),
    }


def recover_interrupted(session_factory: sessionmaker | None = None) -> list[int]:
    """服务重启恢复（FR-13）：所有 status=running 的批次标 interrupted。

    调用时机：main.py startup。daemon 线程随旧进程死亡，库内 running 即失联态；
    标 interrupted 后批次可重新发起（start_batch 的 STARTABLE 放行）。
    返回被恢复的批次 id 列表（测试断言用）。
    """
    factory = session_factory or SessionLocal
    db = factory()
    try:
        running = db.query(Batch).filter(Batch.status == BatchStatus.RUNNING).all()
        ids = []
        for batch in running:
            batch.status = BatchStatus.INTERRUPTED
            ids.append(batch.id)
        db.commit()
        if ids:
            logger.warning("服务重启恢复：%d 个 running 批次标 interrupted %s", len(ids), ids)
        return ids
    finally:
        db.close()
