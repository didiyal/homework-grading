"""集成测试：三材料上传 + 建批次门闩（Step 1 / FR-01~04）。

- AC-01 正向：.txt 作业要求上传成功；
- AC-01 反向：.doc 被拒，提示含 "docx"；
- FR-02：.zip 成功、.rar 被拒；FR-03：非 xlsx 花名册被拒；
- FR-04 门闩：三材料未齐建批次 → 400 且消息指明缺项；传齐 → 成功（AC-04）。

夹具（conftest.py）已把 data 目录指向 tmp_path、数据库换 SQLite 内存库，
不污染真实 data/ 与 MySQL。测试文件全部用真实字节现场生成：
- zip 用 zipfile 现场打包；xlsx 用 openpyxl 生成（含学号/姓名表头+两行数据）；
- .docx 本轮校验只看扩展名，直接用改后缀的 zip 字节充当（注释说明，Step 3
  引入 python-docx 解析时再换真 docx 生成）。
"""
from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook

from app.models import Batch


# ---------- 测试文件现场生成（真实字节） ----------

def make_zip_bytes() -> bytes:
    """现场打一个最小 zip（含一个雨课堂命名风格的作业文件）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("2023110101-张三@2026-11-15_10-00-00.docx", "fake docx content")
    return buf.getvalue()


def make_xlsx_bytes() -> bytes:
    """openpyxl 现场生成花名册：学号/姓名表头 + 两行数据。"""
    wb = Workbook()
    ws = wb.active
    ws.append(["学号", "姓名"])
    ws.append(["2023110101", "张三"])
    ws.append(["2023110102", "李四"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def upload(client, kind: str, filename: str, content: bytes, batch_id: int | None = None):
    """统一上传助手：multipart 表单，batch_id 可选。"""
    data = {"file": (filename, content)}
    if batch_id is not None:
        data["batch_id"] = (None, str(batch_id))
    return client.post(f"/api/uploads/{kind}", files=data)


# ---------- 上传格式校验（FR-01/02/03） ----------

def test_assignment_txt_ok(client):
    """AC-01 正向：.txt 作业要求上传成功，返回 ok/batch_id/file/size。"""
    resp = upload(client, "assignment", "作业要求.txt", "请按时提交".encode("utf-8"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["batch_id"] > 0
    assert body["file"].endswith("assignment.txt")
    assert body["size"] == len("请按时提交".encode("utf-8"))
    # 文件确实落盘
    assert (resp.json()["file"] or "").startswith("uploads/")


def test_assignment_docx_zip_bytes_ok(client):
    """校验只看扩展名：改后缀的 zip 充当 .docx 也能过（Step 3 解析层才看真格式）。"""
    resp = upload(client, "assignment", "作业要求.docx", make_zip_bytes())
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_assignment_doc_rejected_hint_docx(client):
    """AC-01 反向：.doc 被拒（415），提示里含 docx 等支持格式。"""
    resp = upload(client, "assignment", "老格式.doc", b"fake doc")
    assert resp.status_code == 415
    body = resp.json()
    assert body["ok"] is False
    assert "docx" in body["message"]
    assert body["message"].startswith("不支持的格式")


def test_submissions_zip_ok_and_rar_rejected(client):
    """FR-02：.zip 成功；.rar 被拒。"""
    ok = upload(client, "submissions", "提交包.zip", make_zip_bytes())
    assert ok.status_code == 200
    assert ok.json()["file"].endswith("submissions.zip")

    bad = upload(client, "submissions", "提交包.rar", b"Rar!\x00fake")
    assert bad.status_code == 415
    assert "zip" in bad.json()["message"]


def test_roster_non_xlsx_rejected(client):
    """FR-03（上传层）：非 xlsx 被拒（列校验在 Step 2 解析时做）。"""
    resp = upload(client, "roster", "花名册.csv", b"id,name\n")
    assert resp.status_code == 415
    assert "xlsx" in resp.json()["message"]


def test_roster_xlsx_ok(client):
    """FR-03 正向：真实 openpyxl 生成的 xlsx 上传成功。"""
    resp = upload(client, "roster", "花名册.xlsx", make_xlsx_bytes())
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["file"].endswith("roster.xlsx")


# ---------- 建批次门闩（FR-04 / AC-04） ----------

def test_create_batch_missing_materials_lists_each(client):
    """FR-04：未传齐三材料建批次 → 400，消息逐项指明缺了什么。"""
    # 只传作业要求
    up = upload(client, "assignment", "要求.md", "# 要求".encode("utf-8"))
    bid = up.json()["batch_id"]

    resp = client.post("/api/batches", json={"batch_id": bid})
    assert resp.status_code == 400
    body = resp.json()
    assert body["ok"] is False
    assert "缺少材料" in body["message"]
    assert "学生提交包" in body["message"]
    assert "花名册" in body["message"]
    assert "作业要求" not in body["message"]  # 已传的不报缺

    # 再传提交包，仍缺花名册
    upload(client, "submissions", "提交包.zip", make_zip_bytes(), batch_id=bid)
    resp2 = client.post("/api/batches", json={"batch_id": bid})
    assert resp2.status_code == 400
    assert "花名册" in resp2.json()["message"]
    assert "学生提交包" not in resp2.json()["message"]


def test_create_batch_success_when_all_uploaded(client):
    """AC-04：三材料传齐后建批次成功，返回 pending。"""
    up = upload(client, "assignment", "要求.txt", "text".encode("utf-8"))
    bid = up.json()["batch_id"]
    upload(client, "submissions", "提交包.zip", make_zip_bytes(), batch_id=bid)
    upload(client, "roster", "花名册.xlsx", make_xlsx_bytes(), batch_id=bid)

    resp = client.post("/api/batches", json={"batch_id": bid})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["batch_id"] == bid
    assert body["status"] == "pending"


def test_batch_overview_reflects_materials(client):
    """GET /api/batches/{id}：三材料有无随上传逐步点亮。"""
    up = upload(client, "assignment", "要求.txt", "text".encode("utf-8"))
    bid = up.json()["batch_id"]

    overview = client.get(f"/api/batches/{bid}").json()
    assert overview["materials"] == {
        "assignment": True, "submissions": False, "roster": False,
    }
    assert overview["status"] == "pending"

    upload(client, "roster", "花名册.xlsx", make_xlsx_bytes(), batch_id=bid)
    overview2 = client.get(f"/api/batches/{bid}").json()
    assert overview2["materials"]["roster"] is True


def test_create_batch_not_found(client):
    """不存在的批次 id → 404。"""
    resp = client.post("/api/batches", json={"batch_id": 999999})
    assert resp.status_code == 404


# ---------- 附属：同批次重传覆盖、批次挂载、404 ----------

def test_reupload_same_kind_overwrites(client):
    """同批次重传同类材料：覆盖同一落盘文件，路径不变。"""
    up1 = upload(client, "assignment", "v1.txt", "第一版".encode("utf-8"))
    bid = up1.json()["batch_id"]
    up2 = upload(client, "assignment", "v2.txt", "第二版".encode("utf-8"), batch_id=bid)
    assert up2.json()["batch_id"] == bid
    assert up2.json()["file"] == up1.json()["file"]


def test_upload_with_unknown_batch_id_404(client):
    """显式传不存在的 batch_id → 404。"""
    resp = upload(client, "assignment", "要求.txt", "x".encode("utf-8"), batch_id=888888)
    assert resp.status_code == 404


@pytest.mark.parametrize("kind,filename", [
    ("assignment", "作业.pdf"),
    ("submissions", "包.zip"),
    ("roster", "名册.XLSX"),  # 扩展名大小写不敏感
])
def test_files_actually_land_in_tmp_dir(client, tmp_path, kind, filename):
    """三材料落盘真实发生：tmp_path/uploads/{batch_id}/ 下有对应文件。"""
    content = {"assignment": b"pdf", "submissions": make_zip_bytes(), "roster": make_xlsx_bytes()}[kind]
    resp = upload(client, kind, filename, content)
    assert resp.status_code == 200
    batch_id = resp.json()["batch_id"]
    landed = list((tmp_path / "uploads" / str(batch_id)).glob("*"))
    assert landed, "上传后 tmp_path/uploads/{batch_id} 应有文件"


# ---------- v0.1.1 中间产物清理：换格式重传不留旧扩展名孤儿 ----------

def test_reupload_different_ext_removes_stale_file(client, db, tmp_path):
    """assignment.docx → assignment.pdf：旧扩展名文件被清，磁盘只剩新文件，DB 路径指向 .pdf。"""
    up1 = upload(client, "assignment", "作业要求.docx", b"first-docx-bytes")
    bid = up1.json()["batch_id"]
    up2 = upload(client, "assignment", "作业要求.pdf", b"second-pdf-bytes", batch_id=bid)
    assert up2.status_code == 200

    batch_dir = tmp_path / "uploads" / str(bid)
    assert sorted(p.name for p in batch_dir.iterdir()) == ["assignment.pdf"]
    assert (batch_dir / "assignment.pdf").read_bytes() == b"second-pdf-bytes"

    db.expire_all()
    assert db.get(Batch, bid).assignment_file_path == f"uploads/{bid}/assignment.pdf"


def test_reupload_same_ext_keeps_single_latest_file(client, tmp_path):
    """assignment.docx → assignment.docx：仍只有一份，内容为最新一次上传。"""
    up1 = upload(client, "assignment", "v1.docx", b"old-bytes")
    bid = up1.json()["batch_id"]
    up2 = upload(client, "assignment", "v2.docx", b"new-bytes", batch_id=bid)
    assert up2.status_code == 200

    batch_dir = tmp_path / "uploads" / str(bid)
    assert sorted(p.name for p in batch_dir.iterdir()) == ["assignment.docx"]
    assert (batch_dir / "assignment.docx").read_bytes() == b"new-bytes"


def test_parse_rejected_while_running_then_recovers(client, db):
    """running 批次禁止重新解析（parse 前清空 _extracted 会与批改线程并发读冲突）→ 409；
    置回 pending 后放行（证明状态门不是永久锁死）。"""
    up = upload(client, "assignment", "要求.txt", "要求".encode("utf-8"))
    bid = up.json()["batch_id"]
    upload(client, "submissions", "提交包.zip", make_zip_bytes(), batch_id=bid)

    db.expire_all()
    db.get(Batch, bid).status = "running"
    db.commit()

    resp = client.post(f"/api/batches/{bid}/parse")
    assert resp.status_code == 409
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "batch_already_running"
    assert "禁止重新解析" in body["message"]

    # 状态门不是永久锁死：置回 pending 后可正常解析
    db.expire_all()
    db.get(Batch, bid).status = "pending"
    db.commit()
    resp2 = client.post(f"/api/batches/{bid}/parse")
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["parsed"] == 1
