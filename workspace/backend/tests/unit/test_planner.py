# -*- coding: utf-8 -*-
"""固定计划执行器 + 批改运行器单测（L3 轨迹级，testing-strategy §1）。

方法：假 LLM 注入（monkeypatch app.engine.llm.scoring.call_llm，真端点 0 调用）跑全管线，
断言「过程」而非分数——调用序列 6 步齐（parse_zip→doc_status→repo_check→[image]→score→Grade）、
失败隔离（FR-12：单生失败继续下一生）、进度推进（FR-11）、中断恢复状态机（FR-13）。

PlanServices 全真实现（含真 score_one 封顶兜底），只在 LLM 边界打桩——轨迹真实可信。
解析失败生的故障注入点：其损坏 docx 的 parse_note（文档无文本）出现在评分 prompt 中，
假 call_llm 据此抛 AppError("llm_unreachable")（真实故障域 = LLM 不可达）。
"""
from __future__ import annotations

import io
import threading
import time
import zipfile

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.engine.llm.scoring as scoring_mod
from app.engine.llm.scoring import ScoreResult
from app.engine.planner.fixed import (
    PlanServices,
    mark_batch_failed,
    parse_and_persist,
    run_batch_plan,
)
from app.errors import AppError
from app.models import (
    Base,
    Batch,
    BatchStat,
    Grade,
    ScoringContract,
    Student,
    Submission,
)
from app.services.grading_runner import read_progress, recover_interrupted, start_batch

# 三生学号：正常 / 解析失败（损坏 docx，评分时注入 LLM 故障）/ 内容极少
S_OK = "202301001"
S_BAD = "202301002"
S_TINY = "202301003"

OK_TEXT = (
    "本实验基于液压传动平台搭建了调速回路，完成溢流阀参数整定并记录缸速数据，"
    "分析了压力损失来源，最后总结实验结论并提出改进方案。"
)
BAD_NOTE_MARK = "文档无文本"  # 损坏 docx 的 parse_note 标记（假 LLM 故障注入判据）


def _docx_bytes_with_media(text: str, media: dict[str, bytes]) -> bytes:
    """python-docx 造 docx 后手工塞 word/media/*（模拟学生报告里的内嵌截图）。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as src, zipfile.ZipFile(out, "w") as dst:
        for zi in src.infolist():
            dst.writestr(zi.filename, src.read(zi))
        for name, blob in media.items():
            dst.writestr(name, blob)
    return out.getvalue()


_PNG_1PX = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)

# 正文 ≥800 字（不含任何 URL）——用来落在「有报告·无仓库地址」这一档
LONG_NO_URL_TEXT = OK_TEXT * 14


# ---------- 构造素材 ----------
def _docx_bytes(text: str) -> bytes:
    """python-docx 内存构造一份 docx（正文单段落）。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    """内存构造学生提交 zip（文件名 UTF-8 flag，走 fix_name 正常解码）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def _write_zip(tmp_path, files: dict[str, bytes]) -> str:
    zp = tmp_path / "submissions.zip"
    zp.write_bytes(_zip_bytes(files))
    return str(zp)


# ---------- 夹具 ----------
@pytest.fixture()
def unit_db():
    """独立 SQLite 内存库：返回 (session, sessionmaker)，sessionmaker 供线程/恢复函数注入。"""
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


def _make_batch(db, zip_path: str | None, confirmed: bool = True) -> Batch:
    """批次 + 已确认契约（报告类/适中/基础分60/特征词液压）。"""
    batch = Batch(
        name="单测批次",
        status="pending",
        assignment_file_path="uploads/1/assignment.txt",
        submissions_zip_path=zip_path,
        roster_path="uploads/1/roster.xlsx",
    )
    db.add(batch)
    db.flush()
    db.add(
        ScoringContract(
            batch_id=batch.id,
            assignment_type="报告类",
            severity="适中",
            base_score=60,
            topic_keywords=["液压"],
            merged_policy="测试契约文本",
            confirmed_by_teacher=confirmed,
        )
    )
    db.commit()
    return batch


def _fake_call_llm(calls: list[str]):
    """假 call_llm：score 返回固定 85；解析失败生（BAD_NOTE_MARK 进 prompt）抛 llm_unreachable。

    其他函数名出现 = 管线越界（keyword/merge 不在批改计划内），直接断言失败。
    """

    def fake(function_name, prompt, output_type, images=None, batch_id=None, **kwargs):
        calls.append(function_name)
        if function_name == "score":
            if BAD_NOTE_MARK in prompt:
                raise AppError("llm_unreachable", "模拟评分 LLM 不可达", status_code=502)
            return ScoreResult(
                score=85,
                score_basis="内容切题45/结构25/深度10/规范5",
                comment="报告完整，数据充分。",
                base_only=False,
            )
        raise AssertionError(f"批改计划中出现了意外的 LLM 调用: {function_name}")

    return fake


@pytest.fixture()
def fake_llm(monkeypatch):
    """把 scoring 模块的 call_llm 换成假件（真端点 0 调用），返回调用名单。"""
    calls: list[str] = []
    monkeypatch.setattr(scoring_mod, "call_llm", _fake_call_llm(calls))
    return calls


# ---------- 轨迹断言（6 步齐 / 条件步 / 进度推进） ----------
class TestTrajectory:
    def test_six_step_sequence_without_image(self, unit_db, fake_llm, tmp_path):
        """3 生 6 步齐：parse_zip → 逐生(doc_status→repo_check→score_one→Grade)；无图则无 image 步。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
            f"{S_BAD}-李四.docx": b"corrupt-not-a-docx",   # 解析失败生
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),     # 内容极少生
        })
        batch = _make_batch(db, zip_path)
        trace: list[dict] = []
        run_batch_plan(batch.id, db, PlanServices(trace=trace))

        steps = [t["step"] for t in trace if t["step"] != "progress"]
        assert steps == (
            ["parse_zip"]
            + ["doc_status", "repo_check", "score_one", "grade"] * 3
            + ["batch_done"]
        )
        # 逐生学号轨迹顺序 = sid 升序（确定性执行）
        assert [t["sid"] for t in trace if t["step"] == "doc_status"] == [S_OK, S_BAD, S_TINY]
        assert fake_llm == ["score"] * 3  # 每生恰好一次评分调用（BAD 生抛错也计一次）
        assert not any(t["step"] == "image_understand" for t in trace)  # 无图 → 条件步不发生

    def test_image_step_when_images_present(self, unit_db, fake_llm, tmp_path, monkeypatch):
        """有图生：image_understand 条件步出现在 repo_check 与 score_one 之间。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
            f"{S_OK}-张三.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,  # 同生多文件（docx+截图）
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
        })
        batch = _make_batch(db, zip_path)

        seen_paths: list[list[str]] = []
        # image_understand 打桩（避免读图/真调）；断言收到解压产物里的 png 路径
        def stub_understand(image_paths, context_text, batch_id=None):
            seen_paths.append(list(image_paths))
            return "stub：图为调速回路 HMI 界面截图"

        trace: list[dict] = []
        run_batch_plan(
            batch.id, db,
            PlanServices(trace=trace, understand_images=stub_understand),
        )

        steps = [t["step"] for t in trace if t["step"] != "progress"]
        assert steps == (
            ["parse_zip"]
            + ["doc_status", "repo_check", "image_understand", "score_one", "grade"]  # S_OK 有图
            + ["doc_status", "repo_check", "score_one", "grade"]                       # S_TINY 无图
            + ["batch_done"]
        )
        assert len(seen_paths) == 1 and len(seen_paths[0]) == 1
        assert seen_paths[0][0].endswith(f"{S_OK}-张三.png")
        assert trace[[t["step"] for t in trace].index("image_understand")]["sid"] == S_OK

    def test_progress_increments(self, unit_db, fake_llm, tmp_path):
        """进度计数递增（FR-11）：trace 里 done 严格 0→1→2→3；终态快照 3/3 + 失败清单。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
            f"{S_BAD}-李四.docx": b"corrupt-not-a-docx",
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
        })
        batch = _make_batch(db, zip_path)
        trace: list[dict] = []
        run_batch_plan(batch.id, db, PlanServices(trace=trace))

        done_seq = [t["done"] for t in trace if t["step"] == "progress"]
        assert done_seq == [0, 1, 2, 3]

        stat = db.query(BatchStat).filter(BatchStat.batch_id == batch.id).first()
        assert stat is not None
        snap = stat.snapshot
        assert snap["done"] == 3 and snap["total"] == 3
        assert snap["current_sid"] is None
        assert [f["sid"] for f in snap["failures"]] == [S_BAD]


# ---------- v0.1.1 Step 9：内嵌图 → 图片描述 URL 回灌 → 重判（FR-V011-01） ----------
class TestImageUrlReflowRejudge:
    def _code_batch(self, db, zip_path):
        """建编程类契约批次（仓库维度判定只在编程类走）。"""
        batch = _make_batch(db, zip_path)
        contract = db.query(ScoringContract).filter(ScoringContract.batch_id == batch.id).one()
        contract.assignment_type = "编程类"
        db.commit()
        return batch

    def test_rejudge_when_image_desc_yields_repo_url(self, unit_db, fake_llm, tmp_path):
        """正文无 URL + vision 描述含 gitee 链接 → 轨迹两次 doc_status，最终「报告+仓库(未核验)」。

        AC-V011-01 马林峰形态：报告完整但正文没写仓库地址，地址只出现在内嵌截图里。
        """
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes_with_media(
                LONG_NO_URL_TEXT, {"word/media/image1.png": _PNG_1PX}
            ),
        })
        batch = self._code_batch(db, zip_path)

        def stub_understand(image_paths, context_text, batch_id=None):
            return "图为运行截图，浏览器地址栏显示 https://gitee.com/malinfeng/se-lab 仓库主页"

        trace: list[dict] = []
        run_batch_plan(batch.id, db, PlanServices(trace=trace, understand_images=stub_understand))

        steps = [t["step"] for t in trace if t["step"] != "progress"]
        assert steps == [
            "parse_zip", "doc_status", "repo_check", "image_understand",
            "doc_status", "score_one", "grade", "batch_done",
        ]
        ds_steps = [t for t in trace if t["step"] == "doc_status"]
        assert len(ds_steps) == 2
        assert "rejudge" not in ds_steps[0]                # 原判无标记
        assert ds_steps[1].get("rejudge") is True          # 重判标记

        g = db.query(Grade).join(Student, Grade.student_id == Student.id).one()
        assert g.doc_status == "报告+仓库(未核验)"
        assert g.status == "done" and g.base_only is False
        assert g.abnormal_notes is None                     # 正常态不进复核清单

    def test_rejudge_absent_when_text_has_url(self, unit_db, fake_llm, tmp_path):
        """正文已有 URL → 即使有图也不重判（轨迹仍只有一次 doc_status，无行为变更）。"""
        db, _ = unit_db
        text_with_url = LONG_NO_URL_TEXT + "\n仓库：https://gitee.com/zs/demo"
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes_with_media(
                text_with_url, {"word/media/image1.png": _PNG_1PX}
            ),
        })
        batch = self._code_batch(db, zip_path)

        trace: list[dict] = []
        run_batch_plan(
            batch.id, db,
            PlanServices(trace=trace,
                         understand_images=lambda p, c, batch_id=None: "图里有些截图，看不到地址"),
        )
        assert len([t for t in trace if t["step"] == "doc_status"]) == 1
        g = db.query(Grade).join(Student, Grade.student_id == Student.id).one()
        assert g.doc_status == "报告+仓库(未核验)"          # 由正文 URL 直接判定，非重判

    def test_rejudge_absent_when_image_desc_has_no_url(self, unit_db, fake_llm, tmp_path):
        """有图但描述无 URL → 不重判；无 URL 长报告最终判「有报告·无仓库地址」但不封顶。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes_with_media(
                LONG_NO_URL_TEXT, {"word/media/image1.png": _PNG_1PX}
            ),
        })
        batch = self._code_batch(db, zip_path)

        trace: list[dict] = []
        run_batch_plan(
            batch.id, db,
            PlanServices(trace=trace,
                         understand_images=lambda p, c, batch_id=None: "图为一张运行结果截图，无地址信息"),
        )
        assert len([t for t in trace if t["step"] == "doc_status"]) == 1
        g = db.query(Grade).join(Student, Grade.student_id == Student.id).one()
        assert g.doc_status == "有报告·无仓库地址"
        assert g.base_only is False                        # 不封顶（Step 10 解耦生效）
        assert g.machine_score == 85                        # 假 LLM 分数保留
        assert g.abnormal_notes and "有报告·无仓库地址" in g.abnormal_notes  # 仍进复核

    def test_uncapped_abnormal_status_keeps_llm_score_end_to_end(self, unit_db, fake_llm, tmp_path):
        """端到端：编程类·无 URL·长报告 → 判定异常但不封顶，机器分 = 假 LLM 的 85。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(LONG_NO_URL_TEXT)})
        batch = self._code_batch(db, zip_path)

        trace: list[dict] = []
        run_batch_plan(batch.id, db, PlanServices(trace=trace))
        g = db.query(Grade).join(Student, Grade.student_id == Student.id).one()
        assert g.doc_status == "有报告·无仓库地址"
        assert g.machine_score == 85 and g.base_only is False

    def test_short_report_no_url_still_capped_end_to_end(self, unit_db, fake_llm, tmp_path):
        """端到端对照：编程类·无 URL·短报告 → 仍封顶 60（v0.1.0 行为不变）。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = self._code_batch(db, zip_path)

        run_batch_plan(batch.id, db, PlanServices())
        g = db.query(Grade).join(Student, Grade.student_id == Student.id).one()
        assert g.doc_status == "有报告·无仓库"
        assert g.machine_score == 60 and g.base_only is True


# ---------- Grade 状态与失败隔离（FR-12） ----------
class TestGradesAndIsolation:
    def test_three_grade_states(self, unit_db, fake_llm, tmp_path):
        """3 个 Grade：done(85) / failed(错误留痕) / done 封顶(base_only=True, 基础分60)。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
            f"{S_BAD}-李四.docx": b"corrupt-not-a-docx",
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
        })
        batch = _make_batch(db, zip_path)
        run_batch_plan(batch.id, db, PlanServices())

        grades = (
            db.query(Grade)
            .join(Student, Grade.student_id == Student.id)
            .order_by(Student.sid)
            .all()
        )
        assert len(grades) == 3
        g_ok, g_bad, g_tiny = grades

        # 正常生：机器分=最终分=85，非封顶，判定「有报告」
        assert g_ok.status == "done"
        assert g_ok.machine_score == 85 and g_ok.final_score == 85
        assert g_ok.base_only is False
        assert g_ok.doc_status == "有报告"
        assert g_ok.score_basis and g_ok.comment and g_ok.abnormal_notes is None

        # 解析失败生：failed + error_message（llm_unreachable），分数留空，失败前判定保留
        assert g_bad.status == "failed"
        assert g_bad.machine_score is None and g_bad.final_score is None
        assert "llm_unreachable" in g_bad.error_message
        assert g_bad.doc_status == "仅图片"  # 损坏 docx → 文档无文本 → 仅图片（复核线索）

        # 内容极少生：真 score_one 封顶兜底 → 基础分 60 + base_only（LLM 想给 85 也不行）
        assert g_tiny.status == "done"
        assert g_tiny.machine_score == 60 and g_tiny.final_score == 60
        assert g_tiny.base_only is True
        assert g_tiny.doc_status == "内容极少"

    def test_failure_isolation_continues(self, unit_db, fake_llm, tmp_path):
        """FR-12：中间生失败后继续下一生（S_TINY 在 S_BAD 之后仍出分）；批次终态 done。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
            f"{S_BAD}-李四.docx": b"corrupt-not-a-docx",
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
        })
        batch = _make_batch(db, zip_path)
        run_batch_plan(batch.id, db, PlanServices())

        db.expire_all()
        assert db.get(Batch, batch.id).status == "done"  # 单生失败不拖垮整批
        tiny_grade = (
            db.query(Grade)
            .join(Student, Grade.student_id == Student.id)
            .filter(Student.sid == S_TINY)
            .one()
        )
        assert tiny_grade.status == "done" and tiny_grade.machine_score == 60


# ---------- 门闩与批次级异常 ----------
class TestGatesAndBatchFailure:
    def test_contract_gate_403(self, unit_db, fake_llm, tmp_path):
        """契约未确认 → AppError(403, contract_not_confirmed)；不产生 Grade、批次状态不变。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path, confirmed=False)

        with pytest.raises(AppError) as ei:
            run_batch_plan(batch.id, db, PlanServices())
        assert ei.value.code == "contract_not_confirmed"
        assert ei.value.status_code == 403

        db.expire_all()
        assert db.get(Batch, batch.id).status == "pending"  # 状态未被推进
        assert db.query(Grade).count() == 0

    def test_missing_zip_batch_error(self, unit_db, fake_llm):
        """批次缺提交包 → materials_missing（批次级错误，向上抛）。"""
        db, _ = unit_db
        batch = _make_batch(db, zip_path=None)
        with pytest.raises(AppError) as ei:
            run_batch_plan(batch.id, db, PlanServices())
        assert ei.value.code == "materials_missing"

    def test_batch_not_found(self, unit_db, fake_llm):
        db, _ = unit_db
        with pytest.raises(AppError) as ei:
            run_batch_plan(9999, db, PlanServices())
        assert ei.value.code == "batch_not_found"


# ---------- parse_and_persist（计划第 1 步 / 独立端点共用） ----------
class TestParseAndPersist:
    def test_upsert_and_skip_unidentified(self, unit_db, tmp_path):
        """sid 命中 → Student/Submission 入库；未命中学号 → skipped 不入库。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
            "我的作业.docx": _docx_bytes("没有学号的提交"),  # 名单外/无法识别 → skipped
        })
        batch = _make_batch(db, zip_path)

        result = parse_and_persist(batch, db, PlanServices())
        assert result["parsed"] == 3
        assert result["students"] == 2
        assert result["skipped"] == 1
        assert sorted(result["records"].keys()) == [S_OK, S_TINY]

        students = db.query(Student).filter(Student.batch_id == batch.id).all()
        assert sorted(s.sid for s in students) == [S_OK, S_TINY]
        subs = db.query(Submission).all()
        assert len(subs) == 2
        assert all(s.file_path.startswith(f"uploads/{batch.id}/_extracted/") for s in subs)

    def test_idempotent_reparse(self, unit_db, tmp_path):
        """重复解析幂等（upsert 同一行，不重插）。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path)

        parse_and_persist(batch, db, PlanServices())
        parse_and_persist(batch, db, PlanServices())
        assert db.query(Student).count() == 1
        assert db.query(Submission).count() == 1


# ---------- 运行器：线程包装 / 状态机 / 恢复（FR-13） ----------
class TestGradingRunner:
    def test_start_batch_contract_gate_403(self, unit_db, tmp_path):
        """start：契约未确认 → 403（不启线程）。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path, confirmed=False)
        with pytest.raises(AppError) as ei:
            start_batch(batch.id, db, session_factory=sessionmaker())
        assert ei.value.code == "contract_not_confirmed" and ei.value.status_code == 403

    def test_start_batch_running_409(self, unit_db, tmp_path):
        """start：批次已 running → 409。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path)
        batch.status = "running"
        db.commit()
        with pytest.raises(AppError) as ei:
            start_batch(batch.id, db, session_factory=sessionmaker())
        assert ei.value.code == "batch_already_running" and ei.value.status_code == 409

    def test_start_batch_materials_missing(self, unit_db):
        """start：提交包缺失 → materials_missing。"""
        db, _ = unit_db
        batch = _make_batch(db, zip_path=None)
        with pytest.raises(AppError) as ei:
            start_batch(batch.id, db, session_factory=sessionmaker())
        assert ei.value.code == "materials_missing"

    def test_failed_batch_can_restart(self, unit_db, tmp_path):
        """P-021：failed 批次与 interrupted 同语义可重发；start 置 running 并启动线程。"""
        db, S = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path)
        batch.status = "failed"
        db.commit()

        release = threading.Event()

        def blocking_parse(*args, **kwargs):
            """卡住线程，保证断言 running 时不与本线程竞态；随后返回空记录快速收尾。"""
            release.wait(timeout=10)
            return []

        result = start_batch(
            batch.id, db, PlanServices(parse_zip=blocking_parse), session_factory=S
        )
        assert result["status"] == "running"

        db.expire_all()
        assert db.get(Batch, batch.id).status == "running"

        release.set()
        deadline = time.time() + 10
        status = "running"
        while time.time() < deadline:
            db.expire_all()
            status = db.get(Batch, batch.id).status
            if status == "done":
                break
            time.sleep(0.05)
        assert status == "done"  # stub parse 空记录 → 线程正常收尾

    def test_thread_batch_level_failure_marks_failed(self, unit_db, tmp_path):
        """线程整批失败兜底：parse_zip 注入故障 → 线程把批次标 failed + 快照记 error。"""
        db, S = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path)

        def boom(*args, **kwargs):
            raise AppError("submissions_zip_not_found", "线程注入的整批故障", status_code=404)

        result = start_batch(batch.id, db, PlanServices(parse_zip=boom), session_factory=S)
        assert result["status"] == "running"

        deadline = time.time() + 10
        status = "running"
        while time.time() < deadline:
            db.expire_all()
            status = db.get(Batch, batch.id).status
            if status == "failed":
                break
            time.sleep(0.05)
        assert status == "failed"
        stat = db.query(BatchStat).filter(BatchStat.batch_id == batch.id).one()
        assert "submissions_zip_not_found" in (stat.snapshot or {}).get("error", "")

    def test_recover_interrupted_on_restart(self, unit_db):
        """FR-13：重启恢复——running 批次标 interrupted（可重新发起），其余状态不动。"""
        db, S = unit_db
        b_running = Batch(name="运行中", status="running")
        b_pending = Batch(name="待批", status="pending")
        b_done = Batch(name="已完成", status="done")
        db.add_all([b_running, b_pending, b_done])
        db.commit()

        recovered = recover_interrupted(session_factory=S)
        assert sorted(recovered) == sorted([b_running.id])

        db.expire_all()
        assert db.get(Batch, b_running.id).status == "interrupted"
        assert db.get(Batch, b_pending.id).status == "pending"
        assert db.get(Batch, b_done.id).status == "done"

        # 恢复后的 interrupted 批次可重新发起（STARTABLE 放行）——不实际起线程，仅验证门放行
        db.get(Batch, b_running.id).submissions_zip_path = None  # 缺材料让 start 在材料门停下
        db.commit()
        # 该批次无契约：先过契约门报 403 才说明状态门已放行（interrupted 未被 409 拦下）
        with pytest.raises(AppError) as ei:
            start_batch(b_running.id, db, session_factory=S)
        assert ei.value.code == "contract_not_confirmed"  # 越过状态门（未报 409）到达契约门

    def test_read_progress_fallback_total(self, unit_db):
        """未开批（无快照行）：total 兜底为在库学生数，done=0。"""
        db, _ = unit_db
        batch = Batch(name="未开批", status="pending")
        db.add(batch)
        db.flush()
        db.add(Student(batch_id=batch.id, sid=S_OK, name="张三"))
        db.add(Student(batch_id=batch.id, sid=S_TINY, name="王五"))
        db.commit()

        data = read_progress(db, batch.id)
        assert data["status"] == "pending"
        assert data["done"] == 0 and data["total"] == 2
        assert data["current_sid"] is None and data["failures"] == []

    def test_read_progress_surfaces_failed_error(self, unit_db):
        """P-021：failed 且快照记录 error → progress.error 原样透出。"""
        db, _ = unit_db
        batch = Batch(name="失败批次", status="failed")
        db.add(batch)
        db.flush()
        db.add(Student(batch_id=batch.id, sid=S_OK, name="张三"))
        db.add(BatchStat(batch_id=batch.id, snapshot={
            "done": 0, "total": 1, "current_sid": None, "failures": [],
            "error": "parse_zip: 提交压缩包不存在",
        }))
        db.commit()

        data = read_progress(db, batch.id)
        assert data["status"] == "failed"
        assert data["error"] == "parse_zip: 提交压缩包不存在"

    def test_read_progress_without_error_returns_none(self, unit_db):
        """P-021：failed 但快照无 error → progress.error 为 None（前端走兜底文案）。"""
        db, _ = unit_db
        batch = Batch(name="失败无原因", status="failed")
        db.add(batch)
        db.flush()
        db.add(BatchStat(batch_id=batch.id, snapshot={
            "done": 0, "total": 0, "current_sid": None, "failures": [],
        }))
        db.commit()

        data = read_progress(db, batch.id)
        assert data["status"] == "failed"
        assert data["error"] is None

    def test_read_progress_batch_not_found(self, unit_db):
        db, _ = unit_db
        with pytest.raises(AppError) as ei:
            read_progress(db, 9999)
        assert ei.value.code == "batch_not_found"

    def test_mark_batch_failed_direct(self, unit_db):
        db, _ = unit_db
        batch = Batch(name="待批", status="running")
        db.add(batch)
        db.commit()

        mark_batch_failed(db, batch.id, "parse_zip: 提交压缩包不存在")
        db.expire_all()
        b = db.get(Batch, batch.id)
        assert b.status == "failed"
        stat = db.query(BatchStat).filter(BatchStat.batch_id == batch.id).one()
        assert "parse_zip" in (stat.snapshot or {}).get("error", "")


# ---------- v0.1.1 中间产物清理：_extracted/ 每次 parse 从干净目录重建 ----------
def _dir_snapshot(directory):
    """目录递归快照：相对路径 → 文件字节（用于断言「文件数量与内容不变」）。"""
    return {
        str(p.relative_to(directory)): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


class TestExtractedDirCleanup:
    def test_second_parse_does_not_accumulate(self, unit_db, tmp_path):
        """同一提交包连续 parse 两次：文件集合与内容完全一致（不叠加成两份）。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {
            f"{S_OK}-张三.docx": _docx_bytes_with_media(
                OK_TEXT, {"word/media/image1.png": _PNG_1PX}
            ),
            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
        })
        batch = _make_batch(db, zip_path)

        parse_and_persist(batch, db, PlanServices())
        work_dir = tmp_path / "_extracted"
        first = _dir_snapshot(work_dir)
        assert first, "首次 parse 应解压出文件"

        parse_and_persist(batch, db, PlanServices())
        second = _dir_snapshot(work_dir)
        assert second == first

    def test_ghost_file_removed_by_reparse(self, unit_db, tmp_path):
        """重批场景：手动塞入的幽灵旧产物在下一次 parse 后消失（rmtree 重建而非覆盖）。"""
        db, _ = unit_db
        zip_path = _write_zip(tmp_path, {f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)})
        batch = _make_batch(db, zip_path)

        parse_and_persist(batch, db, PlanServices())
        work_dir = tmp_path / "_extracted"
        ghost = work_dir / "旧提交包残留-media-99.png"
        ghost.write_bytes(b"ghost-old-artifact")
        assert ghost.is_file()

        parse_and_persist(batch, db, PlanServices())
        assert not ghost.exists()
        assert _dir_snapshot(work_dir)  # 新产物仍然存在

    def test_upload_materials_untouched_by_parse(self, unit_db, tmp_path):
        """清理只作用于 _extracted/：同目录三材料原件 parse 前后存在且字节不变。"""
        db, _ = unit_db
        batch = _make_batch(db, None)
        upload_dir = tmp_path / "uploads" / str(batch.id)
        upload_dir.mkdir(parents=True)

        assignment = upload_dir / "assignment.docx"
        assignment.write_bytes(b"original-assignment-bytes")
        roster = upload_dir / "roster.xlsx"
        roster.write_bytes(b"original-roster-bytes")
        zip_file = upload_dir / "submissions.zip"
        zip_file.write_bytes(_zip_bytes({f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT)}))
        batch.submissions_zip_path = str(zip_file)
        db.commit()

        originals = (assignment, roster, zip_file)
        before = {p.name: p.read_bytes() for p in originals}
        parse_and_persist(batch, db, PlanServices())

        assert all(p.is_file() for p in originals)
        assert {p.name: p.read_bytes() for p in originals} == before
        assert (upload_dir / "_extracted").is_dir()
