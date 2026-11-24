"""P-021 回归测试：对账 GET 只读 + 写路径幂等 + 批改线程并发插入兜底。

覆盖：
1) GET /api/batches/{id}/reconciliation 前后 students 行/status 快照完全不变，
   且三分组内容与 persist_reconciliation 写入路径一致；
2) 批次 running / failed 态调该 GET 不产生任何 DML（SQL 事件计数 + 行快照双证）；
3) persist_reconciliation 连调两次幂等（status 正确、结果一致、不重插）；
4) 两个 session 先后插入同一 (batch_id, sid)：第二个 savepoint 兜底复用第一行，
   批次不 failed（并发注入在 before_flush 时发生，确保真实走到 IntegrityError 分支）；
5) GET /api/rosters/{id} 预览同样只读（P0-2：无「必须预览即落库」的下游依赖）。
"""
from __future__ import annotations

import io
import zipfile

from openpyxl import Workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.engine.llm.scoring import ScoreResult
from app.engine.planner.fixed import PlanServices, run_batch_plan
from app.models import (
    Base,
    Batch,
    BatchStat,
    Grade,
    Roster,
    RosterStudent,
    ScoringContract,
    Student,
    Submission,
)
from app.services.reconciliation import persist_reconciliation

ROSTER_5 = [(f"202311010{i}", n) for i, n in
            enumerate(["张三", "李四", "王五", "赵六", "钱七"], start=1)]
S_PRESENT = ["2023110101", "2023110103", "2023110105"]
S_MISSING = ["2023110102", "2023110104"]
S_OUT = "9999999999"


# ---------- 素材/夹具助手 ----------
def _make_roster_xlsx(rows: list[tuple[str, str]]) -> bytes:
    """openpyxl 现场生成花名册（学号文本写入，保前导零）。"""
    wb = Workbook()
    ws = wb.active
    ws.append(["学号", "姓名"])
    for sid, name in rows:
        ws.append([str(sid), name])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _upload_roster(client, rows: list[tuple[str, str]], batch_id: int | None = None) -> dict:
    """上传花名册（不传 batch_id 则自动新建批次），返回响应体。"""
    data = {"batch_id": (None, str(batch_id))} if batch_id is not None else None
    resp = client.post(
        "/api/uploads/roster",
        files={"file": ("花名册.xlsx", _make_roster_xlsx(rows))},
        data=data,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _seed_submitted(db, batch_id: int, sid: str, name: str,
                    fname: str = "作业.docx") -> None:
    """直插「已交」学生 + 提交记录（模拟 parse_zip 入库形态）。"""
    student = Student(batch_id=batch_id, sid=sid, name=name, status="roster_only")
    db.add(student)
    db.flush()
    db.add(Submission(
        student_id=student.id,
        file_path=f"uploads/{batch_id}/extracted/{fname}",
        ext="docx",
        text_len=100,
    ))
    db.commit()


def _students_snapshot(db, batch_id: int) -> list[tuple]:
    """students 行快照（id/sid/name/status），按 id 排序。"""
    return [
        (s.id, s.sid, s.name, s.status)
        for s in db.query(Student)
        .filter(Student.batch_id == batch_id)
        .order_by(Student.id)
        .all()
    ]


def _roster_student_count(db, batch_id: int) -> int:
    """该批次全部 Roster 下的 RosterStudent 行数。"""
    roster_ids = [r.id for r in db.query(Roster).filter(Roster.batch_id == batch_id)]
    if not roster_ids:
        return 0
    return db.query(RosterStudent).filter(RosterStudent.roster_id.in_(roster_ids)).count()


def _docx_bytes(text: str) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------- 1) GET 只读 + 与写路径同源 ----------
def test_reconciliation_get_is_read_only_and_matches_persist(client, db):
    """GET 前后 students/RosterStudent 快照零变化；三分组与 persist 返回完全一致。"""
    batch_id = _upload_roster(client, ROSTER_5)["batch_id"]
    for sid, name in [("2023110101", "张三"), ("2023110103", "王五"),
                      ("2023110105", "钱七"), (S_OUT, "编外人员")]:
        _seed_submitted(db, batch_id, sid, name,
                        fname=f"{sid}-{name}@2026-11-15.docx")

    before_students = _students_snapshot(db, batch_id)
    before_roster_rows = _roster_student_count(db, batch_id)
    db.rollback()  # 释放读事务，让 HTTP 请求使用干净连接

    resp = client.get(f"/api/batches/{batch_id}/reconciliation")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["total"] == 5
    assert [s["sid"] for s in body["present"]] == S_PRESENT
    assert [s["sid"] for s in body["missing"]] == S_MISSING
    assert [s["sid"] for s in body["extra"]] == [S_OUT]
    assert body["extra"][0]["file"].endswith(".docx")

    db.expire_all()
    after_students = _students_snapshot(db, batch_id)
    after_roster_rows = _roster_student_count(db, batch_id)
    assert after_students == before_students  # 行数 + status 全量快照不变
    assert after_roster_rows == before_roster_rows == 0  # GET 也不落 RosterStudent

    # 写入路径返回结构与 GET 完全一致（同一读内核）
    persisted = persist_reconciliation(db, batch_id)
    assert {k: v for k, v in body.items() if k != "ok"} == persisted

    # 写路径语义保持：status 正确刷新
    students = {s.sid: s for s in db.query(Student).filter(Student.batch_id == batch_id)}
    assert len(students) == 6
    assert all(students[sid].status == "present" for sid in S_PRESENT)
    assert all(students[sid].status == "missing" for sid in S_MISSING)
    assert students[S_OUT].status == "extra"


# ---------- 2) running / failed 态 GET 零 DML ----------
def test_reconciliation_get_has_no_dml_in_running_and_failed(client, db):
    """批次 running / failed 时 GET 只发 SELECT：DML 计数为 0 且行快照不变。"""
    running_id = _upload_roster(client, ROSTER_5)["batch_id"]
    failed_id = _upload_roster(client, ROSTER_5)["batch_id"]
    db.get(Batch, running_id).status = "running"
    db.get(Batch, failed_id).status = "failed"
    db.commit()

    before = {
        bid: (_students_snapshot(db, bid), _roster_student_count(db, bid))
        for bid in (running_id, failed_id)
    }
    db.rollback()

    engine = db.get_bind()
    dml: list[str] = []

    def _count_dml(conn, cursor, statement, parameters, context, executemany):
        head = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        if head in {"INSERT", "UPDATE", "DELETE", "REPLACE", "MERGE"}:
            dml.append(statement)

    event.listen(engine, "before_cursor_execute", _count_dml)
    try:
        for bid in (running_id, failed_id):
            resp = client.get(f"/api/batches/{bid}/reconciliation")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["total"] == 5
            assert len(body["missing"]) == 5  # 无提交 → 全员缺交
    finally:
        event.remove(engine, "before_cursor_execute", _count_dml)

    assert dml == []  # 全程无 INSERT/UPDATE/DELETE

    db.expire_all()
    after = {
        bid: (_students_snapshot(db, bid), _roster_student_count(db, bid))
        for bid in (running_id, failed_id)
    }
    assert after == before


# ---------- 3) persist 幂等 ----------
def test_persist_reconciliation_idempotent(client, db):
    """连调 persist 两次：结果一致、status 正确、学生行不重复。"""
    batch_id = _upload_roster(client, ROSTER_5)["batch_id"]
    _seed_submitted(db, batch_id, "2023110101", "张三")
    _seed_submitted(db, batch_id, "2023110103", "王五")
    _seed_submitted(db, batch_id, S_OUT, "编外人员", fname="9999999999-编外.docx")

    first = persist_reconciliation(db, batch_id)
    second = persist_reconciliation(db, batch_id)
    assert first == second

    students = {s.sid: s for s in db.query(Student).filter(Student.batch_id == batch_id)}
    assert len(students) == 6  # 5 名册 + 1 名单外，二次调用不重插
    assert students["2023110101"].status == "present"
    assert students["2023110103"].status == "present"
    assert set(S_MISSING) <= {sid for sid, s in students.items() if s.status == "missing"}
    assert students[S_OUT].status == "extra"
    assert _roster_student_count(db, batch_id) == 5


# ---------- 4) savepoint 并发兜底（真实 IntegrityError 分支） ----------
def test_parse_and_persist_savepoint_reuses_concurrent_insert(tmp_path):
    """并发写者先插入同一 sid：第二个 session 的 INSERT 撞唯一键后复用已有行，批次 done。"""
    db_path = tmp_path / "concurrent.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    db = Session()

    zip_path = tmp_path / "submissions.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "202301001-张三.docx",
            _docx_bytes("本实验基于液压传动平台搭建调速回路，完成溢流阀参数整定并记录缸速数据。"),
        )

    batch = Batch(name="并发插入兜底", status="pending",
                  submissions_zip_path=str(zip_path))
    db.add(batch)
    db.flush()
    db.add(ScoringContract(
        batch_id=batch.id, assignment_type="报告类", severity="适中",
        base_score=60, topic_keywords=["液压"], merged_policy="测试契约",
        confirmed_by_teacher=True,
    ))
    db.commit()

    injected: dict = {}

    @event.listens_for(db, "before_flush")
    def _inject_concurrent_writer(session, flush_context, instances):
        """本 session 即将 INSERT Student 前，用另一 session 抢先插入同一 sid 并提交。"""
        if injected.get("done"):
            return
        pending = [obj for obj in session.new if isinstance(obj, Student)]
        if not pending:
            return
        target = pending[0]
        other = Session()
        concurrent = Student(batch_id=target.batch_id, sid=target.sid, name="并发写者")
        other.add(concurrent)
        other.commit()
        injected.update(done=True, id=concurrent.id)
        other.close()

    def stub_score(contract, record, status, image_desc, capped, batch_id=None):
        return ScoreResult(score=85, score_basis="stub", comment="stub", base_only=False)

    # 真实走到 Student INSERT 的 flush（before_flush 抢先插入 → IntegrityError → savepoint 回滚 → 复用）
    run_batch_plan(batch.id, db, PlanServices(score_one=stub_score))

    assert injected["done"] is True, "并发注入未触发，测试未覆盖 savepoint 分支"
    db.expire_all()
    assert db.get(Batch, batch.id).status == "done"  # 批次不 failed

    students = db.query(Student).filter(Student.batch_id == batch.id).all()
    assert len(students) == 1
    assert students[0].id == injected["id"]  # 复用并发写者插入的那一行
    assert students[0].sid == "202301001"

    assert db.query(Submission).filter(Submission.student_id == students[0].id).count() == 1
    assert db.query(Grade).filter(Grade.student_id == students[0].id).count() == 1
    stat = db.query(BatchStat).filter(BatchStat.batch_id == batch.id).one()
    assert (stat.snapshot or {}).get("failures") == []
    db.close()
    engine.dispose()


# ---------- 5) 名单预览只读（P0-2） ----------
def test_roster_preview_is_read_only(client, db):
    """GET /api/rosters/{id} 不改库：RosterStudent 保持 0 行，返回内容仍正确。"""
    up = _upload_roster(client, ROSTER_5)
    batch_id, roster_id = up["batch_id"], up["roster_id"]
    before = _roster_student_count(db, batch_id)
    assert before == 0  # 上传只建 Roster，不落 RosterStudent
    db.rollback()

    resp = client.get(f"/api/rosters/{roster_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 5
    assert body["students"][0] == {"sid": "2023110101", "name": "张三"}

    db.expire_all()
    assert _roster_student_count(db, batch_id) == before == 0
