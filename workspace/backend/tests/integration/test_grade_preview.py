# -*- coding: utf-8 -*-
"""P-022 作业预览（只读复核）集成测试。

覆盖：
- docx 有正文：text 含正文标记、text_len 为全文真实长度、images=[]；
- docx 含内嵌 png：images 1 条、媒体端点 200 / Content-Type image/* / 字节一致；
- 只读性：预览前后 _extracted 目录树 + mtime 快照不变、DB 行数不变、SQL 无 DML；
- 穿越/非法媒体名：../、%2e%2e%2f、非图片后缀一律 4xx；
- 404：无 Submission（submission_missing）、提交文件缺失（submission_file_missing）。

构造方式：client/db 走 tests/conftest.py 的隔离 data 目录 + SQLite 内存库，
docx 用 python-docx 现场生成（与生产 parse 管线同格式）。
"""
from __future__ import annotations

import base64
import os
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import pytest
from docx import Document
from sqlalchemy import event

from app.models import Batch, Grade, GradeRevision, Student, Submission

# 1x1 PNG（python-docx add_picture 可直接识别；同时作为媒体端点字节比对基准）
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

SID = "202380010808"
NAME = "覃祯獒"
DOCX_NAME = f"{SID}-{NAME}@20251123#软件工程实验报告.docx"


def _make_docx(path: Path, paragraphs: list[str], with_png: bool = False) -> None:
    """生成真实 docx：正文段落（可选内嵌 1px png）。"""
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if with_png:
        doc.add_picture(BytesIO(PNG_1PX))
    doc.save(str(path))


def _seed(
    db,
    tmp_path: Path,
    *,
    paragraphs: list[str] | None = None,
    with_png: bool = False,
    with_media: bool = False,
    with_submission: bool = True,
    file_missing: bool = False,
):
    """插库构造一名学生 + Grade + 提交文件，返回 (batch_id, grade_id, extracted, file_path)。"""
    batch = Batch(name="预览测试批次", status="done")
    db.add(batch)
    db.flush()

    student = Student(batch_id=batch.id, sid=SID, name=NAME, status="present")
    db.add(student)
    db.flush()

    extracted = tmp_path / "uploads" / str(batch.id) / "_extracted"
    extracted.mkdir(parents=True, exist_ok=True)
    file_path = extracted / DOCX_NAME
    if with_submission and not file_missing:
        _make_docx(file_path, paragraphs or ["研究报告"], with_png=with_png)
    if with_submission:
        db.add(
            Submission(
                student_id=student.id,
                file_path=f"uploads/{batch.id}/_extracted/{DOCX_NAME}",
                ext=".docx",
                text_len=2000,
            )
        )
    if with_media:
        (extracted / f"{file_path.stem}-media-1.png").write_bytes(PNG_1PX)

    grade = Grade(
        student_id=student.id,
        machine_score=60,
        final_score=60,
        doc_status="有报告·无仓库地址",
        abnormal_notes='["文档判定:有报告·无仓库地址"]',
        status="done",
    )
    db.add(grade)
    db.commit()
    return batch.id, grade.id, extracted, file_path


def _snapshot_tree(root: Path) -> dict[str, tuple[int, int]]:
    """目录树 + mtime 快照：相对路径 → (size, st_mtime_ns)；目录也入快照。"""
    snap: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames:
            p = Path(dirpath) / name
            snap[str(p.relative_to(root)) + "/"] = (0, p.stat().st_mtime_ns)
        for name in filenames:
            p = Path(dirpath) / name
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns)
    return snap


def _db_counts(db) -> dict[str, int]:
    return {
        "batches": db.query(Batch).count(),
        "students": db.query(Student).count(),
        "submissions": db.query(Submission).count(),
        "grades": db.query(Grade).count(),
        "revisions": db.query(GradeRevision).count(),
    }


class TestGradePreview:
    def test_preview_docx_text_and_meta(self, client, db, tmp_path):
        paragraphs = ["软件工程实验报告", "正文标记-PREVIEW-MARKER-2026", "仓库地址：未填写"]
        _, grade_id, _, _ = _seed(db, tmp_path, paragraphs=paragraphs)

        resp = client.get(f"/api/grades/{grade_id}/preview")
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["ok"] is True
        assert data["grade_id"] == grade_id
        assert data["sid"] == SID and data["name"] == NAME
        assert data["file_name"] == DOCX_NAME
        assert data["ext"] == ".docx"
        expected = "\n".join(paragraphs)
        assert data["text"] == expected
        assert data["text_len"] == len(expected)
        assert data["truncated"] is False
        assert data["parse_note"] is None
        assert data["doc_status"] == "有报告·无仓库地址"
        assert data["images"] == []

    def test_preview_text_truncated_at_60000(self, client, db, tmp_path):
        """超过 60000 字符：text 截断但 text_len 给全文真实长度。"""
        long_text = "长" * 60050
        _, grade_id, _, _ = _seed(db, tmp_path, paragraphs=[long_text])
        resp = client.get(f"/api/grades/{grade_id}/preview")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["truncated"] is True
        assert len(data["text"]) == 60000
        assert data["text_len"] == 60050
        assert data["text"] == long_text[:60000]

    def test_preview_embedded_png_and_media_endpoint(self, client, db, tmp_path):
        _, grade_id, extracted, file_path = _seed(
            db, tmp_path, paragraphs=["含运行截图报告"], with_png=True, with_media=True
        )
        media_name = f"{file_path.stem}-media-1.png"

        resp = client.get(f"/api/grades/{grade_id}/preview")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(data["images"]) == 1
        assert data["images"][0]["name"] == media_name
        assert data["images"][0]["url"].startswith(f"/api/grades/{grade_id}/media/")

        media = client.get(data["images"][0]["url"])
        assert media.status_code == 200, media.text
        assert media.headers["content-type"].startswith("image/")
        assert media.content == PNG_1PX
        assert (extracted / media_name).read_bytes() == PNG_1PX

    def test_preview_is_readonly(self, client, db, tmp_path):
        """只读铁律：目录树 mtime 不变、DB 行数不变、SQL 事件无 DML。"""
        _, grade_id, extracted, _ = _seed(
            db, tmp_path, paragraphs=["只读性检查报告"], with_png=True, with_media=True
        )
        before_tree = _snapshot_tree(extracted)
        before_counts = _db_counts(db)

        engine = db.get_bind()
        statements: list[str] = []

        def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", _before_cursor_execute)
        try:
            resp = client.get(f"/api/grades/{grade_id}/preview")
        finally:
            event.remove(engine, "before_cursor_execute", _before_cursor_execute)
        assert resp.status_code == 200, resp.text

        dml = [
            s for s in statements
            if re.match(r"^\s*(INSERT|UPDATE|DELETE|REPLACE)\b", s, re.I)
        ]
        assert dml == [], f"预览触发了写库 SQL: {dml}"
        assert _db_counts(db) == before_counts
        assert _snapshot_tree(extracted) == before_tree

    @pytest.mark.parametrize(
        "url_suffix",
        [
            "..%2Fsecret.png",
            "%2e%2e%2fsecret.png",
            "%2e%2e",
        ],
    )
    def test_media_rejects_traversal_names(self, client, db, tmp_path, url_suffix):
        _, grade_id, _, _ = _seed(db, tmp_path, with_media=True)
        resp = client.get(f"/api/grades/{grade_id}/media/{url_suffix}")
        assert 400 <= resp.status_code < 500, resp.text

    def test_media_rejects_non_image_suffix(self, client, db, tmp_path):
        _, grade_id, _, file_path = _seed(db, tmp_path, with_media=True)
        bad_name = f"{file_path.stem}-media-1.txt"
        resp = client.get(f"/api/grades/{grade_id}/media/{quote(bad_name)}")
        assert resp.status_code == 400, resp.text
        assert resp.json()["code"] == "invalid_media_name"

    def test_media_valid_name_not_found_404(self, client, db, tmp_path):
        _, grade_id, _, file_path = _seed(db, tmp_path, with_media=True)
        missing = f"{file_path.stem}-media-99.png"
        resp = client.get(f"/api/grades/{grade_id}/media/{quote(missing)}")
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "media_not_found"

    def test_preview_no_submission_404(self, client, db, tmp_path):
        _, grade_id, _, _ = _seed(db, tmp_path, with_submission=False)
        resp = client.get(f"/api/grades/{grade_id}/preview")
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "submission_missing"

    def test_preview_submission_file_missing_404(self, client, db, tmp_path):
        _, grade_id, _, _ = _seed(db, tmp_path, file_missing=True)
        resp = client.get(f"/api/grades/{grade_id}/preview")
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "submission_file_missing"
