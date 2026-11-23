"""对账服务（FR-06/07）：花名册 × 已交记录 → present / missing / extra 三分组。

唯一基准（FR-06）：缺交 = 花名册 − 已交，只认 RosterStudent，任何名单外
提交不影响缺交统计（FR-07）。

已交判定（本 Step）：取 Student 表里该批次的已有学生（Step 3 parse_zip
入库后自然联动——同一函数无须改动）。名单外 = 提交 sid ∉ 花名册。

两层接口（P-021：GET 必须只读，写库只走显式写路径）：
- compute_reconciliation(db, batch_id)：纯读——解析花名册 + 组装三分组，
  不 add/flush/commit 任何行；GET /api/batches/{id}/reconciliation 走这里；
- persist_reconciliation(db, batch_id)：compute 结果 + 写回 RosterStudent /
  Student.status（幂等，可重复调用）；parse_and_persist 末尾走这里。

写库语义（幂等，可重复调用）：
- 花名册学生全部补齐进 Student 表（存在则更新姓名，防重传名册后姓名变更）；
- Student.status 按对账结果刷新：present / missing / extra（名单外提交，FR-07）；
- 已交判定看 Submission 记录，与学生行存在性解耦（对账会为缺交学生建行）。
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.engine.tools.roster import parse_roster
from app.errors import AppError
from app.models import Batch, Roster, RosterStudent, Student, Submission
from app.services.storage import resolve_data_path

# Student.status 取值（Step 2 对账语义）
STATUS_PRESENT = "present"
STATUS_MISSING = "missing"
STATUS_EXTRA = "extra"        # 名单外提交（FR-07，单独标注不计缺交）
STATUS_ROSTER_ONLY = "roster_only"


def _latest_roster(db: Session, batch_id: int) -> Roster:
    """取批次最新一份花名册（同批次重传时以最后一份为准）。"""
    roster = (
        db.query(Roster)
        .filter(Roster.batch_id == batch_id)
        .order_by(Roster.id.desc())
        .first()
    )
    if roster is None:
        raise AppError("roster_not_found", f"批次 {batch_id} 尚未上传花名册", status_code=404)
    return roster


def _submitted_sids(db: Session, batch_id: int) -> dict[str, Student]:
    """该批次「已交」的学生映射（sid → Student）。

    已交判定 = 有 Submission 记录（FR-06/07 以提交为「已交」事实）；
    不能用 Student 行存在性——对账本身会把缺交学生补进 Student。
    """
    rows = (
        db.query(Student)
        .join(Submission, Submission.student_id == Student.id)
        .filter(Student.batch_id == batch_id)
        .all()
    )
    return {s.sid: s for s in rows}


def _analyze_reconciliation(
    db: Session, batch_id: int
) -> tuple[dict, Roster, dict[str, str], dict[str, Student], set[str]]:
    """对账纯读内核：返回 (结果 dict, 花名册, 名册映射, 已交映射, 名册 sid 集合)。

    只做查询与 xlsx 解析，不产生任何数据库写操作；写路径与读路径共用本内核，
    保证「GET 返回的三分组」与「persist 写回依据」完全同源。
    """
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    roster = _latest_roster(db, batch_id)
    # 解析 xlsx（缺列/空表在这里抛 FR-03 口径的 400）
    roster_rows = parse_roster(resolve_data_path(roster.file_path))

    # 花名册基准：sid → name（同 sid 重复行时后者覆盖，入库由唯一约束兜底）
    roster_map: dict[str, str] = {}
    for row in roster_rows:
        roster_map[row["sid"]] = row["name"]

    # 已交：有 Submission 记录的学生（Step 3 parse_zip 入库后的自然结果）
    submitted_by_sid = _submitted_sids(db, batch_id)

    # —— 三分组（花名册唯一基准）——
    present: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []
    for sid, name in roster_map.items():
        group = present if sid in submitted_by_sid else missing
        group.append({"sid": sid, "name": name})

    # 名单外：提交 sid 不在花名册（FR-07），附来源文件名；不计入缺交统计
    roster_sid_set = set(roster_map)
    extra: list[dict[str, str]] = []
    for sid, student in submitted_by_sid.items():
        if sid not in roster_sid_set:
            file_name = ""
            sub = (
                db.query(Submission)
                .filter(Submission.student_id == student.id)
                .order_by(Submission.id.desc())
                .first()
            )
            if sub is not None:
                file_name = Path(sub.file_path).name
            extra.append({"sid": sid, "name": student.name, "file": file_name})

    result = {
        "batch_id": batch_id,
        "roster_id": roster.id,
        "total": len(roster_map),
        "present": present,
        "missing": missing,
        "extra": extra,
    }
    return result, roster, roster_map, submitted_by_sid, roster_sid_set


def compute_reconciliation(db: Session, batch_id: int) -> dict:
    """纯读对账：返回三分组，**不写任何数据库行**（GET 端点专用）。

    返回结构与 persist_reconciliation 完全一致：
    - present/missing 元素：{"sid", "name"}，按花名册行序；
    - extra 元素：{"sid", "name", "file"}，file = 提交来源文件名（截 basename）；
    - 另含 batch_id / roster_id / total。
    """
    return _analyze_reconciliation(db, batch_id)[0]


def persist_reconciliation(db: Session, batch_id: int) -> dict:
    """对账写路径：compute 结果 + 把结果持久化（幂等，可重复调用）。

    - RosterStudent 逐行 upsert（唯一约束 roster_id+sid）；
    - Student 表补齐名单学生并刷新 status；名单外学生标 extra。
    """
    result, roster, roster_map, submitted_by_sid, roster_sid_set = (
        _analyze_reconciliation(db, batch_id)
    )

    # 名单入库：RosterStudent 逐行 upsert（唯一约束 roster_id+sid）
    for sid, name in roster_map.items():
        rs = (
            db.query(RosterStudent)
            .filter(RosterStudent.roster_id == roster.id, RosterStudent.sid == sid)
            .first()
        )
        if rs is None:
            db.add(RosterStudent(roster_id=roster.id, sid=sid, name=name))
        else:
            rs.name = name
    db.flush()

    # —— 结果写回（幂等）——
    # 批次内已有 Student 全量映射（含首轮对账补进的缺交学生），upsert 防重插
    existing_students = {
        s.sid: s for s in db.query(Student).filter(Student.batch_id == batch_id).all()
    }
    # 1) 花名册学生补齐进 Student 并刷 status：present / missing
    #    （已交判定看 submitted_by_sid，与学生行存在性解耦）
    for sid, name in roster_map.items():
        student = existing_students.get(sid)
        status = STATUS_PRESENT if sid in submitted_by_sid else STATUS_MISSING
        if student is None:
            db.add(Student(batch_id=batch_id, sid=sid, name=name, status=status))
        else:
            student.name = name
            student.status = status
    # 2) 名单外学生刷 status=extra（行保留，后续结果页/复核可见其「名单外」标注）
    for sid, student in submitted_by_sid.items():
        if sid not in roster_sid_set:
            student.status = STATUS_EXTRA
    db.commit()

    return result


def reconcile(db: Session, batch_id: int) -> dict:
    """兼容旧入口：等价 persist_reconciliation（写库语义与返回结构不变）。"""
    return persist_reconciliation(db, batch_id)
