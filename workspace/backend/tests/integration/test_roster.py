"""集成测试：花名册解析 + 对账（Step 2 / FR-05/06/07，AC-03/05）。

- 预览：openpyxl 现场生成合法花名册上传 → GET /api/rosters/{id} 返回 5 人；
- 反向：缺「姓名」列 → 400 且消息含「姓名」（FR-03 报具体缺的列）；
- 对账：5 人名册 + 3 个已交（直插 Student/Submission 模拟 Step 3 parse_zip
  入库后的数据形态）→ present=3 / missing=2（AC-05，花名册唯一基准 FR-06）；
- 名单外：1 个名单外 sid → extra 单列，缺交数不受影响（FR-07）；
- 前导零：学号 "0023" 解析后仍为 "0023"（sid 按文本读）。

夹具（conftest.py）：data 目录 → tmp_path，数据库 → 每测试独立 SQLite 内存库，
不碰真实 MySQL；db 夹具与 client 共享同一内存库，可直插 ORM 记录。
"""
from __future__ import annotations

import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.models import Batch, Student, Submission
from app.services.reconciliation import persist_reconciliation


# ---------- 测试文件现场生成（真实字节） ----------

def make_roster_xlsx(rows: list[tuple[str, str]], header: list = ("学号", "姓名")) -> bytes:
    """openpyxl 现场生成花名册：表头 + 数据行（学号一律按文本写，保前导零）。"""
    wb = Workbook()
    ws = wb.active
    ws.append(list(header))
    for sid, name in rows:
        cell = ws.cell(row=ws.max_row + 1, column=1)
        cell.value = sid  # 文本写入（openpyxl str 即文本，不丢前导零）
        ws.cell(row=ws.max_row, column=2).value = name
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def upload_roster(client: TestClient, content: bytes, filename: str = "花名册.xlsx",
                  batch_id: int | None = None):
    """上传花名册助手（multipart）。"""
    data = {"file": (filename, content)}
    if batch_id is not None:
        data["batch_id"] = (None, str(batch_id))
    return client.post("/api/uploads/roster", files=data)


def seed_batch_with_roster(client: TestClient, rows: list[tuple[str, str]]) -> tuple[int, int]:
    """建批次并传花名册，返回 (batch_id, roster_id)。"""
    up = upload_roster(client, make_roster_xlsx(rows))
    assert up.status_code == 200
    body = up.json()
    return body["batch_id"], body["roster_id"]


def seed_submitted(db, batch_id: int, sid: str, name: str, fname: str = "作业.docx") -> None:
    """直插一个「已交」学生 + 提交记录（模拟 Step 3 parse_zip 入库后的形态）。"""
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


# ---------- 名单预览（FR-05 / AC-03 正向） ----------

def test_roster_preview_returns_five_students(client):
    """AC-03/05 正向：5 行合法花名册 → 预览返回 5 人（总数 + 学号姓名列表）。"""
    rows = [(f"202311010{i}", name) for i, name in
            enumerate(["张三", "李四", "王五", "赵六", "钱七"], start=1)]
    batch_id, roster_id = seed_batch_with_roster(client, rows)

    resp = client.get(f"/api/rosters/{roster_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["total"] == 5
    assert len(body["students"]) == 5
    assert body["students"][0] == {"sid": "2023110101", "name": "张三"}
    assert body["batch_id"] == batch_id


def test_roster_preview_keeps_leading_zero(client):
    """学号前导零保留（sid 按文本读，不转数字）。"""
    _, roster_id = seed_batch_with_roster(client, [("0023", "零头同学")])

    body = client.get(f"/api/rosters/{roster_id}").json()
    assert body["students"][0]["sid"] == "0023"
    assert body["total"] == 1


def test_roster_preview_header_not_in_first_row(client):
    """表头不在第一行（前面有空行/标题行）也能自动定位（前 5 行内）。"""
    wb = Workbook()
    ws = wb.active
    ws.append(["某某课程花名册（2026 秋）"])  # 第 1 行标题
    ws.append([])                             # 第 2 行空行
    ws.append(["学号", "姓名"])               # 第 3 行才是表头
    for i in range(1, 4):
        ws.append([f"202311010{i}", f"学生{i}"])
    buf = io.BytesIO()
    wb.save(buf)

    up = upload_roster(client, buf.getvalue())
    roster_id = up.json()["roster_id"]
    body = client.get(f"/api/rosters/{roster_id}").json()
    assert body["total"] == 3
    assert body["students"][2] == {"sid": "2023110103", "name": "学生3"}


def test_roster_preview_skips_blank_rows(client):
    """中间夹空行/全空白行：跳过不计入名单。"""
    wb = Workbook()
    ws = wb.active
    ws.append(["学号", "姓名"])
    ws.append(["2023110101", "张三"])
    ws.append([None, None])           # 全空行
    ws.append(["2023110102", "李四"])
    buf = io.BytesIO()
    wb.save(buf)

    up = upload_roster(client, buf.getvalue())
    body = client.get(f"/api/rosters/{up.json()['roster_id']}").json()
    assert body["total"] == 2


# ---------- 缺列反向（FR-03 / AC-03 反向） ----------

def test_roster_missing_name_column_400_with_message(client):
    """缺「姓名」列 → 400，消息含「姓名」（FR-03 报具体缺的列名）。"""
    up = upload_roster(client, make_roster_xlsx(
        [("2023110101", "张三")], header=("学号", "联系方式")))
    assert up.status_code == 200  # 上传层只看扩展名，能过
    roster_id = up.json()["roster_id"]

    resp = client.get(f"/api/rosters/{roster_id}")
    assert resp.status_code == 400
    body = resp.json()
    assert body["ok"] is False
    assert "姓名" in body["message"]
    assert "花名册缺少列" in body["message"]
    assert "学号" not in body["message"].replace("花名册缺少列: ", "")  # 缺的只是姓名


def test_roster_missing_both_columns_400(client):
    """「学号」「姓名」都没有 → 400，消息同时报两列。"""
    up = upload_roster(client, make_roster_xlsx(
        [("2023110101", "张三")], header=("序号", "内容")))
    roster_id = up.json()["roster_id"]

    resp = client.get(f"/api/rosters/{roster_id}")
    assert resp.status_code == 400
    assert "学号" in resp.json()["message"]
    assert "姓名" in resp.json()["message"]


def test_roster_empty_data_400(client):
    """只有表头没有数据行 → 400「花名册无有效学生数据」。"""
    up = upload_roster(client, make_roster_xlsx([]))
    roster_id = up.json()["roster_id"]

    resp = client.get(f"/api/rosters/{roster_id}")
    assert resp.status_code == 400
    assert "无有效学生数据" in resp.json()["message"]


def test_roster_preview_not_found_404(client):
    """不存在的 roster_id → 404。"""
    resp = client.get("/api/rosters/999999")
    assert resp.status_code == 404


# ---------- 对账（FR-06 / AC-05） ----------

ROSTER_5 = [(f"202311010{i}", n) for i, n in
            enumerate(["张三", "李四", "王五", "赵六", "钱七"], start=1)]


def test_reconciliation_present3_missing2(client, db):
    """AC-05：5 人名册 + 3 人已交 → present=3 / missing=2（花名册唯一基准）。"""
    batch_id, _ = seed_batch_with_roster(client, ROSTER_5)
    # 直插 3 个已交学生（张三/王五/钱七），模拟 Step 3 parse_zip 入库
    seed_submitted(db, batch_id, "2023110101", "张三")
    seed_submitted(db, batch_id, "2023110103", "王五")
    seed_submitted(db, batch_id, "2023110105", "钱七")

    resp = client.get(f"/api/batches/{batch_id}/reconciliation")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["total"] == 5

    # P-021：GET 只读；以下「结果落库」断言改由显式写路径承接（断言本身不变）
    persist_reconciliation(db, batch_id)

    present_sids = [s["sid"] for s in body["present"]]
    missing_sids = [s["sid"] for s in body["missing"]]
    assert sorted(present_sids) == ["2023110101", "2023110103", "2023110105"]
    assert sorted(missing_sids) == ["2023110102", "2023110104"]
    assert len(body["present"]) == 3
    assert len(body["missing"]) == 2
    assert body["extra"] == []

    # 对账结果落库：Student 补齐名单 + status 刷新
    students = {s.sid: s for s in db.query(Student).filter(Student.batch_id == batch_id)}
    assert set(students) == {sid for sid, _ in ROSTER_5}
    assert students["2023110101"].status == "present"
    assert students["2023110102"].status == "missing"


def test_reconciliation_extra_not_counted_missing(client, db):
    """FR-07：名单外提交 → extra 单列；缺交数不受影响（仍按花名册算 2）。"""
    batch_id, _ = seed_batch_with_roster(client, ROSTER_5)
    seed_submitted(db, batch_id, "2023110101", "张三")
    seed_submitted(db, batch_id, "2023110102", "李四")
    seed_submitted(db, batch_id, "2023110103", "王五")
    # 名单外：sid 不在花名册，zip 文件名临时名
    seed_submitted(db, batch_id, "9999999999", "编外人员",
                   fname="9999999999-编外人员@2026-11-15.docx")

    resp = client.get(f"/api/batches/{batch_id}/reconciliation")
    assert resp.status_code == 200
    body = resp.json()

    # P-021：GET 只读；以下「status=extra」落库断言改由显式写路径承接
    persist_reconciliation(db, batch_id)

    # extra 单列，含学号/姓名/来源文件
    assert len(body["extra"]) == 1
    extra = body["extra"][0]
    assert extra["sid"] == "9999999999"
    assert extra["name"] == "编外人员"
    assert extra["file"].endswith(".docx")

    # 缺交统计不受名单外影响：花名册 5 - 已交(名册内 3) = missing 2
    assert len(body["present"]) == 3
    assert len(body["missing"]) == 2
    missing_sids = {s["sid"] for s in body["missing"]}
    assert missing_sids == {"2023110104", "2023110105"}

    # 名单外学生：Student 行保留但 status 标 extra，不计入名单/缺交组
    extra_row = db.query(Student).filter(
        Student.batch_id == batch_id, Student.sid == "9999999999"
    ).one()
    assert extra_row.status == "extra"


def test_reconciliation_idempotent_repeat_call(client, db):
    """重复对账幂等：Student 不重复插入，结果一致。"""
    batch_id, _ = seed_batch_with_roster(client, ROSTER_5)
    seed_submitted(db, batch_id, "2023110101", "张三")

    first = client.get(f"/api/batches/{batch_id}/reconciliation").json()
    second = client.get(f"/api/batches/{batch_id}/reconciliation").json()
    assert first["present"] == second["present"]
    assert first["missing"] == second["missing"]
    # P-021：GET 只读；幂等写路径显式调用两次（断言本身不变）
    persist_reconciliation(db, batch_id)
    persist_reconciliation(db, batch_id)
    assert db.query(Student).filter(Student.batch_id == batch_id).count() == 5


def test_reconciliation_without_submissions_all_missing(client):
    """无人已交 → 全员 missing，present/extra 为空。"""
    batch_id, _ = seed_batch_with_roster(client, ROSTER_5)

    body = client.get(f"/api/batches/{batch_id}/reconciliation").json()
    assert len(body["missing"]) == 5
    assert body["present"] == []
    assert body["extra"] == []


def test_reconciliation_batch_not_found_404(client):
    """不存在的批次 → 404。"""
    resp = client.get("/api/batches/999999/reconciliation")
    assert resp.status_code == 404


def test_reconciliation_batch_without_roster_404(client, db):
    """批次存在但没传花名册 → 404（对账无从谈起）。"""
    batch = Batch(name="无花名册批次")
    db.add(batch)
    db.commit()

    resp = client.get(f"/api/batches/{batch.id}/reconciliation")
    assert resp.status_code == 404
    assert "花名册" in resp.json()["message"]
