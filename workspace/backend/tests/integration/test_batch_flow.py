# -*- coding: utf-8 -*-
"""批次全流程集成测试（L3 轨迹级，testing-strategy §3 场景 1/3/4 组合）。

TestClient 走 HTTP 全流程：上传三材料 → 建批次 → 解析入库 → 对账 → 建契约
→ confirm → start（403 前置断言）→ progress 轮询到 done → results 初步可见。

LLM 全部走 respx 拦截（merge_contract 与 score 各挂动态 handler，真端点 0 调用，
assert_all_mocked=True 确保任何漏网请求直接报错）。批改线程用与请求侧同库的
sessionmaker 注入（SQLite 内存库 + StaticPool 共享）。

坑对齐（test_llm.py 已验证）：
- openai 锁 2.x → respx 拦 httpx 请求有效；
- 结构化输出 tool 参数：list[str] 是 {"response": [...]} 包装；MergedContract/ScoreResult 直接是对象 JSON。
"""
from __future__ import annotations

import io
import json
import time
import zipfile

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.engine.llm.scoring import ScoreResult
from app.main import app
from app.models import Base, Grade

GLM_CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"

S_OK = "202301001"
S_TINY = "202301003"

OK_TEXT = (
    "本实验基于液压传动平台搭建了调速回路，完成溢流阀参数整定并记录缸速数据，"
    "分析了压力损失来源，最后总结实验结论并提出改进方案。"
)


def _chat_response(tool_args: str) -> dict:
    """GLM OpenAI 兼容响应（结构化输出 = final_result 工具调用）。"""
    return {
        "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "glm-4-flash",
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant", "content": None,
                "tool_calls": [{
                    "id": "call_test", "type": "function",
                    "function": {"name": "final_result", "arguments": tool_args},
                }],
            },
            "finish_reason": "tool_calls",
        }],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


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


def _roster_xlsx() -> io.BytesIO:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["学号", "姓名"])
    ws.append([S_OK, "张三"])
    ws.append([S_TINY, "王五"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@pytest.fixture()
def flow(client, monkeypatch):
    """在 client（隔离 data + get_db 覆盖）之上补齐批改全流程的测试基建。

    - LLM settings 假件 + provider SessionLocal 指向请求侧同库（留痕可见、不碰 MySQL）；
    - respx 全拦截 + 动态 handler：按 prompt 内容区分 merge/score 调用（真端点 0 调用）；
    - 返回 (client, db_session, router)；
    - batch 线程会话工厂 = 请求侧同库 sessionmaker（注入 start_batch 用）；
      TestClient 请求侧的 get_db 覆盖与线程工厂共享 StaticPool 同一内存库。
    """
    import respx

    # 请求侧内存库（client 夹具已建库，这里取它同一个 sessionmaker）——从依赖覆盖里拿
    from app.db import get_db as _get_db

    override = app.dependency_overrides[_get_db]
    # 重建一个绑定同一 StaticPool 的 sessionmaker 不可行（engine 在夹具闭包里），
    # 改用「每次调用 override 生成新会话」的工厂包装——同一 engine，等价线程工厂。
    def thread_session_factory():
        return next(override())

    fake = type("S", (), {})()
    fake.llm_provider = "glm"
    fake.llm_base_url = "https://open.bigmodel.cn/api/paas/v4"
    fake.llm_api_key = "placeholder-key"
    fake.llm_model = "glm-4-flash"
    fake.data_dir = None  # provider 不用
    fake.database_url = "sqlite://"
    monkeypatch.setattr("app.engine.llm.provider.get_settings", lambda: fake)
    monkeypatch.setattr("app.engine.llm.provider.SessionLocal", thread_session_factory)
    # 关键：HTTP 路由 start_batch(batch_id, db) 不传 session_factory，线程回退到
    # grading_runner.SessionLocal —— 必须 patch 到请求侧同库工厂，否则线程会连真远程 MySQL
    monkeypatch.setattr("app.services.grading_runner.SessionLocal", thread_session_factory)

    router = respx.mock(assert_all_mocked=True)
    router.start()
    yield client, override, router, thread_session_factory
    router.stop()


def _mock_chat(router):
    """GLM chat 端点单路由动态分发（respx 同 URL 路由按注册顺序先命中先赢，
    merge/score 分开挂会互相抢——统一入口按 prompt 特征分发）：
    - 「评分契约生成器」→ merge_contract 的 MergedContract 结构化输出；
    - 其余（评分模型）→ ScoreResult 结构化输出（真 score_one 封顶逻辑照常执行）。
    """

    def handler(request):
        body = json.loads(request.content.decode("utf-8"))
        prompt = body["messages"][-1]["content"]
        if "评分契约生成器" in prompt:
            return httpx.Response(200, json=_chat_response(json.dumps({
                "merged_policy": "总分构成：内容切题40/结构30/深度20/规范10；基础分60；异常封顶。",
                "dimension_overrides": [
                    {"dimension": "图表规范", "change": "新增", "reason": "要求图表占20%"},
                ],
            }, ensure_ascii=False)))
        assert "评分模型" in prompt  # score prompt 特征（scoring._PROMPT_TMPL）
        return httpx.Response(200, json=_chat_response(json.dumps({
            "score": 85,
            "score_basis": "内容切题45/结构25/深度10/规范5",
            "comment": "报告完整，数据充分。",
            "base_only": False,
        }, ensure_ascii=False)))

    router.post(GLM_CHAT_URL).side_effect = handler


def _upload_materials(client) -> int:
    """三材料上传 + 建批次门闩 → batch_id（S_OK 正常 / S_TINY 内容极少）。"""
    resp = client.post(
        "/api/uploads/assignment",
        files={"file": ("assignment.md", io.BytesIO("实验要求：搭建液压调速回路，撰写报告".encode("utf-8")), "text/markdown")},
    )
    assert resp.status_code == 200, resp.text
    batch_id = resp.json()["batch_id"]

    resp = client.post(
        "/api/uploads/submissions",
        data={"batch_id": str(batch_id)},
        files={"file": ("submissions.zip",
                        io.BytesIO(_zip_bytes({
                            f"{S_OK}-张三.docx": _docx_bytes(OK_TEXT),
                            f"{S_TINY}-王五.docx": _docx_bytes("实验"),
                        })),
                        "application/zip")},
    )
    assert resp.status_code == 200, resp.text

    resp = client.post(
        "/api/uploads/roster",
        data={"batch_id": str(batch_id)},
        files={"file": ("roster.xlsx", _roster_xlsx(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp.status_code == 200, resp.text

    resp = client.post("/api/batches", json={"batch_id": batch_id})
    assert resp.status_code == 200, resp.text
    return batch_id


def _wait_progress(client, batch_id: int, want_status: str, timeout: float = 15.0) -> dict:
    """progress 轮询直到批次达到期望状态（FR-11 前端口径：2s 轮询，测试加速为 0.1s）。"""
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        resp = client.get(f"/api/batches/{batch_id}/progress")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last["status"] == want_status:
            return last
        time.sleep(0.1)
    raise AssertionError(f"轮询超时：期望 {want_status}，最后状态 {last}")


class TestBatchFlow:
    def test_full_flow_upload_to_results(self, flow):
        """场景 1（快乐路径）+ 场景 4（契约门）：上传→解析→对账→契约→confirm→
        start(403 前置)→start→progress 到 done→results 初步可见。"""
        client, override, router, thread_factory = flow
        from app.services.grading_runner import start_batch

        batch_id = _upload_materials(client)

        # 解析入库（start 前置端点；名单供对账联动）
        resp = client.post(f"/api/batches/{batch_id}/parse")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["students"] == 2 and data["skipped"] == 0
        assert data["records"] == sorted([S_OK, S_TINY])

        # 对账（FR-05/06/07）
        resp = client.get(f"/api/batches/{batch_id}/reconciliation")
        assert resp.status_code == 200, resp.text
        rec = resp.json()
        assert rec["total"] == 2
        assert {s["sid"] for s in rec["present"]} == {S_OK, S_TINY}
        assert rec["missing"] == []

        # 契约 PUT（merge 走 respx）→ 未确认时 start 必须 403（场景 4 前置）
        _mock_chat(router)
        resp = client.put(f"/api/contracts/{batch_id}", json={
            "assignment_type": "报告类",
            "severity": "适中",
            "base_score": 60,
            "topic_keywords": ["液压", "调速"],
            "extra_requirements": "图表占20%",
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["confirmed_by_teacher"] is False

        resp = client.post(f"/api/batches/{batch_id}/start")
        assert resp.status_code == 403, resp.text
        assert resp.json()["code"] == "contract_not_confirmed"

        # confirm（FR-09）→ start 放行（线程内独立 Session 跑固定计划）
        resp = client.post(f"/api/contracts/{batch_id}/confirm")
        assert resp.status_code == 200, resp.text

        resp = client.post(f"/api/batches/{batch_id}/start")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "running"

        # 进度轮询到 done（FR-11）
        progress = _wait_progress(client, batch_id, "done")
        assert progress["done"] == 2 and progress["total"] == 2
        assert progress["current_sid"] is None
        assert progress["failures"] == []  # 无失败（FR-12 未触发）

        # results 初步可见（Step 6 的完整结果页另做，这里验证评分数据已可查）
        db = next(override())
        try:
            grades = db.query(Grade).all()
            assert len(grades) == 2
            by_score = sorted(g.machine_score for g in grades)
            assert by_score == [60, 85]  # 正常 85 / 内容极少封顶 60（真 score_one 兜底）
            assert sorted(g.base_only for g in grades) == [False, True]
            assert all(g.status == "done" for g in grades)
            assert all(g.final_score == g.machine_score for g in grades)
        finally:
            db.close()

        # start 再触发 → 200（2026-11-19 用户拍板：done 加入 STARTABLE=重批语义，
        # 全量重跑覆盖旧结果；解析修复/契约调整后重批是合法路径。原「不可重开」
        # 断言随语义变更废除——重批会清 Grade/改分留痕，前端按钮 Modal 已警示）
        resp = client.post(f"/api/batches/{batch_id}/start")
        assert resp.status_code == 200

    def test_progress_visible_before_start(self, flow):
        """未开批：progress 返回 pending + total 兜底为在库学生数（FR-11 轮询可先行接入）。"""
        client, override, router, thread_factory = flow
        batch_id = _upload_materials(client)
        client.post(f"/api/batches/{batch_id}/parse")

        resp = client.get(f"/api/batches/{batch_id}/progress")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["status"] == "pending"
        assert data["done"] == 0 and data["total"] == 2

    def test_start_unknown_batch_404(self, flow):
        client, _, _, _ = flow
        assert client.post("/api/batches/9999/start").status_code == 404
        assert client.get("/api/batches/9999/progress").status_code == 404
        assert client.post("/api/batches/9999/parse").status_code == 404

    def test_parse_without_zip_400(self, flow):
        client, override, router, thread_factory = flow
        # 建批次但只传作业要求（缺提交包）
        resp = client.post(
            "/api/uploads/assignment",
            files={"file": ("assignment.md", io.BytesIO("要求".encode("utf-8")), "text/markdown")},
        )
        batch_id = resp.json()["batch_id"]
        resp = client.post(f"/api/batches/{batch_id}/parse")
        assert resp.status_code == 400
        assert resp.json()["code"] == "materials_missing"


class TestInterruptionSemantics:
    def test_restart_marks_running_interrupted(self, flow, monkeypatch):
        """场景 3（中断恢复）：start 后把库内 status 改回 running 模拟「重启前死亡运行态」
        → startup 恢复函数把它标 interrupted → start 可重新发起（FR-13）。"""
        client, override, router, thread_factory = flow
        from app.main import recover_running_batches
        from app.services.grading_runner import start_batch

        _mock_chat(router)
        batch_id = _upload_materials(client)
        client.post(f"/api/batches/{batch_id}/parse")
        client.put(f"/api/contracts/{batch_id}", json={"severity": "适中", "base_score": 60})
        client.post(f"/api/contracts/{batch_id}/confirm")

        # 正常 start 等它跑完（线程用真实现 + respx 假 LLM）
        resp = client.post(f"/api/batches/{batch_id}/start")
        assert resp.status_code == 200, resp.text
        _wait_progress(client, batch_id, "done")

        # 模拟「重启前」：把状态改回 running（死亡运行态）
        from app.models import Batch as BatchModel
        db = next(override())
        try:
            b = db.get(BatchModel, batch_id)
            b.status = "running"
            db.commit()
        finally:
            db.close()

        # startup 恢复（单测直接调恢复函数，等价 main.py startup 事件）
        recovered = recover_running_batches()
        assert batch_id in recovered

        resp = client.get(f"/api/batches/{batch_id}/progress")
        assert resp.json()["status"] == "interrupted"

        # interrupted 可重新发起（STARTABLE 放行；先重置确认门已 confirm 过，直接 start）
        _mock_chat(router)
        resp = client.post(f"/api/batches/{batch_id}/start")
        assert resp.status_code == 200, resp.text
        progress = _wait_progress(client, batch_id, "done")
        assert progress["done"] == 2 and progress["total"] == 2
