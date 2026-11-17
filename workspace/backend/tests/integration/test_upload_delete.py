"""集成测试：单材料删除端点 DELETE /api/uploads/{batch_id}/{kind}（2026-11-17 修补）。

覆盖：
- 三 kind 删除成功：路径字段清空 + 磁盘文件删除 + roster 连带删 Roster/RosterStudent 行；
- submissions 删除连带清 _extracted/ 解压目录；
- running 批次 409 禁删（批改中删材料会崩管线）；
- 404：批次不存在；
- 400：非法 kind；
- 幂等：文件已不存在 / 路径已空时重复删除仍 200 ok。

夹具（tests/conftest.py）已把 data 目录指向 tmp_path、数据库换 SQLite 内存库。
"""
from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook

from app.models import Batch, Roster, RosterStudent

from .test_uploads import make_xlsx_bytes, make_zip_bytes, upload


def _mk_extracted_dir(tmp_path, batch_id: int) -> None:
    """现场造一个 _extracted/ 解压产物目录（模拟 parse 后的落盘状态）。"""
    extracted = tmp_path / "uploads" / str(batch_id) / "_extracted"
    extracted.mkdir(parents=True, exist_ok=True)
    (extracted / "2023110101-张三.docx").write_text("fake docx", encoding="utf-8")


def test_delete_assignment_success(client, db, tmp_path):
    """删除作业要求：路径清空 + 磁盘文件删除。"""
    up = upload(client, "assignment", "要求.txt", "text".encode("utf-8"))
    bid = up.json()["batch_id"]
    rel = up.json()["file"]
    assert (tmp_path / rel).is_file()

    resp = client.delete(f"/api/uploads/{bid}/assignment")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"ok": True, "batch_id": bid, "kind": "assignment", "removed": True}

    db.expire_all()
    batch = db.get(Batch, bid)
    assert batch.assignment_file_path is None
    assert not (tmp_path / rel).exists()
    # 其余材料不受影响
    assert batch.submissions_zip_path is None  # 本来就没传
    overview = client.get(f"/api/batches/{bid}").json()
    assert overview["materials"] == {"assignment": False, "submissions": False, "roster": False}


def test_delete_submissions_removes_extracted_dir(client, db, tmp_path):
    """删除提交包：zip 文件删除 + _extracted/ 解压目录连带清。"""
    up = upload(client, "submissions", "提交包.zip", make_zip_bytes())
    bid = up.json()["batch_id"]
    rel = up.json()["file"]
    _mk_extracted_dir(tmp_path, bid)
    assert (tmp_path / rel).is_file()
    assert (tmp_path / "uploads" / str(bid) / "_extracted").is_dir()

    resp = client.delete(f"/api/uploads/{bid}/submissions")
    assert resp.status_code == 200
    assert resp.json()["kind"] == "submissions"

    db.expire_all()
    batch = db.get(Batch, bid)
    assert batch.submissions_zip_path is None
    assert not (tmp_path / rel).exists()
    assert not (tmp_path / "uploads" / str(bid) / "_extracted").exists()


def test_delete_roster_cascades_records(client, db, tmp_path):
    """删除花名册：Roster 行删（RosterStudent 级联）+ Batch.roster_path 清空 + 文件删。

    注：上传只建 Roster 行，RosterStudent 在 Step 2 解析时生成——测试里手工补一行。
    """
    up = upload(client, "roster", "花名册.xlsx", make_xlsx_bytes())
    bid = up.json()["batch_id"]
    rel = up.json()["file"]

    db.expire_all()
    roster = db.query(Roster).filter(Roster.batch_id == bid).one()
    roster_id = roster.id
    db.add(RosterStudent(roster_id=roster_id, sid="2023110101", name="张三"))
    db.commit()
    assert db.query(RosterStudent).filter(RosterStudent.roster_id == roster_id).count() == 1

    resp = client.delete(f"/api/uploads/{bid}/roster")
    assert resp.status_code == 200
    assert resp.json()["kind"] == "roster"

    db.expire_all()
    assert db.get(Batch, bid).roster_path is None
    assert db.query(Roster).filter(Roster.batch_id == bid).count() == 0
    assert db.query(RosterStudent).filter(RosterStudent.roster_id == roster_id).count() == 0
    assert not (tmp_path / rel).exists()


def test_delete_running_batch_409(client, db):
    """running 批次禁删材料（批改中删了会崩管线）→ 409 batch_already_running。"""
    up = upload(client, "assignment", "要求.txt", "x".encode("utf-8"))
    bid = up.json()["batch_id"]
    db.expire_all()
    db.get(Batch, bid).status = "running"
    db.commit()

    resp = client.delete(f"/api/uploads/{bid}/assignment")
    assert resp.status_code == 409
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "batch_already_running"
    # 路径未被清掉（拒绝生效）
    db.expire_all()
    assert db.get(Batch, bid).assignment_file_path is not None


def test_delete_not_found(client):
    """不存在的批次 → 404。"""
    resp = client.delete("/api/uploads/999999/assignment")
    assert resp.status_code == 404
    assert resp.json()["code"] == "batch_not_found"


def test_delete_invalid_kind_400(client):
    """非法 kind → 400 invalid_kind。"""
    up = upload(client, "assignment", "要求.txt", "x".encode("utf-8"))
    bid = up.json()["batch_id"]
    resp = client.delete(f"/api/uploads/{bid}/homework")
    assert resp.status_code == 400
    assert resp.json()["code"] == "invalid_kind"


def test_delete_idempotent_when_file_missing(client, db, tmp_path):
    """幂等：磁盘文件被外部删掉后再调删除端点仍 200 ok，路径照常清空。"""
    up = upload(client, "assignment", "要求.txt", "x".encode("utf-8"))
    bid = up.json()["batch_id"]
    rel = up.json()["file"]
    (tmp_path / rel).unlink()  # 模拟文件已丢

    resp = client.delete(f"/api/uploads/{bid}/assignment")
    assert resp.status_code == 200
    assert resp.json()["removed"] is True
    db.expire_all()
    assert db.get(Batch, bid).assignment_file_path is None


def test_delete_idempotent_repeat(client, db):
    """幂等：同一 kind 连删两次，第二次（路径已空）仍 200 ok。"""
    up = upload(client, "submissions", "提交包.zip", make_zip_bytes())
    bid = up.json()["batch_id"]

    first = client.delete(f"/api/uploads/{bid}/submissions")
    assert first.status_code == 200
    second = client.delete(f"/api/uploads/{bid}/submissions")
    assert second.status_code == 200
    assert second.json()["removed"] is True


def test_delete_then_reupload_and_gate(client):
    """修补场景闭环：删材料 → 槽位变可传（materials false）→ 重传 → 门闩可通过。"""
    up_a = upload(client, "assignment", "要求v1.txt", "v1".encode("utf-8"))
    bid = up_a.json()["batch_id"]
    upload(client, "submissions", "提交包.zip", make_zip_bytes(), batch_id=bid)
    upload(client, "roster", "花名册.xlsx", make_xlsx_bytes(), batch_id=bid)

    # 删掉作业要求后 materials.assignment 熄灭
    assert client.delete(f"/api/uploads/{bid}/assignment").status_code == 200
    overview = client.get(f"/api/batches/{bid}").json()
    assert overview["materials"]["assignment"] is False

    # 重传 → 点亮 → 门闩放行
    up2 = upload(client, "assignment", "要求v2.txt", "v2".encode("utf-8"), batch_id=bid)
    assert up2.status_code == 200
    gate = client.post("/api/batches", json={"batch_id": bid})
    assert gate.status_code == 200
    assert gate.json()["status"] == "pending"


@pytest.mark.parametrize("kind", ["assignment", "submissions", "roster"])
def test_delete_done_batch_all_kinds_ok(client, db, kind):
    """done 批次可删任一材料（老师改材料重批是合理路径）。"""
    content = {
        "assignment": b"pdf",
        "submissions": make_zip_bytes(),
        "roster": make_xlsx_bytes(),
    }[kind]
    filename = {
        "assignment": "要求.pdf",
        "submissions": "提交包.zip",
        "roster": "花名册.xlsx",
    }[kind]
    up = upload(client, kind, filename, content)
    bid = up.json()["batch_id"]
    db.expire_all()
    db.get(Batch, bid).status = "done"
    db.commit()

    resp = client.delete(f"/api/uploads/{bid}/{kind}")
    assert resp.status_code == 200
    assert resp.json()["removed"] is True
