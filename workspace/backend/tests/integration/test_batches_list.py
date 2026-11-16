# -*- coding: utf-8 -*-
"""批次列表/删除/重命名 + 对账自动挂载（P0 修补卡）集成测试。

覆盖 frontend-design.md §5 的四个修补端点：
- GET    /api/batches：created_at 倒序、可选 ?status= 过滤、students_count 聚合、空库空数组；
- DELETE /api/batches/{id}：pending 可删且 DB 级联清干净（conftest 已开 SQLite PRAGMA
  foreign_keys，与生产 InnoDB 行为一致）、running 409、不存在 404、磁盘文件清理；
- PATCH  /api/batches/{id}：改名生效（strip）、空串 400 invalid_batch_name、不存在 404；
- 对账自动挂载：parse_and_persist 提交后自动 reconcile——上传花名册 + 提交包
  （名单内 sid + 名单外 sid）→ parse 后 Student.status 直接是 present/extra/missing，
  无须手动调对账端点；花名册缺席时 parse 仍成功（roster_not_found 被吞掉）。
"""
from __future__ import annotations

import io
import json
import zipfile

from fastapi.testclient import TestClient

from app.models import (
    Batch,
    BatchStat,
    Grade,
    GradeRevision,
    LlmCall,
    Roster,
    RosterStudent,
    ScoringContract,
    Student,
    Submission,
)

# 名单内学号（9~12 位数字才被 parse_zip 的 DEFAULT_ID_RE 命中）
S_IN = "202301001"
S_ROSTER_MISSING = "202301002"
S_OUT = "9999999999"  # 名单外 sid（FR-07 extra）


# ---------- 素材现场生成（真实字节，风格同 test_batch_flow） ----------
def _docx_bytes(text: str) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def _roster_xlsx(rows: list[tuple[str, str]]) -> io.BytesIO:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["学号", "姓名"])
    for sid, name in rows:
        ws.append([sid, name])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _upload_assignment(client: TestClient) -> int:
    """上传作业要求（自动建批次）→ batch_id。"""
    resp = client.post(
        "/api/uploads/assignment",
        files={"file": ("assignment.md", io.BytesIO("要求：撰写实验报告".encode("utf-8")), "text/markdown")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["batch_id"]


def _upload_submissions(client: TestClient, batch_id: int, files: dict[str, bytes]) -> None:
    resp = client.post(
        "/api/uploads/submissions",
        data={"batch_id": str(batch_id)},
        files={"file": ("submissions.zip", io.BytesIO(_zip_bytes(files)), "application/zip")},
    )
    assert resp.status_code == 200, resp.text


def _upload_roster(client: TestClient, batch_id: int, rows: list[tuple[str, str]]) -> None:
    resp = client.post(
        "/api/uploads/roster",
        data={"batch_id": str(batch_id)},
        files={"file": ("roster.xlsx", _roster_xlsx(rows),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp.status_code == 200, resp.text


# ---------- GET /api/batches（列表） ----------
class TestBatchesList:
    def test_empty_db_returns_empty_array(self, client):
        """空库：batches 为空数组（不是 null/404），前端 ProTable 直接渲染 Empty。"""
        resp = client.get("/api/batches")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "batches": []}

    def test_list_sorted_new_first_with_fields(self, client, db):
        """created_at 倒序（新批次在前）；每行字段齐：materials 三 bool / students_count / ISO 时间。"""
        b1 = Batch(name="第一批")
        db.add(b1)
        db.flush()
        b2 = Batch(name="第二批", status="done",
                   assignment_file_path="uploads/2/assignment.md",
                   submissions_zip_path="uploads/2/submissions.zip")
        db.add(b2)
        db.flush()
        # b1 挂 2 个学生、b2 挂 0 个
        db.add(Student(batch_id=b1.id, sid="2024001", name="张三"))
        db.add(Student(batch_id=b1.id, sid="2024002", name="李四"))
        db.commit()

        resp = client.get("/api/batches")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        rows = body["batches"]
        assert [r["batch_id"] for r in rows] == [b2.id, b1.id]  # 新批次在前

        row2 = next(r for r in rows if r["batch_id"] == b2.id)
        assert row2["name"] == "第二批"
        assert row2["status"] == "done"
        assert row2["materials"] == {"assignment": True, "submissions": True, "roster": False}
        assert row2["students_count"] == 0
        assert row2["created_at"] is not None and "T" in row2["created_at"]  # ISO 格式

        row1 = next(r for r in rows if r["batch_id"] == b1.id)
        assert row1["students_count"] == 2
        assert row1["materials"] == {"assignment": False, "submissions": False, "roster": False}

    def test_list_status_filter(self, client, db):
        """?status= 过滤只返回匹配状态；非法值 400 invalid_status。"""
        db.add(Batch(name="待批", status="pending"))
        db.add(Batch(name="已完成", status="done"))
        db.commit()

        resp = client.get("/api/batches", params={"status": "done"})
        rows = resp.json()["batches"]
        assert [r["status"] for r in rows] == ["done"]

        resp = client.get("/api/batches", params={"status": "pending"})
        assert [r["status"] for r in resp.json()["batches"]] == ["pending"]

        resp = client.get("/api/batches", params={"status": "bogus"})
        assert resp.status_code == 400
        assert resp.json()["code"] == "invalid_status"

    def test_list_students_count_single_aggregate(self, client, db):
        """students_count 按批次聚合正确（group by 一次取全量，非 N+1）。"""
        b1 = Batch(name="三人批")
        b2 = Batch(name="空批")
        db.add_all([b1, b2])
        db.flush()
        for i in range(3):
            db.add(Student(batch_id=b1.id, sid=f"2024000{i + 1}", name=f"学生{i + 1}"))
        db.commit()

        rows = client.get("/api/batches").json()["batches"]
        counts = {r["batch_id"]: r["students_count"] for r in rows}
        assert counts[b1.id] == 3
        assert counts[b2.id] == 0


# ---------- DELETE /api/batches/{id}（删除） ----------
class TestBatchDelete:
    def _seed_full_graph(self, db) -> int:
        """构造覆盖全部子表的批次：Student/Submission/Grade/GradeRevision/
        ScoringContract/Roster/RosterStudent/BatchStat/LlmCall。"""
        batch = Batch(name="待删批次", status="done")
        db.add(batch)
        db.flush()

        student = Student(batch_id=batch.id, sid="2024001", name="张三", status="present")
        db.add(student)
        db.flush()
        db.add(Submission(student_id=student.id, file_path="uploads/x/作业.docx",
                          ext="docx", text_len=100))
        grade = Grade(student_id=student.id, machine_score=85, final_score=85, status="done")
        db.add(grade)
        db.flush()
        db.add(GradeRevision(grade_id=grade.id, old_machine_score=85, old_final=85,
                             new_score=90, revised_by="teacher"))
        db.add(ScoringContract(batch_id=batch.id, confirmed_by_teacher=True))
        roster = Roster(batch_id=batch.id, file_path="uploads/x/roster.xlsx", total_count=1)
        db.add(roster)
        db.flush()
        db.add(RosterStudent(roster_id=roster.id, sid="2024001", name="张三"))
        db.add(BatchStat(batch_id=batch.id, snapshot={"done": 1, "total": 1}))
        db.add(LlmCall(batch_id=batch.id, function_name="score"))
        db.commit()
        return batch.id

    def test_delete_pending_cascades_all_children(self, client, db):
        """删 pending 批次：子表全部级联清零；llm_calls SET NULL 留痕不删行。"""
        batch_id = self._seed_full_graph(db)

        resp = client.delete(f"/api/batches/{batch_id}")
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"ok": True, "deleted_batch_id": batch_id}

        # 级联清零（DB 层 ondelete=CASCADE，conftest 已开 SQLite 外键强制）
        assert db.query(Batch).count() == 0
        assert db.query(Student).count() == 0
        assert db.query(Submission).count() == 0
        assert db.query(Grade).count() == 0
        assert db.query(GradeRevision).count() == 0
        assert db.query(ScoringContract).count() == 0
        assert db.query(Roster).count() == 0
        assert db.query(RosterStudent).count() == 0
        assert db.query(BatchStat).count() == 0

        # llm_calls 是 SET NULL：行保留、batch_id 置空（留痕语义）
        calls = db.query(LlmCall).all()
        assert len(calls) == 1 and calls[0].batch_id is None

    def test_delete_running_409(self, client, db):
        """running 批次禁删（409 batch_already_running），记录仍在。"""
        batch = Batch(name="批改中", status="running")
        db.add(batch)
        db.commit()

        resp = client.delete(f"/api/batches/{batch.id}")
        assert resp.status_code == 409
        assert resp.json()["code"] == "batch_already_running"
        assert db.query(Batch).count() == 1  # 未被误删

    def test_delete_not_found_404(self, client):
        resp = client.delete("/api/batches/999999")
        assert resp.status_code == 404
        assert resp.json()["code"] == "batch_not_found"

    def test_delete_files_cleaned_up(self, client, db, tmp_path):
        """磁盘文件清理：uploads/{id}/（含 _extracted）与 outputs/{id}/ 整目录删除；
        目录不存在时静默跳过（不存在的批次编号清理不报错）。"""
        # 真实上传一份材料 → tmp data 目录里出现 uploads/{id}/assignment.md
        batch_id = _upload_assignment(client)
        upload_dir = tmp_path / "uploads" / str(batch_id)
        assert upload_dir.is_dir()

        # 手工造解压产物与导出目录（模拟 parse 与 export 后的磁盘形态）
        (upload_dir / "_extracted").mkdir()
        (upload_dir / "_extracted" / "作业.docx").write_bytes(b"extracted")
        output_dir = tmp_path / "outputs" / str(batch_id)
        output_dir.mkdir(parents=True)
        (output_dir / "批改明细.xlsx").write_bytes(b"xlsx")

        db.get(Batch, batch_id).status = "done"  # pending 也能删，改 done 覆盖更常见路径
        db.commit()

        resp = client.delete(f"/api/batches/{batch_id}")
        assert resp.status_code == 200
        assert not upload_dir.exists()
        assert not output_dir.exists()

        # 幂等：目录已不存在的清理静默跳过（重复删一次不炸）
        resp = client.delete(f"/api/batches/{batch_id}")
        assert resp.status_code == 404  # 批次已删，走 404 而非文件清理报错


# ---------- PATCH /api/batches/{id}（重命名） ----------
class TestBatchRename:
    def test_rename_strips_and_persists(self, client, db):
        """改名生效：strip 后落库，返回新名；状态不受影响。"""
        batch = Batch(name="未命名批次-作业要求", status="done")
        db.add(batch)
        db.commit()

        resp = client.patch(f"/api/batches/{batch.id}", json={"name": "  第三章实验  "})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"ok": True, "batch_id": batch.id, "name": "第三章实验"}

        db.expire_all()
        assert db.get(Batch, batch.id).name == "第三章实验"
        assert db.get(Batch, batch.id).status == "done"  # 任意状态可改名，状态不动

    def test_rename_blank_400(self, client, db):
        """空串/纯空白 → 400 invalid_batch_name（strip 后非空才放行）。"""
        batch = Batch(name="原名")
        db.add(batch)
        db.commit()

        for bad in ("", "   "):
            resp = client.patch(f"/api/batches/{batch.id}", json={"name": bad})
            assert resp.status_code == 400, resp.text
            assert resp.json()["code"] == "invalid_batch_name"

        db.expire_all()
        assert db.get(Batch, batch.id).name == "原名"  # 失败不改名

    def test_rename_not_found_404(self, client):
        resp = client.patch("/api/batches/999999", json={"name": "新名"})
        assert resp.status_code == 404
        assert resp.json()["code"] == "batch_not_found"


# ---------- 对账自动挂载（parse 后自动 reconcile） ----------
class TestAutoReconcileOnParse:
    def test_parse_auto_reconcile_refreshes_status(self, client, db):
        """上传花名册 + 提交包（名单内 + 名单外 sid）→ parse → Student.status 直接
        刷成 present / missing / extra，无须手动调对账端点（修补卡核心验收）。"""
        batch_id = _upload_assignment(client)
        _upload_submissions(client, batch_id, {
            f"{S_IN}-张三.docx": _docx_bytes("完整实验报告正文，内容充实。"),
            f"{S_OUT}-编外同学.docx": _docx_bytes("名单外同学的提交。"),
        })
        _upload_roster(client, batch_id, [(S_IN, "张三"), (S_ROSTER_MISSING, "李四")])

        resp = client.post(f"/api/batches/{batch_id}/parse")
        assert resp.status_code == 200, resp.text
        assert resp.json()["students"] == 2  # 名单内 + 名单外（有 sid 都入库）

        # 关键断言：不调 GET /reconciliation，status 已由 parse 自动刷新
        students = {s.sid: s for s in db.query(Student).filter(Student.batch_id == batch_id)}
        assert students[S_IN].status == "present"
        assert students[S_ROSTER_MISSING].status == "missing"  # 对账补齐的缺交生
        assert students[S_OUT].status == "extra"               # 名单外（FR-07）
        # 花名册学生姓名以名册为准（李四由对账写入，非文件名派生）
        assert students[S_ROSTER_MISSING].name == "李四"

    def test_parse_without_roster_still_succeeds(self, client, db):
        """花名册缺席：parse 仍成功（roster_not_found 被吞），学生保持初始态。"""
        batch_id = _upload_assignment(client)
        _upload_submissions(client, batch_id, {
            f"{S_IN}-张三.docx": _docx_bytes("没有花名册也能解析入库。"),
        })

        resp = client.post(f"/api/batches/{batch_id}/parse")
        assert resp.status_code == 200, resp.text

        students = db.query(Student).filter(Student.batch_id == batch_id).all()
        assert len(students) == 1
        assert students[0].status == "roster_only"  # 未对账的初始态

    def test_start_plan_reparse_keeps_reconciled(self, client, db):
        """幂等重解析不回退对账结果：parse（自动对账）后再 parse 一次，status 保持。"""
        batch_id = _upload_assignment(client)
        _upload_submissions(client, batch_id, {
            f"{S_IN}-张三.docx": _docx_bytes("重复解析场景。"),
        })
        _upload_roster(client, batch_id, [(S_IN, "张三")])

        assert client.post(f"/api/batches/{batch_id}/parse").status_code == 200
        assert client.post(f"/api/batches/{batch_id}/parse").status_code == 200

        student = db.query(Student).filter(Student.batch_id == batch_id).one()
        assert student.status == "present"  # 二次解析的幂等对账结果一致
