"""雨课堂端点（v0.2.0 Step 1+2，prefix=/api/yuketang）。

- 会话三件套：GET /session（状态快照，**零凭证字段回传**）/ POST /connect
  （发起扫码中转，409 冲突门）/ DELETE /session（断开清行）；
- 数据两件套：GET /classes（课程班级树）、GET /classes/{classroom_id}/exams
  （teach_log 过滤 type=5 试卷）、GET /classes/{classroom_id}/exams/gradable
  （P-043 全班可批改批量判定 + 进程内 TTL 缓存）、GET /exams/{exam_id}（详情聚合，
  只读 GET，P-040 起含 user_list 学生名单，P-044 起进程内 60s 短 TTL 缓存 +
  force=1 强刷）、GET /exams/{exam_id}/gradable（单场
  可批改判定，只调 subj_problem_list 1 个请求）、GET /exams/{exam_id}/paper
  （P-042 试卷预览轻端点，只调 subj_problem_list 1 个请求，无全班 stats 分页）；
- 错误统一走 AppError（yuketang_session_expired 401 / yuketang_not_connected 400 /
  yuketang_connecting 409 / yuketang_already_connected 409）。
"""
from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.integrations.yuketang import api as ykt_api
from app.integrations.yuketang import auth
from app.integrations.yuketang import importer
from app.integrations.yuketang.client import YuketangClient

router = APIRouter(prefix="/api/yuketang", tags=["yuketang"])

# ======================================================================
# P-043：全班可批改判定的进程内 TTL 缓存（classroom_id → 判定结果）
# ======================================================================
# 「考试是否含主观题」是低频变化数据（发布后基本不变），TTL 10 分钟；
# 命中缓存直接返回不打雨课堂，刷新页面不再逐场串行重判（11 场 ×0.3s ≈ 3.3s）。
# 仅单 worker 部署生效：uvicorn --workers 1 是项目硬约束（importer 进程内
# 防双开同样依赖），多 worker 下各进程各持一份缓存、行为退化为偶发重判但不出错。
_GRADABLE_TTL_SECONDS = 10 * 60
_GRADABLE_CACHE: dict[int, dict] = {}
_GRADABLE_CACHE_LOCK = threading.Lock()


def _reset_gradable_cache() -> None:
    """测试隔离用：清空进程内判定缓存。"""
    with _GRADABLE_CACHE_LOCK:
        _GRADABLE_CACHE.clear()


# ======================================================================
# P-044：考试详情聚合的进程内短 TTL 缓存（(classroom_id, exam_id) → payload）
# ======================================================================
# 详情聚合要打 subj_problem_list + stats_basic + stats_user 全班分页（8 页串行）
# + subj_user_list，实测 5-7 秒；详情页每次进入都重算，体感是常驻骨架屏。
# TTL 取 **60 秒**（比 P-043 判定缓存的 10 分钟短）：统计随学生交卷/批改变化，
# 60 秒新鲜度对「来回切页面」足够、对数据时效性损伤可接受；雨课堂侧故障的降级
# 结果（problems=[] / stats error）照缓存——侧端故障不会秒级恢复，60 秒内
# 直接返回降级态反而更快给出页面。force=1 跳过缓存（前端手动「刷新」按钮）。
# 仅单 worker 部署生效：uvicorn --workers 1 是项目硬约束（importer 进程内
# 防双开同样依赖），多 worker 下各进程各持一份缓存、退化为偶发重聚合但不出错。
_DETAIL_TTL_SECONDS = 60
_DETAIL_CACHE: dict[tuple[int, int], dict] = {}
_DETAIL_CACHE_LOCK = threading.Lock()


def _reset_detail_cache() -> None:
    """测试隔离用：清空进程内详情聚合缓存。"""
    with _DETAIL_CACHE_LOCK:
        _DETAIL_CACHE.clear()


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


@router.get("/classes/{classroom_id}/exams/gradable")
def get_classroom_exams_gradable(
    classroom_id: int,
    force: int = Query(0, description="1=跳过进程内缓存强制重判（前端「刷新」按钮用）"),
    db: Session = Depends(get_db),
) -> dict:
    """全班考试「可批改」批量判定（P-043，替代前端逐场串行调单场端点）。

    一次 teach_log 取该班全部 type=5 活动，逐场调 subj_problem_list 判定，
    整体返回 results——前端一次 setState 渲染，消除「批改/暂不支持一场场蹦」。
    逐场调用**保持 client 自带 0.3s 串行间隔**（不并发轰雨课堂）。

    口径与考试列表/前端 openExam 一致：exam_id 用 courseware_id，缺失才回退
    活动 id；单场失败（AppError/无主观题 500）不炸整体，该场记
    gradable=false, subjective_count=0。

    进程内 TTL 缓存（key=classroom_id，TTL 10 分钟）：命中直接返回、不打
    雨课堂；force=1 跳过重判。**仅单 worker 部署生效**——uvicorn --workers 1
    是项目硬约束（importer 进程内防双开同样依赖），多 worker 下退化为各进程
    各判一次，不出错。teach_log 本身失败（会话失效等）照常抛 AppError：
    无班级活动可判，前端保持禁用态并保留其 sessionStorage 旧缓存。
    """
    now = time.monotonic()
    if force != 1:
        with _GRADABLE_CACHE_LOCK:
            entry = _GRADABLE_CACHE.get(classroom_id)
        if entry is not None and now - entry["fetched_at"] < _GRADABLE_TTL_SECONDS:
            return {"ok": True, "results": entry["results"]}

    with _client(db) as client:
        activities = ykt_api.teach_log(client, classroom_id)
        papers = [a for a in activities if a.type == 5]
        results: list[dict] = []
        for act in papers:
            exam_id = act.courseware_id if act.courseware_id is not None else act.id
            try:
                problems = ykt_api.subj_problem_list(client, classroom_id, exam_id)
            except AppError:
                # 无主观题考试雨课堂 500 / 取数失败：与单场 gradable 端点同口径降级
                results.append({
                    "exam_id": exam_id, "gradable": False, "subjective_count": 0,
                })
            else:
                count = len(problems)
                results.append({
                    "exam_id": exam_id, "gradable": count > 0, "subjective_count": count,
                })

    with _GRADABLE_CACHE_LOCK:
        _GRADABLE_CACHE[classroom_id] = {"fetched_at": now, "results": results}
    return {"ok": True, "results": results}


@router.get("/exams/{exam_id}")
def get_exam_detail(
    exam_id: int,
    classroom_id: int = Query(..., description="雨课堂 classroom_id（必填查询参数）"),
    force: int = Query(0, description="1=跳过进程内缓存强制重聚合（前端「刷新」按钮用）"),
    db: Session = Depends(get_db),
) -> dict:
    """考试详情聚合（只读 GET）：subj_problem_list 题目列表 + stats 摘要。

    P-044 进程内短 TTL 缓存（key=(classroom_id, exam_id)，TTL 60 秒）：命中
    直接返回缓存的**普通 dict**（响应体本身即 model_dump 后的可 JSON 结构，
    不缓存任何 pydantic 实例），不再打雨课堂；force=1 跳过缓存重聚合并覆盖。
    60 秒取舍：统计随学生交卷/批改变化，新鲜度窗口压到分钟内；降级结果
    （problems=[] / stats error 形态）同样入缓存——雨课堂侧故障不会秒级恢复，
    短窗内复用降级态只让页面更快打开。**仅单 worker 部署生效**（--workers 1
    是项目硬约束），多 worker 下退化为各进程各聚合一次，不出错。

    真数据实测（2026-11-25）：无主观题的考试（如课堂习题）雨课堂自己的
    subj_problem_list 会返回 500——**题目列表失败降级为空 + note 透出**，
    前端对无主观题禁用「批改」按钮；stats 同样降级为 error 字段。
    任何子源失败都不让详情页打不开（502 已实测踩中）。

    P-040 补充：聚合再加 ``user_list``（第一主观题的提交名单，PAGE_SIZE_USERS
    一页拉全）——详情页学生表现表数据源；无主观题或取数失败 → 空表 +
    ``user_list_note`` 透出，同样不让详情页打不开。

    P-040 真链路修正（实验一实测）：stats_user 对主观题考试返回的是**全班
    完整表现表分页形态**（count/num_pages/user_list，每页 10 行），不是摘要
    字段——按 num_pages 拉全后与 subj_user_list 按 user_id 合并：**submit_time
    与 score 以 subj_user_list 为准**（-1=未批）；stats_user 全量行中不在
    subj_user_list 的 = 未提交（submit_time=None, score=None）。合并后
    user_list = 全班（实验一 80 行含未提交 7 人）。stats_user 摘要字段缺失时
    透传 count 为 ``total_count``（前端仪表盘分母）。客观题考试的摘要形态
    （done_users_count 等）原样保留不破坏。
    """
    # P-044：TTL 内直接复用上次聚合结果（含降级形态），不构建 client、不打雨课堂
    now = time.monotonic()
    cache_key = (classroom_id, exam_id)
    if force != 1:
        with _DETAIL_CACHE_LOCK:
            entry = _DETAIL_CACHE.get(cache_key)
        if entry is not None and now - entry["fetched_at"] < _DETAIL_TTL_SECONDS:
            return entry["payload"]

    subj_list: list[ykt_api.SubjectUser] = []
    user_list_note = ""
    stats_user_rows: list[ykt_api.StatsUserRow] = []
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
        # stats_user 全班名单拉全（分页形态才翻页；摘要形态返回空表 + 原样摘要）
        if "error" not in stats["stats_user"]:
            try:
                stats_user_rows, stats["stats_user"] = ykt_api.stats_user_full(
                    client, classroom_id, exam_id,
                )
            except AppError as exc:
                stats_user_rows = []
                stats["stats_user"] = {"error": exc.code, "message": exc.message}
        if problems:
            try:
                subj_list = ykt_api.subj_user_list(
                    client, classroom_id, exam_id,
                    problems[0].content.ProblemID,
                    page_size=ykt_api.PAGE_SIZE_USERS,
                )
            except AppError as exc:
                user_list_note = f"学生名单不可用（{exc.code}）"
        else:
            user_list_note = "无主观题，无学生名单"

    # 合并：submit_time/score 以 subj_user_list 为准；stats_user 多出的 = 未提交。
    # 学院/行政班仅存在于 stats_user 行：已提交者按 user_id 回填，未提交补行直接透传；
    # 摘要形态无 stats_user_rows 时，SubjectUser 模型的两个默认 None 会保留在响应里。
    stats_by_id = {row.user_id: row for row in stats_user_rows}
    merged: list[dict] = []
    for user in subj_list:
        item = user.model_dump()
        stats_row = stats_by_id.get(user.user_id)
        if stats_row is not None:
            item["department_name"] = stats_row.department_name
            item["tradition_class_name"] = stats_row.tradition_class_name
        merged.append(item)
    if stats_user_rows:
        subj_ids = {u.user_id for u in subj_list}
        for row in stats_user_rows:
            if row.user_id not in subj_ids:
                merged.append({
                    "user_id": row.user_id,
                    "name": row.name or "",
                    "number": row.number,
                    "department_name": row.department_name,
                    "tradition_class_name": row.tradition_class_name,
                    "submit_time": None,
                    "score": None,
                    "rid": None,
                    "status": row.status,
                    "anomaly_status": None,
                    "count_words": None,
                    "count_picture": None,
                })
        # 摘要字段缺失时透传 count 为 total_count（前端仪表盘分母）
        su = stats["stats_user"]
        if isinstance(su, dict) and "total_count" not in su:
            raw_count = su.get("count")
            if isinstance(raw_count, (int, float)) and not isinstance(raw_count, bool):
                su["total_count"] = int(raw_count)
            else:
                su["total_count"] = len(stats_user_rows)
    payload = {
        "ok": True,
        "exam_id": exam_id,
        "classroom_id": classroom_id,
        "problems": [p.model_dump() for p in problems],
        "problems_note": problems_note,
        "user_list": merged,
        "user_list_note": user_list_note,
        **stats,
    }
    # 入缓存的全是 model_dump 后的普通 dict/list，多次请求复用同一对象只读安全
    with _DETAIL_CACHE_LOCK:
        _DETAIL_CACHE[cache_key] = {"fetched_at": now, "payload": payload}
    return payload


@router.get("/exams/{exam_id}/gradable")
def get_exam_gradable(
    exam_id: int,
    classroom_id: int = Query(..., description="雨课堂 classroom_id（必填查询参数）"),
    db: Session = Depends(get_db),
) -> dict:
    """可批改判定（P-040 轻端点：只调 subj_problem_list 1 个雨课堂请求）。

    无主观题的考试（如课堂习题）雨课堂 subj_problem_list 会 500（AppError）
    或 problem_list 为空 → gradable=false, subjective_count=0；前端考试列表
    批改按钮据此切换（判定为装饰性增强，失败静默保持禁用态）。
    """
    with _client(db) as client:
        try:
            problems = ykt_api.subj_problem_list(client, classroom_id, exam_id)
        except AppError:
            return {"ok": True, "gradable": False, "subjective_count": 0}
    return {
        "ok": True,
        "gradable": len(problems) > 0,
        "subjective_count": len(problems),
    }


@router.get("/exams/{exam_id}/paper")
def get_exam_paper(
    exam_id: int,
    classroom_id: int = Query(..., description="雨课堂 classroom_id（必填查询参数）"),
    db: Session = Depends(get_db),
) -> dict:
    """试卷预览轻端点（P-042）：只调 subj_problem_list 这 1 个雨课堂请求。

    详情聚合 ``GET /exams/{exam_id}`` 为拿考题要连带翻 stats_user 全班分页
    （8 页串行）+ subj_user_list，首屏 4-6 秒；试卷预览页只需要题目本身，
    故单开此轻端点，**严禁**在此拉 stats / user_list / 任何分页数据。

    无主观题考试（如课堂习题）雨课堂 subj_problem_list 返回 500（AppError）
    → 与详情聚合同口径降级：200 + problems=[] + note 透出错误码，不抛 500。
    """
    with _client(db) as client:
        try:
            problems = ykt_api.subj_problem_list(client, classroom_id, exam_id)
        except AppError as exc:
            return {
                "ok": True,
                "exam_id": exam_id,
                "problems": [],
                "note": f"该考试可能无主观题（{exc.code}）",
            }
    return {
        "ok": True,
        "exam_id": exam_id,
        "problems": [p.model_dump() for p in problems],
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
