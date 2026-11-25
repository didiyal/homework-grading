"""雨课堂端点（v0.2.0 Step 1+2，prefix=/api/yuketang）。

- 会话三件套：GET /session（状态快照，**零凭证字段回传**）/ POST /connect
  （发起扫码中转，409 冲突门）/ DELETE /session（断开清行）；
- 数据两件套：GET /classes（课程班级树）、GET /classes/{classroom_id}/exams
  （teach_log 过滤 type=5 试卷）、GET /exams/{exam_id}（详情聚合，只读 GET）；
- 错误统一走 AppError（yuketang_session_expired 401 / yuketang_not_connected 400 /
  yuketang_connecting 409 / yuketang_already_connected 409）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.integrations.yuketang import api as ykt_api
from app.integrations.yuketang import auth
from app.integrations.yuketang import importer
from app.integrations.yuketang.client import YuketangClient

router = APIRouter(prefix="/api/yuketang", tags=["yuketang"])


def _client(db: Session) -> YuketangClient:
    """构建会话客户端（无会话 → 400 yuketang_not_connected，由 client 抛出）。"""
    return YuketangClient(db)


# ======================================================================
# 会话三件套
# ======================================================================

@router.get("/session")
def get_session(db: Session = Depends(get_db)) -> dict:
    """连接状态快照：state / qr_image（connecting 时）/ connected_at / wx_user_id。

    不回传任何凭证字段（cookie 明文/密文均不出此端点，v0.2.0 architecture §5）。
    """
    snap = auth.get_state_snapshot(db)
    return {"ok": True, **snap}


@router.post("/connect")
def connect(db: Session = Depends(get_db)) -> dict:
    """发起扫码中转：起后台 daemon 线程开临时无头浏览器抓官方登录页二维码。

    冲突门：已连接 409 already_connected / connecting 中 409 connecting。
    """
    auth.start_connect(db)
    return {"ok": True, "state": "connecting"}


@router.delete("/session")
def disconnect(db: Session = Depends(get_db)) -> dict:
    """断开连接：删 yuketang_sessions 行 + 复位状态机（AC：断开清凭证）。"""
    auth.delete_session(db)
    return {"ok": True, "state": "disconnected"}


# ======================================================================
# 数据端点（已连接才可用：YuketangClient 无会话行 → 400）
# ======================================================================

@router.get("/classes")
def get_classes(db: Session = Depends(get_db)) -> dict:
    """课程班级树（courses_list，identity=1，含 classrooms）。"""
    with _client(db) as client:
        courses = ykt_api.courses_list(client)
    return {"ok": True, "courses": [c.model_dump() for c in courses]}


@router.get("/classes/{classroom_id}/exams")
def get_classroom_exams(classroom_id: int, db: Session = Depends(get_db)) -> dict:
    """考试清单（teach_log 全量后过滤 type=5 试卷；actype=100 实测返回空）。"""
    with _client(db) as client:
        activities = ykt_api.teach_log(client, classroom_id)
    papers = [a for a in activities if a.type == 5]
    return {
        "ok": True,
        "classroom_id": classroom_id,
        "exams": [
            a.model_dump(include={
                "id": True, "courseware_id": True, "title": True, "create_time": True,
                "finished": True, "unfinished": True, "total_score": True,
                "problem_count": True, "is_single_paper": True, "deadline": True,
            })
            for a in papers
        ],
    }


@router.get("/exams/{exam_id}")
def get_exam_detail(
    exam_id: int,
    classroom_id: int = Query(..., description="雨课堂 classroom_id（必填查询参数）"),
    db: Session = Depends(get_db),
) -> dict:
    """考试详情聚合（只读 GET）：subj_problem_list 题目列表 + stats 摘要。

    真数据实测（2026-11-25）：无主观题的考试（如课堂习题）雨课堂自己的
    subj_problem_list 会返回 500——**题目列表失败降级为空 + note 透出**，
    前端对无主观题禁用「批改」按钮；stats 同样降级为 error 字段。
    任何子源失败都不让详情页打不开（502 已实测踩中）。
    """
    with _client(db) as client:
        try:
            problems = ykt_api.subj_problem_list(client, classroom_id, exam_id)
            problems_note = ""
        except AppError as exc:
            problems, problems_note = [], f"题目列表不可用（{exc.code}）——该考试可能无主观题"
        stats: dict[str, dict] = {}
        for name, fn in (("stats_basic", ykt_api.stats_basic), ("stats_user", ykt_api.stats_user)):
            try:
                stats[name] = fn(client, classroom_id, exam_id)
            except AppError as exc:
                stats[name] = {"error": exc.code, "message": exc.message}
    return {
        "ok": True,
        "exam_id": exam_id,
        "classroom_id": classroom_id,
        "problems": [p.model_dump() for p in problems],
        "problems_note": problems_note,
        **stats,
    }


# ======================================================================
# 导入管线（v0.2.0 Step 4，architecture §4：后台线程三材料生成 → 复用既有 parse）
# ======================================================================

@router.post("/import")
def start_yuketang_import(body: importer.ImportRequest, db: Session = Depends(get_db)) -> dict:
    """发起雨课堂导入（POST /api/yuketang/import，body = classroom_id + exam_id）。

    门（importer.start_import 内）：会话已连（400 yuketang_not_connected）→
    防重复（409 yuketang_import_exists，failed 批次不挡重试）→ 进程内导入线程
    存活（409 yuketang_import_running）。通过后建批次（running）并起后台线程，
    返回 {batch_id}；老师随后轮询进度，批次回 pending 走既有契约 → 批改流程。
    """
    result = importer.start_import(db, body.classroom_id, body.exam_id)
    return {"ok": True, **result}


@router.get("/import/{batch_id}/progress")
def yuketang_import_progress(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """导入进度轮询（GET /api/yuketang/import/{batch_id}/progress）。

    复用 GET /progress 的读法：progress snapshot + batch.status + error；
    importing 阶段回 phase/imported/total/detail，parse 完成后转既有 done/total 形态。
    """
    return {"ok": True, **importer.read_import_progress(db, batch_id)}
