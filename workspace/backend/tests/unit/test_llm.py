# -*- coding: utf-8 -*-
"""LLM 层测试（L2 组件级·LLM，testing-strategy §1）。

全部走 respx 录制回放：拦截 https://open.bigmodel.cn/api/paas/v4/ 的 chat/completions，
不真调外网（key 是 placeholder 也不影响）。断言结构不锁分数：
- keyword_extract：合法响应→列表；非法 JSON→AppError；max_n 截断；
- contract_merge：mock 返回 merged_policy+overrides → 字段齐全（FR-09 结构断言）；
- scoring：score=82 → ScoreResult 字段齐全；score=120 → clamp 100；
  status 异常 → 强制 base 分且 base_only=True（封顶兜底，LLM 想给高分也不行）；
- LlmCall 留痕断言（记录写库）；
- contracts 路由集成：PUT→GET→confirm 流程 + Step1 上传链路组合（client 夹具，SQLite 内存库）。

坑记录（requirements.txt 有注）：
- openai 必须锁 2.x（3.x 用 httpx2 分叉包，respx 拦不到）；
- opentelemetry 锁 1.43.0（1.44+ 移除了 pydantic-ai import 的 _events 模块）；
- list[str] 结构化输出的 tool 参数是 {"response": [...]} 包装（typed-dict 校验）；
- ScoreResult.score 不加 ge/le 约束——120 要能通过 LLM 输出校验，由代码 clamp。
"""
from __future__ import annotations

import json

import pytest

from app.engine.llm.keyword_extract import extract_keywords
from app.engine.llm.contract_merge import MergedContract, merge_contract
from app.engine.llm.scoring import ScoreResult, score_one
from app.errors import AppError


# ---------- respx 基建 ----------
GLM_CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"


def _chat_response(content: str = "", *, tool_args: str | None = None,
                   prompt_tokens: int = 100, completion_tokens: int = 20) -> dict:
    """构造 GLM OpenAI 兼容响应。

    - tool_args：final_result 工具参数 JSON（结构化输出模式）；
      list[str] 输出的参数 schema 是 {"response": [...]}，测试里用 _tool_args 包装；
    - content：文本回答（text 输出模式：output_type=str / vision）。
    """
    if tool_args is not None:
        message: dict = {
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_test", "type": "function",
                "function": {"name": "final_result", "arguments": tool_args},
            }],
        }
        finish = "tool_calls"
    else:
        message = {"role": "assistant", "content": content}
        finish = "stop"
    return {
        "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "glm-4-flash",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                  "total_tokens": prompt_tokens + completion_tokens},
    }


def _tool_args(obj) -> str:
    """把输出对象包成 final_result 工具参数 JSON（list[str] 需要 {"response": ...} 包装）。"""
    return json.dumps({"response": obj} if isinstance(obj, list) else obj, ensure_ascii=False)


@pytest.fixture()
def glm_mock(monkeypatch):
    """respx 路由器 + SQLite 内存库（LlmCall 留痕写这里）+ settings 注入。

    返回 (router, TestSession)：
    - router：测试往上面挂 chat/completions 路由；
    - TestSession：直连留痕内存库验证 LlmCall 记录。
    """
    from types import SimpleNamespace

    import respx
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.models import Base

    # 1) settings 注入：LLM 端点/模型/key（key 是 placeholder，respx 拦截根本不会真发）
    fake = SimpleNamespace(
        llm_provider="glm",
        llm_base_url="https://open.bigmodel.cn/api/paas/v4",
        llm_api_key="placeholder-key",
        llm_model="glm-4-flash",
        data_dir="./data",
        database_url="sqlite://",
    )
    monkeypatch.setattr("app.engine.llm.provider.get_settings", lambda: fake)

    # 2) SQLite 内存库替换 SessionLocal（留痕写内存库，不碰 MySQL）
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setattr("app.engine.llm.provider.SessionLocal", TestSession)

    # 3) respx 拦截（显式 start/stop，assert_all_mocked 确保没有任何请求漏到外网）
    router = respx.mock(assert_all_mocked=True)
    router.start()
    yield router, TestSession
    router.stop()
    engine.dispose()


def _mock_chat(router, payload: dict):
    """挂 chat/completions 路由（全部 LLM 调用必经此端点），返回 route 供请求体断言。"""
    return router.post(GLM_CHAT_URL).respond(json=payload)


def _last_prompt_text(route) -> str:
    """取最后一次请求里发给 LLM 的 prompt 文本（messages 最后一条 content）。"""
    import httpx
    body = json.loads(route.calls.last.request.content.decode("utf-8"))
    return body["messages"][-1]["content"]


# ---------- keyword_extract ----------
class TestKeywordExtract:
    def test_valid_response_returns_list(self, glm_mock):
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=_tool_args(["液压传动", "调速回路", "溢流阀"])))

        kws = extract_keywords("本实验要求搭建液压传动调速回路，使用溢流阀调节缸速……", max_n=10)
        assert kws == ["液压传动", "调速回路", "溢流阀"]
        assert all(isinstance(k, str) and k for k in kws)

    def test_truncated_to_max_n(self, glm_mock):
        router, _ = glm_mock
        # LLM 多给 15 个 → 代码侧截到 3（不信 LLM 自觉）
        _mock_chat(router, _chat_response(tool_args=_tool_args([f"词{i}" for i in range(15)])))

        kws = extract_keywords("作业要求文本", max_n=3)
        assert len(kws) == 3

    def test_invalid_json_raises_app_error(self, glm_mock):
        router, _ = glm_mock
        # 响应不是合法结构化输出 → pydantic-ai 重试耗尽 → UnexpectedModelBehavior → AppError
        _mock_chat(router, _chat_response("这不是JSON，抱歉"))

        with pytest.raises(AppError):
            extract_keywords("作业要求文本")

    def test_http_error_raises_llm_unreachable(self, glm_mock):
        router, _ = glm_mock
        router.post(GLM_CHAT_URL).respond(status_code=502, json={"error": "upstream"})

        with pytest.raises(AppError) as ei:
            extract_keywords("作业要求文本")
        assert ei.value.code == "llm_unreachable"


# ---------- contract_merge ----------
class TestContractMerge:
    def test_merged_contract_fields_complete(self, glm_mock):
        router, _ = glm_mock
        payload = {
            "merged_policy": "总分构成：内容切题40/结构30/深度20/规范10；基础分60；异常封顶。",
            "dimension_overrides": [
                {"dimension": "图表规范", "change": "新增", "reason": "老师要求图表占20%"},
                {"dimension": "代码质量", "change": "加权", "reason": "老师强调代码可运行"},
                {"dimension": "内容切题", "change": "维持", "reason": "无相关要求"},
            ],
        }
        _mock_chat(router, _chat_response(tool_args=json.dumps(payload, ensure_ascii=False)))

        merged = merge_contract(
            {"assignment_type": "编程类", "severity": "严格", "base_score": 60,
             "topic_keywords": ["液压", "PLC"]},
            "图表占20%，代码要能跑",
        )
        # FR-09 结构断言：字段齐全、类型正确
        assert isinstance(merged, MergedContract)
        assert merged.merged_policy.startswith("总分构成")
        assert len(merged.dimension_overrides) == 3
        oc = merged.dimension_overrides[0]
        assert oc.dimension == "图表规范" and oc.change == "新增" and oc.reason

    def test_form_defaults_applied(self, glm_mock):
        router, _ = glm_mock
        # 表单字段缺失 → 默认（宽松/60/无特征词）写进 prompt（请求体断言）
        route = _mock_chat(router, _chat_response(tool_args=json.dumps({
            "merged_policy": "默认契约", "dimension_overrides": [],
        }, ensure_ascii=False)))

        merged = merge_contract({}, "")
        assert merged.merged_policy == "默认契约"
        prompt_text = _last_prompt_text(route)
        assert "宽松" in prompt_text and "60" in prompt_text
        assert "（无其他要求）" in prompt_text

    def test_empty_merged_policy_rejected(self, glm_mock):
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "merged_policy": "   ", "dimension_overrides": [],
        })))
        with pytest.raises(ValueError):
            merge_contract({"severity": "适中", "base_score": 60}, "")


# ---------- scoring ----------
CONTRACT = {
    "assignment_type": "报告类",
    "severity": "适中",
    "base_score": 60,
    "topic_keywords": ["液压"],
    "merged_policy": "总分构成：内容切题40/结构30/深度20/规范10；基础分60；异常封顶。",
    "dimension_overrides": [],
}

RECORD = {
    "sid": "202210120520",
    "name": "闵宇凡",
    "ext": ".docx",
    "text": "本实验搭建了液压传动调速回路，通过调节溢流阀观察缸速变化并记录数据。" * 5,
    "urls": ["https://gitee.com/x/y"],
    "parse_note": "",
}


class TestScoring:
    def test_score_normal_fields_complete(self, glm_mock):
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 82,
            "score_basis": "内容切题35/结构26/深度12/规范9",
            "comment": "报告结构完整，实验数据充分。",
            "base_only": False,
        }, ensure_ascii=False)))

        r = score_one(CONTRACT, RECORD, "normal", image_desc="", capped=False)
        assert isinstance(r, ScoreResult)
        assert r.score == 82 and 0 <= r.score <= 100
        assert r.score_basis and r.comment
        assert r.base_only is False

    def test_score_over_100_clamped(self, glm_mock):
        router, _ = glm_mock
        # LLM 想给 120 → 结构化校验放行（score 无 ge/le）→ 代码 clamp 100
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 120, "score_basis": "超纲给分", "comment": "很好", "base_only": False,
        })))

        r = score_one(CONTRACT, RECORD, "normal", capped=False)
        assert r.score == 100

    def test_score_negative_clamped(self, glm_mock):
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": -5, "score_basis": "x", "comment": "y", "base_only": False,
        })))
        assert score_one(CONTRACT, RECORD, "normal", capped=False).score == 0

    @pytest.mark.parametrize("status", ["仅图片", "内容极少", "内容不相关", "格式未解析"])
    def test_abnormal_status_forced_base(self, glm_mock, status):
        router, _ = glm_mock
        # LLM 想给 95 也不行：status 非 normal ⇒ 代码强制 base 分 + base_only
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 95, "score_basis": "LLM 自作主张", "comment": "给高分", "base_only": False,
        }, ensure_ascii=False)))

        r = score_one(CONTRACT, RECORD, status, capped=True)
        assert r.score == 60  # base_score
        assert r.base_only is True

    def test_score_basis_and_comment_kept_on_cap(self, glm_mock):
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 88, "score_basis": "依据", "comment": "评语", "base_only": False,
        }, ensure_ascii=False)))
        r = score_one(CONTRACT, RECORD, "仅图片", capped=True)
        assert r.score_basis == "依据" and r.comment == "评语"  # 依据/评语保留供复核

    def test_prompt_contains_policy_and_severity(self, glm_mock):
        router, _ = glm_mock
        route = _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 70, "score_basis": "b", "comment": "c", "base_only": False,
        })))
        score_one(CONTRACT, RECORD, "normal", capped=False)
        prompt_text = _last_prompt_text(route)
        assert "基础分60" in prompt_text          # merged_policy 内嵌
        assert "按证据给满" in prompt_text        # 适中档语义写进模板
        assert "液压" in prompt_text              # 正文摘要进 prompt

    def test_severity_semantics_three_tiers(self, glm_mock):
        router, _ = glm_mock
        route = _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 70, "score_basis": "b", "comment": "c", "base_only": False,
        })))
        strict = dict(CONTRACT, severity="严格")
        score_one(strict, RECORD, "normal", capped=False)
        assert "按规范度扣分" in _last_prompt_text(route)

    def test_image_desc_in_prompt(self, glm_mock):
        router, _ = glm_mock
        route = _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 70, "score_basis": "b", "comment": "c", "base_only": False,
        })))
        score_one(CONTRACT, RECORD, "normal", image_desc="图中为液压回路 HMI 界面截图",
                  capped=False)
        assert "液压回路 HMI 界面截图" in _last_prompt_text(route)

    # ---------- v0.1.1 Step 10：封顶与判定解耦（FR-V011-02）----------
    def test_capped_false_non_normal_keeps_llm_score(self, glm_mock):
        """capped=False 且 status 非 normal → 分数取 LLM 输出不覆盖，base_only 取 LLM 值。

        「有报告·无仓库地址」是本版新增的「异常进复核但不封顶」档：判定态仍非 normal，
        但 score 不得被压回 base_score（这是封顶态与判定态解耦的核心语义）。
        """
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 78, "score_basis": "内容完整，仅漏写仓库地址", "comment": "报告写得不错",
            "base_only": False,
        }, ensure_ascii=False)))

        r = score_one(CONTRACT, RECORD, "有报告·无仓库地址", capped=False)
        assert r.score == 78                    # LLM 输出保留（未被压到 base 60）
        assert r.base_only is False             # 取 LLM 值
        assert r.score_basis and r.comment      # 依据/评语照常保留

    def test_capped_true_non_normal_forces_base_any_score(self, glm_mock):
        """capped=True → 无论 status 字面是什么（哪怕 'normal'）都强制 base 分 + base_only。"""
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 95, "score_basis": "b", "comment": "c", "base_only": False,
        }, ensure_ascii=False)))
        r = score_one(CONTRACT, RECORD, "有报告·无仓库", capped=True)
        assert r.score == 60 and r.base_only is True

    def test_capped_false_normal_keeps_llm_score_and_base_only(self, glm_mock):
        """capped=False 且 LLM 自报 base_only=True → 尊重 LLM（不二次改判）。"""
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=json.dumps({
            "score": 62, "score_basis": "b", "comment": "c", "base_only": True,
        }, ensure_ascii=False)))
        r = score_one(CONTRACT, RECORD, "normal", capped=False)
        assert r.score == 62 and r.base_only is True

    def test_capped_default_derived_from_status_for_legacy_callers(self):
        """capped 默认 None → 内部回退到 (status != 'normal')，既有调用方语义不变。

        不发起 LLM 调用，直接校验参数默认值的回退口径（防漏改调用方崩溃）。
        """
        import inspect

        sig = inspect.signature(score_one)
        assert sig.parameters["capped"].default is None
        # 语义回退：非 normal 即封顶，normal 即不封顶
        from app.engine.llm.scoring import _resolve_capped

        assert _resolve_capped(None, "仅图片") is True
        assert _resolve_capped(None, "normal") is False
        assert _resolve_capped(True, "normal") is True
        assert _resolve_capped(False, "仅图片") is False


# ---------- max_tokens 上限下发（决策 D-19） ----------
class TestMaxTokensSetting:
    def test_max_tokens_reaches_request_body(self, glm_mock):
        """call_llm 的 max_tokens 经 model_settings 下发 → 请求体 max_completion_tokens 字段。

        pydantic-ai 1.0.18 的 OpenAIChatModel 把 ModelSettings.max_tokens 映射为
        OpenAI 兼容请求体的 max_completion_tokens（models/openai.py:496）。
        """
        router, _ = glm_mock
        route = _mock_chat(router, _chat_response(tool_args=_tool_args(["液压", "回路"])))

        extract_keywords("作业要求文本")

        body = json.loads(route.calls.last.request.content.decode("utf-8"))
        assert body["max_completion_tokens"] == 300  # keyword_extract 的上限


# ---------- LlmCall 留痕 ----------
class TestLlmCallTrail:
    def test_call_recorded_with_tokens_and_latency(self, glm_mock):
        router, TestSession = glm_mock
        _mock_chat(router, _chat_response(tool_args=_tool_args(["液压", "回路"]),
                                          prompt_tokens=123, completion_tokens=45))

        extract_keywords("作业要求文本")

        from sqlalchemy import select
        from app.models import LlmCall
        with TestSession() as db:
            rows = db.execute(select(LlmCall)).scalars().all()
            assert len(rows) == 1
            row = rows[0]
            assert row.function_name == "keyword_extract"
            assert row.request_digest and "作业要求文本" in row.request_digest
            assert row.response_digest and "液压" in row.response_digest
            assert row.latency_ms is not None and row.latency_ms >= 0
            assert row.prompt_tokens == 123
            assert row.completion_tokens == 45

    def test_failure_still_recorded(self, glm_mock):
        router, TestSession = glm_mock
        router.post(GLM_CHAT_URL).respond(status_code=500, json={"error": "boom"})

        with pytest.raises(AppError):
            extract_keywords("作业要求文本")

        from sqlalchemy import select
        from app.models import LlmCall
        with TestSession() as db:
            rows = db.execute(select(LlmCall)).scalars().all()
            assert len(rows) == 1
            assert rows[0].response_digest is None  # 无响应


# ---------- contracts 路由集成（PUT→GET→confirm + Step1 上传链路） ----------
@pytest.fixture()
def api_client(client, monkeypatch):
    """在集成夹具（client）之上再注入 LLM settings 假件 + respx。

    client 已提供：tmp data 目录 + SQLite 内存库 + get_db 覆盖；
    这里补 provider 层的 settings / SessionLocal（留痕独立内存库，互不影响）。
    """
    from types import SimpleNamespace

    import respx
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.models import Base

    fake = SimpleNamespace(
        llm_provider="glm",
        llm_base_url="https://open.bigmodel.cn/api/paas/v4",
        llm_api_key="placeholder-key",
        llm_model="glm-4-flash",
        data_dir="./data",
        database_url="sqlite://",
    )
    monkeypatch.setattr("app.engine.llm.provider.get_settings", lambda: fake)

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setattr("app.engine.llm.provider.SessionLocal", TestSession)

    router = respx.mock(assert_all_mocked=True)
    router.start()
    yield client, router, TestSession
    router.stop()
    engine.dispose()


def _merged_payload(policy="总分构成：内容40/结构30/深度20/规范10；基础分60。"):
    return {
        "merged_policy": policy,
        "dimension_overrides": [
            {"dimension": "图表规范", "change": "新增", "reason": "要求图表占20%"},
        ],
    }


def _make_roster_xlsx():
    """构造最小花名册 xlsx（学号/姓名两列）。"""
    import io

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["学号", "姓名"])
    ws.append(["202210120520", "闵宇凡"])
    ws.append(["202210120521", "张三"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


class TestContractsRouter:
    def _create_batch_with_materials(self, client):
        """走 Step1 上传链路建齐三材料的批次（组合测试）。"""
        import io

        assignment = io.BytesIO("实验要求：搭建液压调速回路，撰写报告".encode("utf-8"))
        resp = client.post("/api/uploads/assignment",
                           files={"file": ("assignment.md", assignment, "text/markdown")})
        assert resp.status_code == 200, resp.text
        batch_id = resp.json()["batch_id"]

        resp = client.post("/api/uploads/submissions", data={"batch_id": str(batch_id)},
                           files={"file": ("submissions.zip", io.BytesIO(b"PK\x05\x06" + b"\x00" * 18),
                                           "application/zip")})
        assert resp.status_code == 200, resp.text

        resp = client.post("/api/uploads/roster", data={"batch_id": str(batch_id)},
                           files={"file": ("roster.xlsx", _make_roster_xlsx(),
                                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert resp.status_code == 200, resp.text

        # 建批次门闩（FR-04：三材料齐备才放行）
        resp = client.post("/api/batches", json={"batch_id": batch_id})
        assert resp.status_code == 200, resp.text
        return batch_id

    def test_put_get_confirm_flow(self, api_client):
        client, router, _ = api_client
        batch_id = self._create_batch_with_materials(client)

        # PUT 契约（respx 拦 merge_contract 的 GLM 调用）
        _mock_chat(router, _chat_response(tool_args=json.dumps(_merged_payload(), ensure_ascii=False)))
        resp = client.put(f"/api/contracts/{batch_id}", json={
            "assignment_type": "报告类",
            "severity": "适中",
            "base_score": 60,
            "topic_keywords": ["液压", "调速"],
            "extra_requirements": "图表占20%",
        })
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["merged_policy"].startswith("总分构成")           # FR-09 确认页数据源
        assert data["dimension_overrides"][0]["dimension"] == "图表规范"
        assert data["confirmed_by_teacher"] is False

        # GET 读取（含 overrides 与门状态）
        resp = client.get(f"/api/contracts/{batch_id}")
        assert resp.status_code == 200
        got = resp.json()
        assert got["severity"] == "适中" and got["base_score"] == 60
        assert got["topic_keywords"] == ["液压", "调速"]
        assert len(got["dimension_overrides"]) == 1
        assert got["confirmed_by_teacher"] is False

        # confirm 置门（FR-09）
        resp = client.post(f"/api/contracts/{batch_id}/confirm")
        assert resp.status_code == 200
        assert resp.json()["confirmed_by_teacher"] is True

        # 再 GET：confirmed=true（Step 5 start 门据此放行）
        resp = client.get(f"/api/contracts/{batch_id}")
        assert resp.json()["confirmed_by_teacher"] is True

    def test_put_resets_confirm_gate(self, api_client):
        client, router, _ = api_client
        batch_id = self._create_batch_with_materials(client)

        _mock_chat(router, _chat_response(tool_args=json.dumps(_merged_payload(), ensure_ascii=False)))
        assert client.put(f"/api/contracts/{batch_id}", json={"severity": "宽松"}).status_code == 200
        assert client.post(f"/api/contracts/{batch_id}/confirm").status_code == 200

        # 契约变更 → 门重置
        _mock_chat(router, _chat_response(tool_args=json.dumps(_merged_payload("修改后的契约"), ensure_ascii=False)))
        resp = client.put(f"/api/contracts/{batch_id}", json={"severity": "严格"})
        assert resp.status_code == 200
        resp = client.get(f"/api/contracts/{batch_id}")
        assert resp.json()["confirmed_by_teacher"] is False

    def test_get_unconfigured_returns_defaults(self, api_client):
        client, router, _ = api_client
        batch_id = self._create_batch_with_materials(client)
        resp = client.get(f"/api/contracts/{batch_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["confirmed_by_teacher"] is False
        assert data["merged_policy"] == "" and data["base_score"] == 60

    def test_confirm_before_put_rejected(self, api_client):
        client, router, _ = api_client
        batch_id = self._create_batch_with_materials(client)
        resp = client.post(f"/api/contracts/{batch_id}/confirm")
        assert resp.status_code == 400
        assert resp.json()["code"] == "contract_not_ready"

    def test_put_invalid_severity_rejected(self, api_client):
        client, router, _ = api_client
        batch_id = self._create_batch_with_materials(client)
        resp = client.put(f"/api/contracts/{batch_id}", json={"severity": "超严格"})
        assert resp.status_code == 400
        assert resp.json()["code"] == "invalid_severity"

    def test_put_invalid_base_score_rejected(self, api_client):
        client, router, _ = api_client
        batch_id = self._create_batch_with_materials(client)
        resp = client.put(f"/api/contracts/{batch_id}", json={"base_score": 150})
        assert resp.status_code == 422  # pydantic ge/le 校验

    def test_contract_for_missing_batch_404(self, api_client):
        client, router, _ = api_client
        assert client.get("/api/contracts/9999").status_code == 404
