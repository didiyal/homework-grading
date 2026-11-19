# -*- coding: utf-8 -*-
"""学情统计报表（Step 7 后半，FR-23）：skill 第 9 步指标口径的库内版。

指标（与 skill build_xlsx.py 尾部打印的口径对应，均分剔除 failed）：
    提交数 / 缺交数、最高分 / 最低分 / 均分、分数段人数分布
    （0-59 / 60-69 / 70-79 / 80-89 / 90-100）、异常分类计数（按 doc_status 分组）、
    待复核数（复核口径单源 = services/review）。

结果写 BatchStat.snapshot（1 批次 1 份最新快照——planner 写的进度快照在
批改完成后被本报告覆盖，即「最终统计」语义），并原样返回 dict。
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Batch, BatchStat, Student
from app.services.review import GRADE_FAILED, batch_rows, need_review

# 分数段（FR-23 五档；final_score 落段统计）
BANDS: list[tuple[str, int, int]] = [
    ("0-59", 0, 59),
    ("60-69", 60, 69),
    ("70-79", 70, 79),
    ("80-89", 80, 89),
    ("90-100", 90, 100),
]


def _band_of(score: int) -> str:
    """分数 → 段位名（越界值兜底到最近段，正常数据不会触发）。"""
    for name, lo, hi in BANDS:
        if lo <= score <= hi:
            return name
    return BANDS[0][0] if score < BANDS[0][1] else BANDS[-1][0]


def build_stats(batch_id: int, db: Session) -> dict:
    """统计主入口（FR-23）：计算 → 写 BatchStat.snapshot → 返回 dict。"""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    grades = batch_rows(db, batch_id)

    # 提交数：有 Submission 的学生（已交事实）；缺交数：Student.status=missing（FR-06 口径）
    submitted = (
        db.query(Student)
        .filter(Student.batch_id == batch_id, Student.status == "present")
        .count()
    )
    missing = (
        db.query(Student)
        .filter(Student.batch_id == batch_id, Student.status == "missing")
        .count()
    )

    # 分数序列：final_score，剔除 failed 行（失败无分，不进最高/最低/均分/分段）
    scores = [g.final_score for g in grades if g.status != GRADE_FAILED and g.final_score is not None]
    score_dist = {name: 0 for name, _, _ in BANDS}
    for s in scores:
        score_dist[_band_of(s)] += 1

    # 异常分类计数（2026-11-19 修正口径）：按 doc_status 分组，但仅计**真正异常**的行
    # ——判据统一为 base_only（score_one 兜底：doc_status 非正常 ⇒ base_only=True）。
    # 旧写法 doc_status != "正常" 永真（正常态是语义名「报告+仓库(未核验)」等），
    # 曾把正常行也计进异常分布（用户实测「全员显示异常」bug 的数据侧同型坑）。
    abnormal_by_status: dict[str, int] = {}
    for g in grades:
        if g.status == GRADE_FAILED:
            abnormal_by_status["批改失败"] = abnormal_by_status.get("批改失败", 0) + 1
        elif g.base_only and g.doc_status:
            abnormal_by_status[g.doc_status] = abnormal_by_status.get(g.doc_status, 0) + 1

    pending_review = sum(1 for g in grades if need_review(g))

    stats = {
        "batch_id": batch_id,
        "batch_name": batch.name,
        "submitted": submitted,
        "missing": missing,
        "total_students": len(grades),
        "scored_count": len(scores),
        "max": max(scores) if scores else None,
        "min": min(scores) if scores else None,
        # 均分：Python round 为银行家舍入，报告口径用常规四舍五入
        "avg": round(sum(scores) / len(scores), 1) if scores else None,
        "score_dist": score_dist,
        "abnormal_by_status": abnormal_by_status,
        "pending_review": pending_review,
    }

    # 写快照（1 批次 1 行 upsert；JSON 深拷贝保证 SQLAlchemy 变更检测触发 UPDATE）
    stat = db.query(BatchStat).filter(BatchStat.batch_id == batch_id).first()
    if stat is None:
        stat = BatchStat(batch_id=batch_id)
        db.add(stat)
    stat.snapshot = json.loads(json.dumps(stats, ensure_ascii=False))
    db.commit()

    return stats
