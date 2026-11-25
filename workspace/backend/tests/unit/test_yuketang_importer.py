# -*- coding: utf-8 -*-
"""雨课堂导入管线单测（v0.2.0 Step 4，L3 轨迹级，test_planner 同款方法）。

全 mock 零真接口：api 六端点全部经 ImportServices 注入 fixtures 假数据，
下载注入假流（必要时真 docx 字节喂真 parse_and_persist 走全链路）。
覆盖：
- importer 轨迹断言（按步名等值：build_assignment → build_roster → download(n)
  → zip_done → parse → pending）；
- 三材料内容断言：assignment.docx 能被 python-docx 读回且含考题文本；
  roster.xlsx 能被 openpyxl 读回且列名与 parse_roster 解析兼容；
  zip 内文件名 = 学号-姓名@提交时间#原名.ext（homework-statistics 同款约定）；
- 防重复门：同 (classroom, exam) 非 failed → 409；failed 后可重发；
  进程内 _IMPORTS 存活 → 409；
- 进度断言：imported x/N 推进（阻塞式下载精确定位中间态）、失败 error 透出
  （P-021：failed 可自救——重发不挡）；
- 端点接线：POST /import 门与委托、GET /import/{id}/progress 读法、HTTP 全链路。
"""
from __future__ import annotations

import io
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.engine.planner.fixed import parse_and_persist as _real_parse_and_persist
from app.engine.tools.roster import parse_roster
from app.errors import AppError
from app.integrations.yuketang import api as ykt_api
from app.integrations.yuketang import importer
from app.main import app
from app.models import Base, Batch, BatchStat, Roster, Student, Submission
from tests.unit.ykt_common import load_fixture, make_session_row, patch_fixed_key

CLASSROOM_ID = 910001
EXAM_ID = 920001

# fixture 三生学号（tests/fixtures/yuketang/subj_user_list_page*.json）
SID_A, SID_B, SID_C = "202400000001", "202400000002", "202400000003"


# ======================================================================
# 夹具与假件
# ======================================================================

@pytest.fixture()
def unit_db():
    """独立 SQLite 内存库（StaticPool 共享单连接）：(session, sessionmaker)。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    session = S()
    yield session, S
    session.close()
    engine.dispose()


@pytest.fixture()
def unit_storage(tmp_path, monkeypatch):
    """材料落盘隔离到 tmp_path（conftest client 同款 patch 面）。"""
    monkeypatch.setattr(
        "app.services.storage.get_settings", lambda: SimpleNamespace(data_dir=str(tmp_path))
    )
    return tmp_path


@pytest.fixture(autouse=True)
def _clean_imports():
    """防串测：前后清空进程内导入注册表。"""
    importer._IMPORTS.clear()
    yield
    importer._IMPORTS.clear()


class DummyClient:
    """YuketangClient 替身：上下文管理器协议齐（业务调用全走注入 fake）。"""

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def close(self):
        pass


def _models_from_fixtures():
    """fixtures → api pydantic 模型（test_yuketang_api 同款装配）。"""
    problems = [
        ykt_api.SubjectProblem.model_validate(p)
        for p in load_fixture("subj_problem_list.json")["data"]["problem_list"]
    ]
    users = [
        ykt_api.SubjectUser.model_validate(u)
        for u in load_fixture("subj_user_list_page1.json")["data"]["user_exercise_list"]
    ] + [
        ykt_api.SubjectUser.model_validate(u)
        for u in load_fixture("subj_user_list_page2.json")["data"]["user_exercise_list"]
    ]
    members = [
        ykt_api.StudentMember.model_validate(r)
        for r in load_fixture("page_students_page1.json")["data"]["results"]
    ] + [
        ykt_api.StudentMember.model_validate(r)
        for r in load_fixture("page_students_page2.json")["data"]["results"]
    ]
    courses = [
        ykt_api.Course.model_validate(c)
        for c in load_fixture("courses_list.json")["data"]["list"]
    ]
    activities = [
        ykt_api.Activity.model_validate(a)
        for a in load_fixture("teach_log.json")["data"]["activities"]
    ]
    return problems, users, members, courses, activities


def _attachment_url(user_id: int, idx: int, name: str) -> str:
    return f"https://example.invalid/att/{user_id}/{idx}/{name}"


def _detail_from_subj_result(subj_result: dict) -> ykt_api.CorrectionDetail:
    """api.correction 同款拍平：subj_result.raw → CorrectionDetail（attachments=list）。"""
    raw = subj_result.get("attachments") or {}
    files = raw.get("filelist") or [] if isinstance(raw, dict) else []
    return ykt_api.CorrectionDetail(
        content=subj_result.get("content"),
        attachments=[ykt_api.AttachmentFile.model_validate(f) for f in files],
    )


def _correction_detail(user_id: int, file_names: list[str]) -> ykt_api.CorrectionDetail:
    """构造单生 correction 详情（附件 URL 由 _attachment_url 确定性生成）。"""
    return _detail_from_subj_result({
        "content": "",
        "attachments": {
            "filelist": [
                {
                    "fileType": name.rsplit(".", 1)[-1],
                    "fileName": name,
                    "fileSize": "0.1MB",
                    "fileUrl": _attachment_url(user_id, i, name),
                    "fileID": 960000 + user_id % 1000 * 10 + i,
                }
                for i, name in enumerate(file_names)
            ]
        },
    })


# 附件清单：甲=卡 1 fixture 原件 1 份；乙=1 份；丙=2 份（多附件全进 zip）
CORRECTION_FILES: dict[int, list[str]] = {
    940001: ["202400000001-测试学生甲-软件工程实验一.docx"],
    940002: ["实验报告-乙.docx"],
    940003: ["运行截图1.png", "源代码.zip"],
}


def _fixture_correction(user_id: int):
    """940001 用卡 1 既有 fixture；其余按 CORRECTION_FILES 内联假数据。"""
    if user_id == 940001:
        return _detail_from_subj_result(load_fixture("correction.json")["data"]["subj_result"])
    return _correction_detail(user_id, CORRECTION_FILES[user_id])


def _attachment_plan() -> dict[int, list[tuple[str, str]]]:
    """user_id → [(fileUrl, fileName)]（甲的 URL 取 fixture 原件，其余确定性生成）。"""
    return {
        user_id: [(att.fileUrl, att.fileName) for att in _fixture_correction(user_id).attachments]
        for user_id in CORRECTION_FILES
    }


def _docx_bytes(text: str) -> bytes:
    """真 docx 字节（真 parse_and_persist 链路用 python-docx 生成）。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _real_docx_blobs() -> dict[str, bytes]:
    """url → 真 docx 字节（附件文件名带学号语义，正文带可断言文本）。"""
    return {
        url: _docx_bytes(f"{user_id} 的实验报告内容（假数据）")
        for user_id, pairs in _attachment_plan().items()
        for url, _name in pairs
    }


def _fake_download_bytes(client, url):
    """下载假流（生成器形态，与真 _download_stream 的块产出契约一致）。"""
    yield _real_docx_blobs().get(url, b"fake-attachment-bytes")


def make_services(
    *,
    trace=None,
    real_parse: bool = False,
    download_blobs: dict[str, bytes] | None = None,
    download_calls: list[str] | None = None,
    fail_on_url: str | None = None,
    block_on_url: str | None = None,
    block_event: threading.Event | None = None,
    correction_by_user: dict[int, ykt_api.CorrectionDetail] | None = None,
    teach_log_activities: list | None = None,
) -> importer.ImportServices:
    """注入全套 fake 的 ImportServices（api 全走 fixtures，下载走假流）。

    real_parse=False → parse_and_persist 注入 stub（返回 3 生入库计数）；
    real_parse=True → 真 parse_and_persist（真 docx 字节全链路）。
    correction_by_user → user_id 覆盖表（P-036 纯文字等变体，未覆盖走 fixtures）；
    teach_log_activities → teach_log 活动列表覆盖（批次名匹配键变体）。
    """
    problems, users, members, courses, activities = _models_from_fixtures()

    def download(client, url):
        if download_calls is not None:
            download_calls.append(url)
        if url == fail_on_url:
            raise AppError(
                "yuketang_download_failed", "假下载器注入的附件故障", status_code=502
            )
        if url == block_on_url and block_event is not None:
            assert block_event.wait(timeout=10), "阻塞下载器等待超时"
        yield (download_blobs or {}).get(url, b"fake-attachment-bytes")

    def correction(client, cid, eid, user_id, problem_id):
        if correction_by_user and user_id in correction_by_user:
            return correction_by_user[user_id]
        return _fixture_correction(user_id)

    return importer.ImportServices(
        courses_list=lambda client: courses,
        teach_log=lambda client, cid: (
            activities if teach_log_activities is None else teach_log_activities
        ),
        subj_problem_list=lambda client, cid, eid: problems,
        subj_user_list=lambda client, cid, eid, pid, page_size=100: users,
        correction=correction,
        page_students=lambda client, cid: members,
        download=download,
        parse_and_persist=(
            _real_parse_and_persist if real_parse
            else lambda batch, db: {"parsed": 3, "students": 3, "skipped": 0, "records": {}}
        ),
        trace=trace,
    )


def start(unit_db, services, **overrides) -> dict:
    """统一发起入口：session 工厂/假 client 固定，测试只换 services。"""
    db, S = unit_db
    kwargs = dict(
        session_factory=S,
        client_factory=lambda _db: DummyClient(),
        services=services,
    )
    kwargs.update(overrides)
    return importer.start_import(db, CLASSROOM_ID, EXAM_ID, **kwargs)


def wait_status(db, batch_id: int, target: str, timeout: float = 10.0) -> str:
    """轮询批次状态到 target（线程异步收尾，test_planner 同款等待）。"""
    deadline = time.time() + timeout
    status = None
    while time.time() < deadline:
        db.expire_all()
        status = db.get(Batch, batch_id).status
        if status == target:
            return status
        time.sleep(0.05)
    return status


def wait_imports_cleared(batch_id: int, timeout: float = 10.0) -> None:
    """轮询线程从 _IMPORTS 注册表退出（finally 清理）。"""
    deadline = time.time() + timeout
    while time.time() < deadline and batch_id in importer._IMPORTS:
        time.sleep(0.05)
    assert batch_id not in importer._IMPORTS


# ======================================================================
# HTML 纯文本化
# ======================================================================

class TestHtmlToText:
    def test_block_tags_to_newlines(self):
        text = importer.html_to_text("<div>第一段</div><p>第二段<br>续行</p>")
        assert text == "第一段\n第二段\n续行"

    def test_anchor_keeps_link_text_only(self):
        text = importer.html_to_text('请看 <a href="https://doc.example.com/x">说明文档</a>')
        assert text == "请看 说明文档"
        assert "href" not in text and "https://" not in text

    def test_entities_unescaped(self):
        text = importer.html_to_text("<p>A&amp;B&nbsp;C</p>")
        assert text == "A&B C"

    def test_nested_noise_no_blank_lines(self):
        text = importer.html_to_text(
            "<div><p>标题</p></div><div><p>正文第一行</p><br/>正文第二行</div>"
        )
        assert text == "标题\n正文第一行\n正文第二行"

    def test_empty(self):
        assert importer.html_to_text("") == ""
        assert importer.html_to_text(None) == ""


# ======================================================================
# 线程轨迹 + 三材料内容
# ======================================================================

class TestImportPipeline:
    def test_trace_step_names_and_materials(self, unit_db, unit_storage):
        """轨迹按步名等值 + 三材料落盘 + 批次写回 + 批次回 pending。"""
        db, _ = unit_db
        trace: list[dict] = []
        result = start(unit_db, make_services(trace=trace))
        batch_id = result["batch_id"]

        assert wait_status(db, batch_id, "pending") == "pending"
        wait_imports_cleared(batch_id)

        # 轨迹：4 个附件（甲1 + 乙1 + 丙2）→ download ×4
        assert [s["step"] for s in trace] == [
            "build_assignment", "build_roster",
            "download", "download", "download", "download",
            "zip_done", "parse", "pending",
        ]
        assert trace[-2]["students"] == 3 and trace[-2]["skipped"] == 0

        # 批次行：名/来源/雨课堂 id/回 pending/三材料路径
        db.expire_all()
        batch = db.get(Batch, batch_id)
        assert batch.name == "雨课堂-软件工程实验一(样例)-2026秋-(01)000T0001"
        assert batch.source == "yuketang"
        assert batch.yuketang_classroom_id == CLASSROOM_ID
        assert batch.yuketang_exam_id == EXAM_ID
        assert batch.status == "pending"
        assert batch.assignment_file_path == f"uploads/{batch_id}/assignment.docx"
        assert batch.submissions_zip_path == f"uploads/{batch_id}/submissions.zip"
        assert batch.roster_path == f"uploads/{batch_id}/roster.xlsx"

        # roster 建 Roster 行（uploads.py 同款绑定）
        roster = db.query(Roster).filter(Roster.batch_id == batch_id).one()
        assert roster.file_path == batch.roster_path

        # 三材料文件本体存在
        from app.services.storage import resolve_data_path

        for rel in (batch.assignment_file_path, batch.submissions_zip_path, batch.roster_path):
            assert resolve_data_path(rel).is_file()

    def test_assignment_docx_readable(self, unit_db, unit_storage):
        """assignment.docx 能被 python-docx 读回且含考题文本与题序分隔。"""
        db, _ = unit_db
        batch_id = start(unit_db, make_services())["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        from docx import Document

        doc = Document(str(unit_storage / "uploads" / str(batch_id) / "assignment.docx"))
        text = "\n".join(p.text for p in doc.paragraphs)
        assert "——第 1 题——" in text
        assert "请提交实验报告（样例脱敏正文）" in text  # fixture 考题 HTML 正文

    def test_roster_xlsx_parse_compatible(self, unit_db, unit_storage):
        """roster.xlsx 能被 openpyxl 读回，且 parse_roster（既有解析器）直接通过。"""
        db, _ = unit_db
        batch_id = start(unit_db, make_services())["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        from openpyxl import load_workbook

        path = unit_storage / "uploads" / str(batch_id) / "roster.xlsx"
        ws = load_workbook(path, read_only=True).worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        assert list(rows[0]) == ["学号", "姓名", "行政班"]  # 表头与 parse_roster 关键字命中
        assert [r[0] for r in rows[1:]] == [SID_A, SID_B, SID_C]

        # 与既有花名册解析器兼容：不抛列错误，3 行学生
        students = parse_roster(path)
        assert [s["sid"] for s in students] == [SID_A, SID_B, SID_C]
        assert students[0]["name"] == "测试学生甲"

    def test_zip_entry_names_follow_convention(self, unit_db, unit_storage):
        """zip 内文件名 = 学号-姓名@提交时间#原名.ext（空格/冒号→-），附件全部入包。"""
        db, _ = unit_db
        batch_id = start(unit_db, make_services())["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        zip_path = unit_storage / "uploads" / str(batch_id) / "submissions.zip"
        with zipfile.ZipFile(zip_path) as zf:
            names = sorted(zf.namelist())
            blobs = {n: zf.read(n) for n in names}

        assert names == [
            f"{SID_A}-测试学生甲@2026-10-09-23-57-48#202400000001-测试学生甲-软件工程实验一.docx",
            f"{SID_B}-测试学生乙@2026-10-10-00-12-00#实验报告-乙.docx",
            f"{SID_C}-测试学生丙@2026-10-10-08-00-00#源代码.zip",
            f"{SID_C}-测试学生丙@2026-10-10-08-00-00#运行截图1.png",
        ]
        # 假下载器字节确实进了 zip（多附件不丢）
        assert blobs[names[1]] == b"fake-attachment-bytes"

    def test_end_to_end_real_parse(self, unit_db, unit_storage):
        """真 parse_and_persist 全链路：真 docx 字节 → 学号命中 → Student/Submission 入库。"""
        db, _ = unit_db
        batch_id = start(unit_db, make_services(real_parse=True, download_blobs=_real_docx_blobs()))["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        db.expire_all()
        sids = sorted(s.sid for s in db.query(Student).filter(Student.batch_id == batch_id).all())
        assert sids == [SID_A, SID_B, SID_C]

        rows = (
            db.query(Student, Submission)
            .join(Submission, Submission.student_id == Student.id)
            .filter(Student.batch_id == batch_id)
            .all()
        )
        by_sid = {st.sid: sub.text_len for st, sub in rows}
        assert set(by_sid) == {SID_A, SID_B, SID_C}      # 丙两附件 dedup 合并为 1 生
        assert by_sid[SID_A] > 0 and by_sid[SID_B] > 0   # docx 正文真被解析

    def test_downloads_serial_with_expected_urls(self, unit_db, unit_storage):
        """每生逐题 correction 后按 fileUrl 下载：4 个附件 URL 齐且无多余调用。"""
        db, _ = unit_db
        calls: list[str] = []
        batch_id = start(unit_db, make_services(download_calls=calls))["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        expected = {url for pairs in _attachment_plan().values() for url, _n in pairs}
        assert set(calls) == expected
        assert len(calls) == 4


# ======================================================================
# 进度推进与失败自救（P-021）
# ======================================================================

class TestProgressAndFailure:
    def test_progress_advances_imported_x_of_n(self, unit_db, unit_storage):
        """imported x/N 推进：阻塞第 2 名学生下载，轮询中间态精确断言。"""
        db, _ = unit_db
        release = threading.Event()
        block_url = _attachment_url(940002, 0, CORRECTION_FILES[940002][0])
        batch_id = start(
            unit_db, make_services(block_on_url=block_url, block_event=release)
        )["batch_id"]

        # 中间态：甲已完成（imported=1），正在导入乙（detail=姓名），phase=importing
        deadline = time.time() + 10
        snap: dict = {}
        while time.time() < deadline:
            db.expire_all()
            snap = importer.read_import_progress(db, batch_id)
            if snap["detail"] == "测试学生乙":
                break
            time.sleep(0.05)
        assert snap["phase"] == "importing"
        assert snap["imported"] == 1 and snap["total"] == 3
        assert snap["detail"] == "测试学生乙"
        assert snap["status"] == "running"

        release.set()
        assert wait_status(db, batch_id, "pending") == "pending"
        db.expire_all()
        final = importer.read_import_progress(db, batch_id)
        assert final["status"] == "pending"
        assert final["imported"] == 0 and final["total"] == 3  # parse 后转 done/total 形态
        assert final["done"] == 0 and final["detail"] is None

    def test_download_failure_marks_failed_and_surfaces_error(self, unit_db, unit_storage):
        """下载中途失败：批次 failed + progress.error 透出 + zip 不留半包。"""
        db, _ = unit_db
        fail_url = _attachment_url(940002, 0, CORRECTION_FILES[940002][0])
        batch_id = start(unit_db, make_services(fail_on_url=fail_url))["batch_id"]

        assert wait_status(db, batch_id, "failed") == "failed"
        wait_imports_cleared(batch_id)

        db.expire_all()
        data = importer.read_import_progress(db, batch_id)
        assert data["status"] == "failed"
        assert "yuketang_download_failed" in data["error"]
        # 失败态快照保留中断现场：甲已导入（imported=1），卡在乙
        assert data["phase"] == "importing"
        assert data["imported"] == 1 and data["total"] == 3

        # zip 不留半包：正式 zip 与 .tmp 都不存在；assignment/roster 已落盘
        upload_dir = unit_storage / "uploads" / str(batch_id)
        assert not (upload_dir / "submissions.zip").exists()
        assert not (upload_dir / "submissions.zip.tmp").exists()
        assert (upload_dir / "assignment.docx").is_file()
        assert (upload_dir / "roster.xlsx").is_file()
        assert not [p for p in upload_dir.iterdir() if p.name.endswith(".tmp")]

    def test_failed_batch_allows_reimport(self, unit_db, unit_storage):
        """P-021：failed 批次不挡重发——重发建新批次并成功回 pending，老批次留老师删。"""
        db, _ = unit_db
        fail_url = _attachment_url(940002, 0, CORRECTION_FILES[940002][0])
        first_id = start(unit_db, make_services(fail_on_url=fail_url))["batch_id"]
        assert wait_status(db, first_id, "failed") == "failed"

        # 防重复门放行（库里唯一同 exam 批次是 failed）→ 新批次
        second_id = start(unit_db, make_services())["batch_id"]
        assert second_id != first_id
        assert wait_status(db, second_id, "pending") == "pending"

        db.expire_all()
        assert db.get(Batch, first_id).status == "failed"  # 老失败批次不动
        assert db.get(Batch, second_id).status == "pending"


# ======================================================================
# 三道门（unit 级直调，grading_runner 门测试同款）
# ======================================================================

class TestGates:
    def test_not_connected_gate(self, unit_db):
        """无会话行 → 400 yuketang_not_connected（真 YuketangClient 构造门）。"""
        with pytest.raises(AppError) as ei:
            importer.start_import(unit_db[0], CLASSROOM_ID, EXAM_ID)
        assert ei.value.code == "yuketang_not_connected" and ei.value.status_code == 400

    def test_duplicate_gate_409(self, unit_db, unit_storage):
        """同 (classroom, exam) 既有非 failed 批次 → 409 yuketang_import_exists（带批次 id）。"""
        db, _ = unit_db
        existing = Batch(
            name="已有批次", source="yuketang",
            yuketang_classroom_id=CLASSROOM_ID, yuketang_exam_id=EXAM_ID,
        )
        db.add(existing)
        db.commit()

        with pytest.raises(AppError) as ei:
            start(unit_db, make_services())
        assert ei.value.code == "yuketang_import_exists" and ei.value.status_code == 409
        assert str(existing.id) in ei.value.message

    def test_import_running_gate_409(self, unit_db, unit_storage):
        """进程内有存活导入线程 → 409 yuketang_import_running（全局限一并发）。"""
        db, _ = unit_db
        importer._IMPORTS[999999] = SimpleNamespace(is_alive=lambda: True)  # autouse 清理兜底
        with pytest.raises(AppError) as ei:
            importer.start_import(
                db, CLASSROOM_ID, EXAM_ID,
                client_factory=lambda _db: DummyClient(),
                services=make_services(),
            )
        assert ei.value.code == "yuketang_import_running" and ei.value.status_code == 409

    def test_done_batch_also_blocks(self, unit_db):
        """防重复门覆盖全部非 failed 状态（done 亦挡——同一考试只能有一个活跃批次）。"""
        db, _ = unit_db
        db.add(Batch(
            name="已完成", source="yuketang", status="done",
            yuketang_classroom_id=CLASSROOM_ID, yuketang_exam_id=EXAM_ID,
        ))
        db.commit()
        with pytest.raises(AppError) as ei:
            start(unit_db, make_services())
        assert ei.value.code == "yuketang_import_exists"


# ======================================================================
# 端点接线（TestClient：门走真实现，线程全链路注入同库 sessionmaker）
# ======================================================================

class TestRoutes:
    def test_post_import_requires_connection(self, client):
        r = client.post(
            "/api/yuketang/import",
            json={"classroom_id": CLASSROOM_ID, "exam_id": EXAM_ID},
        )
        assert r.status_code == 400
        assert r.json()["code"] == "yuketang_not_connected"

    def test_post_import_duplicate_gate(self, client, db, monkeypatch):
        """HTTP 层防重复门：真 start_import 判重 → 409。"""
        patch_fixed_key(monkeypatch)
        make_session_row(db)
        db.add(Batch(
            name="已有", source="yuketang",
            yuketang_classroom_id=CLASSROOM_ID, yuketang_exam_id=EXAM_ID,
        ))
        db.commit()

        r = client.post(
            "/api/yuketang/import",
            json={"classroom_id": CLASSROOM_ID, "exam_id": EXAM_ID},
        )
        assert r.status_code == 409
        assert r.json()["code"] == "yuketang_import_exists"

    def test_post_import_running_gate(self, client, db, monkeypatch):
        """HTTP 层存活门：_IMPORTS 注入存活假线程 → 409。"""
        patch_fixed_key(monkeypatch)
        make_session_row(db)
        importer._IMPORTS[888888] = SimpleNamespace(is_alive=lambda: True)
        try:
            r = client.post(
                "/api/yuketang/import",
                json={"classroom_id": CLASSROOM_ID, "exam_id": EXAM_ID},
            )
        finally:
            importer._IMPORTS.pop(888888, None)
        assert r.status_code == 409
        assert r.json()["code"] == "yuketang_import_running"

    def test_post_import_delegates(self, client, db, monkeypatch):
        """端点委托 start_import 并透传 classroom_id/exam_id；返回 {batch_id}。"""
        patch_fixed_key(monkeypatch)
        make_session_row(db)
        recorded: list[tuple] = []

        def fake_start(db_, classroom_id, exam_id):
            recorded.append((classroom_id, exam_id))
            return {"batch_id": 777, "status": "running"}

        monkeypatch.setattr(importer, "start_import", fake_start)
        r = client.post(
            "/api/yuketang/import",
            json={"classroom_id": CLASSROOM_ID, "exam_id": EXAM_ID},
        )
        assert r.status_code == 200
        assert r.json() == {"ok": True, "batch_id": 777, "status": "running"}
        assert recorded == [(CLASSROOM_ID, EXAM_ID)]

    def test_get_import_progress(self, client, db):
        """GET /import/{id}/progress：snapshot + status + error 原样带回。"""
        batch = Batch(name="导入中", status="running")
        db.add(batch)
        db.flush()
        db.add(BatchStat(batch_id=batch.id, snapshot={
            "phase": "importing", "imported": 5, "total": 80, "detail": "测试学生甲",
        }))
        db.commit()

        r = client.get(f"/api/yuketang/import/{batch.id}/progress")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["status"] == "running"
        assert body["phase"] == "importing"
        assert body["imported"] == 5 and body["total"] == 80
        assert body["detail"] == "测试学生甲"
        assert body["error"] is None

    def test_get_import_progress_404(self, client):
        r = client.get("/api/yuketang/import/999999/progress")
        assert r.status_code == 404
        assert r.json()["code"] == "batch_not_found"

    def test_post_import_full_thread_flow(self, client, monkeypatch, tmp_path):
        """HTTP 全链路：POST → 后台线程（同库 sessionmaker 注入）→ 批次回 pending。

        线程库与请求库共用同一内存库（get_db 覆盖 + importer.SessionLocal 同厂），
        api 假件走 fixtures，下载真 docx 字节 → 真 parse_and_persist 全链路。
        """
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
        Base.metadata.create_all(engine)
        S = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

        def override_get_db():
            db_ = S()
            try:
                yield db_
            finally:
                db_.close()

        app.dependency_overrides[get_db] = override_get_db
        monkeypatch.setattr(
            "app.services.storage.get_settings",
            lambda: SimpleNamespace(data_dir=str(tmp_path)),
        )
        monkeypatch.setattr("app.integrations.yuketang.importer.SessionLocal", S)
        patch_fixed_key(monkeypatch)

        # 会话行（真 YuketangClient 构造门需要；零业务请求走真 client）
        setup = S()
        make_session_row(setup)
        setup.close()

        # start_import 内 `services or ImportServices()` 引用模块级名字 → 整体替换为
        # 工厂函数（dataclass 字段默认值在类定义时固化，类属性 patch 不生效）
        real_services_cls = importer.ImportServices

        def fake_services_factory(*args, **kwargs):
            problems, users, members, courses, activities = _models_from_fixtures()
            return real_services_cls(
                courses_list=lambda client_: courses,
                teach_log=lambda client_, cid: activities,
                subj_problem_list=lambda client_, cid, eid: problems,
                subj_user_list=lambda client_, cid, eid, pid, page_size=100: users,
                correction=lambda client_, cid, eid, user_id, problem_id: _fixture_correction(user_id),
                page_students=lambda client_, cid: members,
                download=_fake_download_bytes,
                parse_and_persist=_real_parse_and_persist,
            )

        monkeypatch.setattr(importer, "ImportServices", fake_services_factory)

        try:
            r = client.post(
                "/api/yuketang/import",
                json={"classroom_id": CLASSROOM_ID, "exam_id": EXAM_ID},
            )
            assert r.status_code == 200
            batch_id = r.json()["batch_id"]

            poll = S()  # 与线程同库的轮询会话（db 夹具是 conftest 引擎，不可用）
            try:
                assert wait_status(poll, batch_id, "pending") == "pending"
                wait_imports_cleared(batch_id)
                poll.expire_all()
                batch = poll.get(Batch, batch_id)
                assert batch.source == "yuketang" and batch.status == "pending"
                assert batch.name == "雨课堂-软件工程实验一(样例)-2026秋-(01)000T0001"
                sids = sorted(
                    s.sid for s in poll.query(Student).filter(Student.batch_id == batch_id).all()
                )
                assert sids == [SID_A, SID_B, SID_C]  # 真 parse 链路入库
            finally:
                poll.close()

            # 进度端点读回 pending 态
            body = client.get(f"/api/yuketang/import/{batch_id}/progress").json()
            assert body["ok"] is True and body["status"] == "pending"
        finally:
            app.dependency_overrides.pop(get_db, None)
            engine.dispose()


# ======================================================================
# P-036：纯文字答案学生导入 + 批次名考试标题匹配（courseware_id）
# ======================================================================

def _text_only_detail(content_html: str) -> ykt_api.CorrectionDetail:
    """纯文字 correction 变体：attachments 空壳 + 答卷文本（api.correction 同款拍平）。"""
    return _detail_from_subj_result({"content": content_html, "attachments": {}})


class TestTextOnlyAnswers:
    def test_content_only_student_docx_into_zip(self, unit_db, unit_storage):
        """无附件 + 答卷文本非空 → 同约定命名 docx 进 zip，python-docx 读回含文本。"""
        db, _ = unit_db
        trace: list[dict] = []
        html = "<p>实验思路说明第一段</p><p>结论：正常<br>完毕</p>"
        services = make_services(trace=trace, correction_by_user={940002: _text_only_detail(html)})
        batch_id = start(unit_db, services)["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        docx_name = (
            f"{SID_B}-测试学生乙@2026-10-10-00-12-00#{SID_B}-测试学生乙-软件工程实验一(样例).docx"
        )
        zip_path = unit_storage / "uploads" / str(batch_id) / "submissions.zip"
        with zipfile.ZipFile(zip_path) as zf:
            names = sorted(zf.namelist())
            assert docx_name in names  # 命名约定与附件完全一致（学号-姓名@时间#原名）
            docx_blob = zf.read(docx_name)
        assert len(names) == 4  # 甲 1 附件 + 乙纯文字 1 + 丙 2 附件

        from docx import Document

        doc = Document(io.BytesIO(docx_blob))
        text = "\n".join(p.text for p in doc.paragraphs)
        assert "实验思路说明第一段" in text
        assert "结论：正常" in text and "完毕" in text  # HTML 块边界→换行进 docx

        # 轨迹：乙的条目走 text_answer 步（sid/file 透出），附件步不受影响
        assert [s["step"] for s in trace].count("text_answer") == 1
        text_step = next(s for s in trace if s["step"] == "text_answer")
        assert text_step["sid"] == SID_B and text_step["file"] == docx_name
        assert [s["step"] for s in trace].count("download") == 3

    def test_content_only_real_parse_includes_student(self, unit_db, unit_storage):
        """真 parse 链路：纯文字学生经 docx 兜底入库（04 班 3 人被错标「缺交」的场景）。"""
        db, _ = unit_db
        services = make_services(
            real_parse=True,
            download_blobs=_real_docx_blobs(),
            correction_by_user={940002: _text_only_detail("<p>乙的文字答卷正文（假数据）</p>")},
        )
        batch_id = start(unit_db, services)["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        db.expire_all()
        sids = sorted(s.sid for s in db.query(Student).filter(Student.batch_id == batch_id).all())
        assert sids == [SID_A, SID_B, SID_C]  # 乙（纯文字）不再缺交
        rows = (
            db.query(Student, Submission)
            .join(Submission, Submission.student_id == Student.id)
            .filter(Student.batch_id == batch_id)
            .all()
        )
        by_sid = {st.sid: sub.text_len for st, sub in rows}
        assert by_sid[SID_B] > 0  # 生成的 docx 正文真被 parse 解出

    def test_no_attachment_and_empty_text_skipped(self, unit_db, unit_storage):
        """无附件且答卷文本空 → 该生不入 zip（真缺交，交名单并差标出）。"""
        db, _ = unit_db
        services = make_services(correction_by_user={940002: _text_only_detail("")})
        batch_id = start(unit_db, services)["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"

        zip_path = unit_storage / "uploads" / str(batch_id) / "submissions.zip"
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        assert len(names) == 3  # 甲 1 + 丙 2，乙无条目
        assert not [n for n in names if n.startswith(f"{SID_B}-")]


class TestExamTitleMatching:
    """批次名考试标题匹配键（P-032 实测 exam_id 即 courseware_id，P-036 修匹配键）。"""

    def _services_with_activities(self, rows: list[dict]) -> importer.ImportServices:
        return importer.ImportServices(
            teach_log=lambda client, cid: [ykt_api.Activity.model_validate(r) for r in rows]
        )

    def test_courseware_id_match_wins(self):
        """真数据形态：act.id 与 exam_id 不同、courseware_id 相同 → 取到标题。"""
        services = self._services_with_activities([
            {"type": 5, "id": 999999, "courseware_id": EXAM_ID, "title": "真考试标题"},
        ])
        assert importer._exam_title(services, DummyClient(), CLASSROOM_ID, EXAM_ID) == "真考试标题"

    def test_activity_id_still_fallback(self):
        """旧数据兜底：courseware_id 缺失而 act.id == exam_id → 仍取到标题。"""
        services = self._services_with_activities([
            {"type": 5, "id": EXAM_ID, "courseware_id": None, "title": "仅id匹配"},
        ])
        assert importer._exam_title(services, DummyClient(), CLASSROOM_ID, EXAM_ID) == "仅id匹配"

    def test_no_match_or_no_title_falls_back(self):
        """找不到该考试 / title 缺失 → 回退 考试{id}（不抛错不阻断导入）。"""
        absent = self._services_with_activities([
            {"type": 5, "id": 888888, "courseware_id": 888888, "title": "别的考试"},
        ])
        assert importer._exam_title(absent, DummyClient(), CLASSROOM_ID, EXAM_ID) == f"考试{EXAM_ID}"
        untitled = self._services_with_activities([
            {"type": 5, "id": EXAM_ID, "courseware_id": EXAM_ID, "title": None},
        ])
        assert importer._exam_title(untitled, DummyClient(), CLASSROOM_ID, EXAM_ID) == f"考试{EXAM_ID}"


class TestBatchNameUsesExamTitle:
    def test_name_contains_real_title(self, unit_db, unit_storage):
        """fake teach_log 含 title（act.id≠exam_id、courseware_id==exam_id）→ 批次名含标题。"""
        db, _ = unit_db
        acts = [ykt_api.Activity.model_validate({
            "type": 5, "id": 999999, "courseware_id": EXAM_ID, "title": "实验一真名",
        })]
        batch_id = start(unit_db, make_services(teach_log_activities=acts))["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"
        db.expire_all()
        assert db.get(Batch, batch_id).name == "雨课堂-实验一真名-2026秋-(01)000T0001"

    def test_name_falls_back_without_title(self, unit_db, unit_storage):
        """fake teach_log 缺 title → 回退旧格式 雨课堂-考试{id}-班级名。"""
        db, _ = unit_db
        acts = [ykt_api.Activity.model_validate({
            "type": 5, "id": EXAM_ID, "courseware_id": EXAM_ID, "title": None,
        })]
        batch_id = start(unit_db, make_services(teach_log_activities=acts))["batch_id"]
        assert wait_status(db, batch_id, "pending") == "pending"
        db.expire_all()
        assert db.get(Batch, batch_id).name == f"雨课堂-考试{EXAM_ID}-2026秋-(01)000T0001"
