# -*- coding: utf-8 -*-
"""结构化评分维度（FR-09 确认页表格）测试（P-026）。

覆盖：
- LLM 正常返回 4 维度 → merge_contract.dimensions 长度 4、权重和 100；
- LLM 未返回 dimensions → 从 merged_policy 权重句式兜底反解（百分比句 + 无百分号句）；
- weight 超界（120）被 pydantic 拒（ValidationError）；
- API 形状：PUT 后 GET 的 dimensions 与桩输出一致。

手法复用 tests/unit/test_llm.py：respx 拦 chat/completions、_chat_response/_tool_args 造桩、
api_client 夹具注入 LLM 假 settings（此处按需最小复制，不改既有测试）。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.engine.llm.contract_merge import (
    DimensionSpec,
    MergedContract,
    _fallback_dimensions,
    merge_contract,
)
from tests.unit.test_llm import (
    _chat_response,
    _make_roster_xlsx,
    _mock_chat,
    _tool_args,
)


@pytest.fixture()
def glm_mock(monkeypatch):
    """respx 路由器 + SQLite 内存库 + LLM 假 settings（同 test_llm.glm_mock 最小复制）。

    test_llm 的 glm_mock 是本模块私有夹具，跨模块不可见 → 在此复制（不改既有测试）。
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
    yield router, TestSession
    router.stop()
    engine.dispose()

# 【编程类作业评分契约·宽松】桩文本（含「总分=」前缀与百分号权重）
LENIENT_POLICY = (
    "【编程类作业评分契约·宽松】总分=内容切题40%+代码质量35%+报告结构15%+图表规范10%。"
    "有证据即给分，不因规范瑕疵重扣；基础分60，仅图片/内容极少/内容不相关/格式未解析只给60。"
)
# 无百分号写法（既有 M-2 桩口径）
PLAIN_POLICY = "总分构成：内容40/结构30/深度20/规范10；基础分60。"

STUB_DIMENSIONS = [
    {"name": "内容切题度", "weight": 40,
     "criteria": "看仓库链接与任务目标匹配度；宽松档有证据即给分"},
    {"name": "代码质量", "weight": 35,
     "criteria": "有证据即给分；宽松模式不因规范瑕疵重扣"},
    {"name": "报告结构", "weight": 15,
     "criteria": "结构完整有证据即给分"},
    {"name": "图表规范", "weight": 10,
     "criteria": "按图表数量与可读性给分"},
]


class TestMergedDimensions:
    def test_llm_dimensions_kept(self, glm_mock):
        """LLM 正常返回 4 维度 → 长度 4、权重和 100、criteria 保留（不触发兜底）。"""
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=_tool_args({
            "merged_policy": LENIENT_POLICY,
            "dimension_overrides": [],
            "dimensions": STUB_DIMENSIONS,
        })))

        merged = merge_contract(
            {"assignment_type": "编程类", "severity": "宽松", "base_score": 60,
             "topic_keywords": []},
            "",
        )
        assert isinstance(merged, MergedContract)
        assert len(merged.dimensions) == 4
        assert sum(d.weight for d in merged.dimensions) == 100
        assert [d.name for d in merged.dimensions] == [d["name"] for d in STUB_DIMENSIONS]
        assert all(d.criteria for d in merged.dimensions)

    def test_missing_dimensions_fallback_from_percent_policy(self, glm_mock):
        """LLM 不带 dimensions（旧录制/桩）→ 兜底解析「内容切题40%+代码质量35%+…」。"""
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=_tool_args({
            "merged_policy": LENIENT_POLICY,
            "dimension_overrides": [],
        })))

        merged = merge_contract(
            {"assignment_type": "编程类", "severity": "宽松", "base_score": 60},
            "",
        )
        assert len(merged.dimensions) == 4
        assert [(d.name, d.weight) for d in merged.dimensions] == [
            ("内容切题", 40), ("代码质量", 35), ("报告结构", 15), ("图表规范", 10),
        ]
        assert sum(d.weight for d in merged.dimensions) == 100
        assert all(d.criteria == "" for d in merged.dimensions)  # 兜底不编造要点

    def test_missing_dimensions_fallback_from_plain_policy(self, glm_mock):
        """兜底对无百分号写法「内容40/结构30/深度20/规范10」同样有效。"""
        router, _ = glm_mock
        _mock_chat(router, _chat_response(tool_args=_tool_args({
            "merged_policy": PLAIN_POLICY,
            "dimension_overrides": [],
        })))

        merged = merge_contract({"severity": "适中", "base_score": 60}, "")
        assert [(d.name, d.weight) for d in merged.dimensions] == [
            ("内容", 40), ("结构", 30), ("深度", 20), ("规范", 10),
        ]

    def test_fallback_unparseable_returns_empty(self):
        """无权重句式 → []（不瞎猜维度）。"""
        merged = MergedContract(merged_policy="只有基础分60，没有维度权重停顿。")
        assert merged.dimensions == []
        assert _fallback_dimensions(merged.merged_policy) == []

    def test_fallback_keeps_literal_sum(self):
        """权重和明显≠100 时照实返回（不强行归一）。"""
        dims = _fallback_dimensions("总分=内容切题50%+代码质量50%+报告结构10%。")
        assert [(d.name, d.weight) for d in dims] == [
            ("内容切题", 50), ("代码质量", 50), ("报告结构", 10),
        ]

    def test_weight_over_100_rejected_by_pydantic(self):
        """weight=120 违反 ge=0/le=100 → ValidationError（结构化输出校验拦截）。"""
        with pytest.raises(ValidationError):
            DimensionSpec(name="内容切题度", weight=120, criteria="")
        with pytest.raises(ValidationError):
            MergedContract(merged_policy="p", dimensions=[{"name": "x", "weight": 120}])


# ---------- API 形状：PUT → GET dimensions 一致 ----------
@pytest.fixture()
def api_client(client, monkeypatch):
    """复用 test_llm 的 api_client 手法：注入 LLM 假 settings + respx 拦截。"""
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


def _create_batch_with_materials(client) -> int:
    """走 Step1 上传链路建齐三材料的批次（同 test_llm::TestContractsRouter 手法）。"""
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

    resp = client.post("/api/batches", json={"batch_id": batch_id})
    assert resp.status_code == 200, resp.text
    return batch_id


class TestContractDimensionsApi:
    def test_put_get_dimensions_shape(self, api_client):
        """PUT 后 GET 的 dimensions 与桩输出完全一致（前端表格数据源）。"""
        client, router, _ = api_client
        batch_id = _create_batch_with_materials(client)

        _mock_chat(router, _chat_response(tool_args=_tool_args({
            "merged_policy": LENIENT_POLICY,
            "dimension_overrides": [],
            "dimensions": STUB_DIMENSIONS,
        })))

        resp = client.put(f"/api/contracts/{batch_id}", json={
            "assignment_type": "编程类",
            "severity": "宽松",
            "base_score": 60,
            "topic_keywords": [],
            "extra_requirements": "代码要能跑",
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["dimensions"] == STUB_DIMENSIONS

        got = client.get(f"/api/contracts/{batch_id}").json()
        assert got["dimensions"] == STUB_DIMENSIONS
        assert sum(d["weight"] for d in got["dimensions"]) == 100

    def test_get_unconfigured_dimensions_empty(self, api_client):
        """未配置契约 → dimensions 返回 []（确认页可空表渲染）。"""
        client, _, _ = api_client
        batch_id = _create_batch_with_materials(client)
        data = client.get(f"/api/contracts/{batch_id}").json()
        assert data["dimensions"] == []
