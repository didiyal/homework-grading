# -*- coding: utf-8 -*-
"""雨课堂路由与状态机单测（v0.2.0 Step 1+2）：fake worker，零真接口。

覆盖：
- GET /session 三态快照（disconnected / connecting+qr / connected），
  断言零凭证字段回传；
- 服务重启同步：库有行 + 内存 disconnected → 视为已连接；
- POST /connect 冲突门（already_connected 409 / connecting 409）；
- DELETE /session 断开清行；
- GET /classes、/classes/{id}/exams（type=5 过滤 + 字段投影）、
  /classes/{id}/exams/gradable（P-043 全班批量判定：混合结果/单场失败降级/
  TTL 缓存命中/force=1 强刷/无试卷空 results）、
  /exams/{id}（详情聚合 + stats 失败降级；P-044 60s TTL 缓存命中零调用/
  force=1 强刷/TTL 过期重取/降级形态入缓存）、
  /exams/{id}/gradable（P-040 可批改判定：有主观题/空/AppError 三分支）、
  /exams/{id}/paper（P-042 试卷预览轻端点：有题只发 1 个雨课堂请求/无主观题降级/422）、
  /exams/{id} user_list（P-040：第一主观题名单 + 无主观题/失败降级双分支）；
- 无会话行调数据端点 → 400 yuketang_not_connected。
"""
from __future__ import annotations

import pytest

from app.errors import AppError
from app.integrations.yuketang import auth
from tests.unit.ykt_common import (
    load_fixture,
    make_session_row,
    patch_fixed_key,
)

# ------------------------------------------------------------------
# 夹具：每测前后复位模块级状态机（防串测）
# ------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_state():
    # 复位全部 yuketang 进程内缓存（P-043 gradable / P-044 detail），防串测
    from app.routers.yuketang import _reset_detail_cache, _reset_gradable_cache

    auth._reset_state()
    _reset_gradable_cache()
    _reset_detail_cache()
    yield
    auth._reset_state()
    _reset_gradable_cache()
    _reset_detail_cache()


@pytest.fixture()
def api_module():
    from app.integrations.yuketang import api

    return api


# ------------------------------------------------------------------
# 会话三件套
# ------------------------------------------------------------------

def test_session_disconnected(client):
    r = client.get("/api/yuketang/session")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["state"] == "disconnected"
    # 零凭证字段：cookie 明文/密文/qr_image 都不在响应里
    assert "cookie_encrypted" not in body and "qr_image" not in body


def test_session_restart_sync_connected(client, db, monkeypatch):
    """服务重启场景：库有行、内存态丢失 → 快照视为已连接。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    body = client.get("/api/yuketang/session").json()
    assert body["state"] == "connected"
    assert body["connected_at"] is not None
    assert body["wx_user_id"] is None
    assert "cookie_encrypted" not in body
    assert "qr_image" not in body


def test_session_failed_qr_flow_yields_to_db_row(client, db, monkeypatch):
    """2026-11-25 真数据实测：库有有效会话行 + 内存 failed（误点的扫码流程
    超时）→ 快照必须以库为准报 connected（过程态不得压过有效会话）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    auth._set_state(
        state="failed", failed_reason="扫码超时（180 秒内未检测到登录）",
        connected_at=None, wx_user_id=None,
    )
    body = client.get("/api/yuketang/session").json()
    assert body["state"] == "connected"
    assert body["failed_reason"] is None
    assert body["connected_at"] is not None


def test_connect_then_conflicts(client, db, monkeypatch):
    """connect 全流程（fake worker）：connecting 态 → 409 → 完成 → 409。"""
    patch_fixed_key(monkeypatch)
    spawned = []
    monkeypatch.setattr(auth, "_spawn_worker", lambda: spawned.append(True))

    # 无行：可以发起
    r = client.post("/api/yuketang/connect")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "state": "connecting"}
    assert len(spawned) == 1

    # connecting 中再次发起 → 409 connecting
    r = client.post("/api/yuketang/connect")
    assert r.status_code == 409
    assert r.json()["code"] == "yuketang_connecting"

    # 模拟 worker 推进：二维码出现 → GET /session 带 qr_image
    auth._set_state(qr_image="ZmFrZS1wbmc=")
    snap = client.get("/api/yuketang/session").json()
    assert snap["state"] == "connecting"
    assert snap["qr_image"] == "ZmFrZS1wbmc="

    # 模拟扫码成功：密文落库 + 状态置 connected
    token = make_session_row(db).cookie_encrypted
    auth._set_state(state="connected", qr_image=None)
    snap = client.get("/api/yuketang/session").json()
    assert snap["state"] == "connected"
    assert snap["connected_at"] is not None
    assert "qr_image" not in snap

    # 已连接再次发起 → 409 already_connected
    r = client.post("/api/yuketang/connect")
    assert r.status_code == 409
    assert r.json()["code"] == "yuketang_already_connected"
    assert token  # 密文在库，未在响应出现


def test_failed_state_exposes_reason(client, db, monkeypatch):
    """worker 失败 → failed 态带原因，可再次发起 connect。"""
    patch_fixed_key(monkeypatch)
    monkeypatch.setattr(auth, "_spawn_worker", lambda: None)
    assert client.post("/api/yuketang/connect").status_code == 200
    auth._set_state(state="failed", failed_reason="扫码超时（180 秒内未检测到登录）")
    snap = client.get("/api/yuketang/session").json()
    assert snap["state"] == "failed"
    assert "扫码超时" in snap["failed_reason"]
    # failed 可重试（无行场景）
    auth._reset_state()
    r = client.post("/api/yuketang/connect")
    assert r.status_code == 200


def test_disconnect_clears_row_and_state(client, db, monkeypatch):
    """DELETE /session：清库行 + 复位状态；幂等。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    auth._set_state(state="connected")
    r = client.delete("/api/yuketang/session")
    assert r.status_code == 200
    assert r.json()["state"] == "disconnected"
    from app.models import YuketangSession

    assert db.query(YuketangSession).first() is None
    snap = client.get("/api/yuketang/session").json()
    assert snap["state"] == "disconnected"
    # 再删一次也 OK
    assert client.delete("/api/yuketang/session").status_code == 200


# ------------------------------------------------------------------
# 数据端点
# ------------------------------------------------------------------

def test_classes_requires_connection(client):
    r = client.get("/api/yuketang/classes")
    assert r.status_code == 400
    assert r.json()["code"] == "yuketang_not_connected"


def test_classes_returns_tree(client, db, monkeypatch, api_module):
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    monkeypatch.setattr(
        api_module, "courses_list",
        lambda client_: [
            type("C", (), {"model_dump": lambda self: {
                "id": 900001, "name": "测试课程A",
                "classrooms": [{"id": 910001, "name": "2026秋-(01)000T0001",
                                 "term": 202601, "students_count": 40, "course_id": 900001}],
            }})(),
        ],
    )
    r = client.get("/api/yuketang/classes")
    assert r.status_code == 200
    body = r.json()
    assert body["courses"][0]["id"] == 900001
    assert body["courses"][0]["classrooms"][0]["students_count"] == 40


def test_classroom_exams_filters_type5(client, db, monkeypatch, api_module):
    """teach_log 全量 → 路由层只留 type=5，并投影指定字段。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    acts = [
        api_module.Activity.model_validate(a)
        for a in load_fixture("teach_log.json")["data"]["activities"]
    ]
    monkeypatch.setattr(api_module, "teach_log", lambda client_, cid: acts)
    r = client.get("/api/yuketang/classes/910001/exams")
    assert r.status_code == 200
    body = r.json()
    assert body["classroom_id"] == 910001
    exams = body["exams"]
    assert [e["id"] for e in exams] == [920001, 920003]  # type=14 课件被滤掉
    first = exams[0]
    for key in ("id", "courseware_id", "title", "create_time", "finished",
                "unfinished", "total_score", "problem_count", "is_single_paper", "deadline"):
        assert key in first
    assert first["title"] == "软件工程实验一(样例)"
    assert first["finished"] == 73 and first["unfinished"] == 7


def test_exam_detail_aggregates(client, db, monkeypatch, api_module):
    """详情聚合：problems + stats_basic/stats_user；stats 失败降级为 error 字段。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    problems = [
        api_module.SubjectProblem.model_validate(p)
        for p in load_fixture("subj_problem_list.json")["data"]["problem_list"]
    ]
    monkeypatch.setattr(api_module, "subj_problem_list", lambda c, cid, eid: problems)
    monkeypatch.setattr(
        api_module, "subj_user_list",
        lambda c, cid, eid, pid, page_size=100: [],  # P-040：名单单独测，这里占位防真请求
    )
    monkeypatch.setattr(
        api_module, "stats_user_full",
        lambda c, cid, eid: ([], {}),  # 摘要/全班形态单独测，这里占位防真请求
    )
    monkeypatch.setattr(
        api_module, "stats_basic", lambda c, cid, eid: load_fixture("stats_basic.json")["data"]
    )

    def _boom(c, cid, eid):
        raise AppError("yuketang_session_expired", "登录态失效", status_code=401)

    monkeypatch.setattr(api_module, "stats_user", _boom)
    r = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    assert body["exam_id"] == 920001 and body["classroom_id"] == 910001
    assert body["problems"][0]["content"]["ProblemID"] == 930001
    assert body["stats_basic"]["finished"] == 73
    assert body["stats_user"] == {"error": "yuketang_session_expired", "message": "登录态失效"}


# ------------------------------------------------------------------
# P-040：gradable 轻端点 + 详情聚合 user_list
# ------------------------------------------------------------------

def _mock_problems(monkeypatch, api_module, rows=None) -> None:
    """把 subj_problem_list mock 成 fixtures 题目（或指定行/异常）。"""
    if rows is None:
        rows = load_fixture("subj_problem_list.json")["data"]["problem_list"]
    if isinstance(rows, Exception):
        def _raise(c, cid, eid):
            raise rows
        monkeypatch.setattr(api_module, "subj_problem_list", _raise)
    else:
        problems = [api_module.SubjectProblem.model_validate(p) for p in rows]
        monkeypatch.setattr(api_module, "subj_problem_list", lambda c, cid, eid: problems)


def test_exam_gradable_true(client, db, monkeypatch, api_module):
    """有主观题 → gradable=true + subjective_count=题数。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    _mock_problems(monkeypatch, api_module)
    r = client.get("/api/yuketang/exams/920001/gradable", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    assert body == {"ok": True, "gradable": True, "subjective_count": 1}


def test_exam_gradable_empty(client, db, monkeypatch, api_module):
    """problem_list 空（雨课堂不报错但无主观题）→ gradable=false。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    _mock_problems(monkeypatch, api_module, rows=[])
    r = client.get("/api/yuketang/exams/920001/gradable", params={"classroom_id": 910001})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "gradable": False, "subjective_count": 0}


def test_exam_gradable_app_error(client, db, monkeypatch, api_module):
    """无主观题考试雨课堂 subj_problem_list 500（AppError）→ 200 + gradable=false。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    _mock_problems(
        monkeypatch, api_module,
        rows=AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502),
    )
    r = client.get("/api/yuketang/exams/920001/gradable", params={"classroom_id": 910001})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "gradable": False, "subjective_count": 0}


def test_exam_gradable_requires_classroom_param(client, db, monkeypatch):
    """classroom_id 缺失 → 422（FastAPI Query 校验）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    r = client.get("/api/yuketang/exams/920001/gradable")
    assert r.status_code == 422


# ------------------------------------------------------------------
# P-042：paper 试卷预览轻端点（只调 subj_problem_list 1 个雨课堂请求）
# ------------------------------------------------------------------

def _forbid_other_ykt_calls(monkeypatch, api_module) -> None:
    """把 subj_problem_list 以外的雨课堂接口封装全部打桩成失败：

    paper 轻端点一旦误调 stats/user_list/teach_log 等重接口，测试立刻炸。
    """
    def _boom(*args, **kwargs):
        raise AssertionError("paper 轻端点只允许调 subj_problem_list，不得拉其他雨课堂接口")

    for name in (
        "courses_list", "teach_log", "subj_user_list", "correction",
        "page_students", "stats_basic", "stats_user", "stats_user_full",
    ):
        monkeypatch.setattr(api_module, name, _boom)


def test_exam_paper_returns_problems_with_single_ykt_call(client, db, monkeypatch, api_module):
    """有题正常返回：problems 模型 dict 原样输出，且全程只调 subj_problem_list。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    fixture_rows = load_fixture("subj_problem_list.json")["data"]["problem_list"]
    problems = [api_module.SubjectProblem.model_validate(p) for p in fixture_rows]

    call_count = {"n": 0}

    def _fake_problems(c, cid, eid):
        call_count["n"] += 1
        assert (cid, eid) == (910001, 920001)
        return problems

    monkeypatch.setattr(api_module, "subj_problem_list", _fake_problems)
    _forbid_other_ykt_calls(monkeypatch, api_module)

    r = client.get("/api/yuketang/exams/920001/paper", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    assert call_count["n"] == 1  # 1 个雨课堂请求，无分页串行
    assert body == {
        "ok": True,
        "exam_id": 920001,
        "problems": [p.model_dump() for p in problems],
    }
    assert body["problems"][0]["content"]["ProblemID"] == 930001
    assert "note" not in body


def test_exam_paper_degrades_when_no_subjective(client, db, monkeypatch, api_module):
    """无主观题考试雨课堂 500（AppError）→ 200 空 problems + note（不抛 500）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)

    def _raise(c, cid, eid):
        raise AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502)

    monkeypatch.setattr(api_module, "subj_problem_list", _raise)
    _forbid_other_ykt_calls(monkeypatch, api_module)

    r = client.get("/api/yuketang/exams/920001/paper", params={"classroom_id": 910001})
    assert r.status_code == 200
    assert r.json() == {
        "ok": True,
        "exam_id": 920001,
        "problems": [],
        "note": "该考试可能无主观题（yuketang_request_failed）",
    }


def test_exam_paper_requires_classroom_param(client, db, monkeypatch):
    """classroom_id 缺失 → 422（FastAPI Query 校验，在构建客户端之前拦截）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    r = client.get("/api/yuketang/exams/920001/paper")
    assert r.status_code == 422


def test_exam_detail_includes_user_list(client, db, monkeypatch, api_module):
    """详情聚合 user_list：problem_id 用第一主观题 ProblemID，page_size=PAGE_SIZE_USERS。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    _mock_problems(monkeypatch, api_module)

    captured: dict = {}

    def _fake_user_list(c, cid, eid, pid, page_size=100):
        captured["pid"] = pid
        captured["page_size"] = page_size
        return [
            api_module.SubjectUser.model_validate(u)
            for u in load_fixture("subj_user_list_page1.json")["data"]["user_exercise_list"]
        ]

    monkeypatch.setattr(api_module, "subj_user_list", _fake_user_list)
    monkeypatch.setattr(
        api_module, "stats_basic", lambda c, cid, eid: load_fixture("stats_basic.json")["data"]
    )
    monkeypatch.setattr(
        api_module, "stats_user", lambda c, cid, eid: load_fixture("stats_user.json")["data"]
    )
    monkeypatch.setattr(
        api_module, "stats_user_full",
        lambda c, cid, eid: ([], load_fixture("stats_user.json")["data"]),
    )
    r = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    assert captured == {"pid": 930001, "page_size": 100}
    users = body["user_list"]
    assert [u["user_id"] for u in users] == [940001, 940002]
    assert users[0]["number"] == "202400000001"
    assert users[0]["score"] == -1
    assert users[1]["submit_time"] == "2026-10-10 00:12:00"
    assert body["user_list_note"] == ""


def test_exam_detail_user_list_degrades(client, db, monkeypatch, api_module):
    """user_list 降级双分支：无主观题 → 空表+note；名单取数失败 → 空表+note。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)

    # 分支①：无主观题（subj_problem_list 500）——subj_user_list 不应被调用
    _mock_problems(
        monkeypatch, api_module,
        rows=AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502),
    )

    def _spy(*args, **kwargs):
        raise AssertionError("无主观题时不应调用 subj_user_list")

    monkeypatch.setattr(api_module, "subj_user_list", _spy)
    monkeypatch.setattr(api_module, "stats_basic", lambda c, cid, eid: {})
    monkeypatch.setattr(api_module, "stats_user", lambda c, cid, eid: {})
    monkeypatch.setattr(api_module, "stats_user_full", lambda c, cid, eid: ([], {}))
    r = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    assert body["user_list"] == []
    assert body["user_list_note"] == "无主观题，无学生名单"

    # P-044：分支①的降级结果已入详情缓存，测分支②前先清缓存（同测内换 mock 重取）
    from app.routers.yuketang import _reset_detail_cache

    _reset_detail_cache()

    # 分支②：有主观题但 subj_user_list 失败 → 空表 + note 透出
    _mock_problems(monkeypatch, api_module)

    def _user_boom(c, cid, eid, pid, page_size=100):
        raise AppError("yuketang_session_expired", "登录态失效", status_code=401)

    monkeypatch.setattr(api_module, "subj_user_list", _user_boom)
    r = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    assert body["user_list"] == []
    assert "学生名单不可用" in body["user_list_note"]
    assert "yuketang_session_expired" in body["user_list_note"]


def test_exam_detail_requires_classroom_param(client, db, monkeypatch):
    """classroom_id 缺失 → 422（FastAPI Query 校验）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    r = client.get("/api/yuketang/exams/920001")
    assert r.status_code == 422


# ------------------------------------------------------------------
# P-040 真链路修正：stats_user 全班分页形态 + 合并未提交行
# ------------------------------------------------------------------

def test_stats_user_full_paged(api_module):
    """stats_user_full：全班分页形态按 num_pages 拉全（FakeClient 路由到 fixtures）。"""
    from tests.unit.ykt_common import FakeClient

    paged = load_fixture("stats_user_paged.json")["data"]

    def _handler(**params):
        page = params.get("page")
        if page == 2:
            return {"user_list": [
                {"status": 0, "index": 4, "user_id": 940100, "name": "测试学生第二页",
                 "number": "202400000100", "score": 0.0},
            ]}
        if page is not None and page >= 3:
            return {"user_list": []}  # 后续页空（fixture num_pages=8 的剩余页）
        return paged

    fake = FakeClient({"/v/exam/stats/user": _handler})
    rows, raw = api_module.stats_user_full(fake, 910001, 920001)
    assert [r.user_id for r in rows] == [940001, 940002, 940099, 940100]
    assert rows[2].name == "测试学生未提交"
    assert raw["count"] == 80
    assert raw["num_pages"] == 8.0
    # 按 num_pages=8 翻页拉全（首页 + page2~8）
    calls = [c for c in fake.calls if c[0] == "/v/exam/stats/user"]
    assert len(calls) == 8
    assert calls[1][1]["page"] == 2


def test_stats_user_full_summary(api_module):
    """stats_user_full：摘要形态（无 user_list 键）不翻页，返回空表 + 原样摘要。"""
    from tests.unit.ykt_common import FakeClient

    summary = {"done_users_count": 70, "doing_users_count": 3, "not_start_users_count": 7,
               "objective_problem_count": 10, "objective_user_correct_rate": 0.85}
    fake = FakeClient({"/v/exam/stats/user": summary})
    rows, raw = api_module.stats_user_full(fake, 910001, 920001)
    assert rows == []
    assert raw == summary
    assert len(fake.calls) == 1  # 摘要形态不翻页


def test_stats_user_full_page_failure_degrades(api_module):
    """stats_user_full：第 2 页失败降级保留已有名单，不抛异常。"""
    from tests.unit.ykt_common import FakeClient

    def _handler(**params):
        if params.get("page") == 2:
            raise AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502)
        return load_fixture("stats_user_paged.json")["data"]

    fake = FakeClient({"/v/exam/stats/user": _handler})
    rows, raw = api_module.stats_user_full(fake, 910001, 920001)
    assert [r.user_id for r in rows] == [940001, 940002, 940099]  # 仅首页 3 行


def test_exam_detail_merges_full_class(client, db, monkeypatch, api_module):
    """detail 聚合：stats_user 全班形态与 subj_user_list 合并——subj 为准，
    stats_user 多出的 = 未提交（submit_time=None, score=None），total_count 透传。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    _mock_problems(monkeypatch, api_module)

    # subj_user_list 只有 2 名已提交者（940001 未批 / 940002 已批）
    monkeypatch.setattr(
        api_module, "subj_user_list",
        lambda c, cid, eid, pid, page_size=100: [
            api_module.SubjectUser.model_validate(u)
            for u in load_fixture("subj_user_list_page1.json")["data"]["user_exercise_list"]
        ],
    )
    monkeypatch.setattr(api_module, "stats_basic", lambda c, cid, eid: {})
    paged = load_fixture("stats_user_paged.json")["data"]
    monkeypatch.setattr(api_module, "stats_user", lambda c, cid, eid: paged)
    monkeypatch.setattr(
        api_module, "stats_user_full",
        lambda c, cid, eid: (
            [api_module.StatsUserRow.model_validate(r) for r in paged["user_list"]],
            dict(paged),
        ),
    )
    r = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    users = body["user_list"]
    # 合并后 = 2 已提交 + 1 未提交（940099 不在 subj 名单里）
    assert len(users) == 3
    by_id = {u["user_id"]: u for u in users}
    # 已提交行：submit_time/score 以 subj_user_list 为准（940001 score=-1 未批）
    assert by_id[940001]["score"] == -1
    assert by_id[940001]["submit_time"] == "2026-10-09 23:57:48"
    assert by_id[940002]["score"] == 92
    # P-041：已提交合并行也要回填 stats_user 的学院/行政班（此前只在补行易漏）
    for user_id in (940001, 940002):
        assert by_id[user_id]["department_name"] == "计算机学院"
        assert by_id[user_id]["tradition_class_name"] == "24计科1班"
    # 未提交行：submit_time=None, score=None（stats_user 的 0.0 不可信被丢弃）
    unsub = by_id[940099]
    assert unsub["submit_time"] is None
    assert unsub["score"] is None
    assert unsub["name"] == "测试学生未提交"
    assert unsub["number"] == "202400000099"
    assert unsub["department_name"] == "计算机学院"
    assert unsub["tradition_class_name"] == "24计科1班"
    # total_count 透传（count=80 → total_count=80）
    assert body["stats_user"]["total_count"] == 80
    assert body["user_list_note"] == ""


def test_exam_detail_summary_form_keeps_intact(client, db, monkeypatch, api_module):
    """detail 聚合：摘要形态（客观题考试）原样保留，不做合并、不加 total_count。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    _mock_problems(monkeypatch, api_module)
    monkeypatch.setattr(
        api_module, "subj_user_list",
        lambda c, cid, eid, pid, page_size=100: [
            api_module.SubjectUser.model_validate(u)
            for u in load_fixture("subj_user_list_page1.json")["data"]["user_exercise_list"]
        ],
    )
    summary = {"done_users_count": 70, "doing_users_count": 3, "not_start_users_count": 7,
               "participation_users_count": 80, "objective_problem_count": 10}
    monkeypatch.setattr(api_module, "stats_basic", lambda c, cid, eid: {})
    monkeypatch.setattr(api_module, "stats_user", lambda c, cid, eid: summary)
    monkeypatch.setattr(
        api_module, "stats_user_full",
        lambda c, cid, eid: ([], dict(summary)),
    )
    r = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r.status_code == 200
    body = r.json()
    # 摘要形态：user_list 只有 subj 的 2 行，不合并；stats_user 原样保留
    assert len(body["user_list"]) == 2
    # 摘要形态没有 stats_user 行可合并：subj_user_list 独有行的两字段显式为 None
    assert all(
        user["department_name"] is None and user["tradition_class_name"] is None
        for user in body["user_list"]
    )
    assert body["stats_user"]["done_users_count"] == 70
    assert body["stats_user"]["objective_problem_count"] == 10
    assert "total_count" not in body["stats_user"]


# ------------------------------------------------------------------
# P-043：全班可批改批量判定端点 + 进程内 TTL 缓存
# ------------------------------------------------------------------

def _type5_activities(api_module):
    """teach_log fixture 全量（2 场 type=5 + 1 场 type=14 课件），
    再补两场覆盖 exam_id 口径：courseware_id 优先 / 缺失回退活动 id。"""
    acts = [
        api_module.Activity.model_validate(a)
        for a in load_fixture("teach_log.json")["data"]["activities"]
    ]
    acts.append(api_module.Activity.model_validate(
        {"type": 5, "id": 920010, "courseware_id": 925010, "title": "口径测试-courseware优先"}
    ))
    acts.append(api_module.Activity.model_validate(
        {"type": 5, "id": 920011, "courseware_id": None, "title": "口径测试-回退活动id"}
    ))
    return acts


def _patch_batch_mocks(monkeypatch, api_module, acts=None):
    """teach_log 返回混合活动；subj_problem_list 按 exam_id 路由：
    920001/925010 有 1 题、920011 空列表、920003 雨课堂 500（AppError）。
    返回调用计数 {teach, subj}。"""
    acts = acts if acts is not None else _type5_activities(api_module)
    problems = [
        api_module.SubjectProblem.model_validate(p)
        for p in load_fixture("subj_problem_list.json")["data"]["problem_list"]
    ]
    calls = {"teach": 0, "subj": 0}
    seen_exam_ids: list[int] = []

    def _teach(c, cid):
        calls["teach"] += 1
        return acts

    def _subj(c, cid, eid):
        calls["subj"] += 1
        seen_exam_ids.append(eid)
        if eid in (920001, 925010):
            return problems
        if eid == 920011:
            return []
        raise AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502)

    monkeypatch.setattr(api_module, "teach_log", _teach)
    monkeypatch.setattr(api_module, "subj_problem_list", _subj)
    calls["seen_exam_ids"] = seen_exam_ids
    return calls


def test_classroom_exams_gradable_batch_mixed(client, db, monkeypatch, api_module):
    """批量端点：多场混合（有题/500/空列表）一次返回；teach_log 调 1 次、
    subj 按场调 4 次；type=14 课件不判；exam_id 口径 courseware 优先/缺失回退。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_batch_mocks(monkeypatch, api_module)

    r = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["results"] == [
        {"exam_id": 920001, "gradable": True, "subjective_count": 1},
        {"exam_id": 920003, "gradable": False, "subjective_count": 0},
        {"exam_id": 925010, "gradable": True, "subjective_count": 1},
        {"exam_id": 920011, "gradable": False, "subjective_count": 0},
    ]
    assert calls["teach"] == 1
    assert calls["subj"] == 4  # 逐场串行判定，不并发
    assert calls["seen_exam_ids"] == [920001, 920003, 925010, 920011]


def test_classroom_exams_gradable_single_failure_does_not_break(client, db, monkeypatch, api_module):
    """单场 subj_problem_list 抛 AppError 不炸整体：该场 false/0，其余照常返回。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    acts = [
        api_module.Activity.model_validate(
            {"type": 5, "id": 920020, "courseware_id": 920020, "title": "正常场"}
        ),
        api_module.Activity.model_validate(
            {"type": 5, "id": 920021, "courseware_id": 920021, "title": "500 场"}
        ),
    ]
    problems = [
        api_module.SubjectProblem.model_validate(p)
        for p in load_fixture("subj_problem_list.json")["data"]["problem_list"]
    ]

    def _subj(c, cid, eid):
        if eid == 920020:
            return problems
        raise AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502)

    monkeypatch.setattr(
        api_module, "teach_log",
        lambda c, cid: acts,
    )
    monkeypatch.setattr(api_module, "subj_problem_list", _subj)

    r = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r.status_code == 200
    assert r.json()["results"] == [
        {"exam_id": 920020, "gradable": True, "subjective_count": 1},
        {"exam_id": 920021, "gradable": False, "subjective_count": 0},
    ]


def test_classroom_exams_gradable_cache_hit_skips_yuketang(client, db, monkeypatch, api_module):
    """TTL 内第二次请求命中进程内缓存：雨课堂 mock 零调用，结果原样返回。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_batch_mocks(monkeypatch, api_module)

    r1 = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r1.status_code == 200
    first = r1.json()["results"]
    assert (calls["teach"], calls["subj"]) == (1, 4)

    r2 = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r2.status_code == 200
    assert r2.json()["results"] == first
    # 命中缓存：teach_log / subj_problem_list 计数均不增长
    assert (calls["teach"], calls["subj"]) == (1, 4)


def test_classroom_exams_gradable_force_skips_cache(client, db, monkeypatch, api_module):
    """force=1：跳过缓存强制重判，teach_log/subj 再次打雨课堂并覆盖缓存。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_batch_mocks(monkeypatch, api_module)

    r1 = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r1.status_code == 200
    assert (calls["teach"], calls["subj"]) == (1, 4)

    r2 = client.get("/api/yuketang/classes/910001/exams/gradable", params={"force": 1})
    assert r2.status_code == 200
    assert r2.json()["results"] == r1.json()["results"]
    # 强刷：每个雨课堂接口再多打一遍
    assert (calls["teach"], calls["subj"]) == (2, 8)

    # 强刷结果已回写缓存：随后普通请求继续命中
    r3 = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r3.status_code == 200
    assert (calls["teach"], calls["subj"]) == (2, 8)


def test_classroom_exams_gradable_expired_ttl_refetches(client, db, monkeypatch, api_module):
    """TTL 过期（常量置负模拟）：普通请求也重新打雨课堂。"""
    from app.routers import yuketang as ykt_router

    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_batch_mocks(monkeypatch, api_module)

    r1 = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r1.status_code == 200
    assert (calls["teach"], calls["subj"]) == (1, 4)

    monkeypatch.setattr(ykt_router, "_GRADABLE_TTL_SECONDS", -1)
    r2 = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r2.status_code == 200
    assert (calls["teach"], calls["subj"]) == (2, 8)


def test_classroom_exams_gradable_no_papers_empty_results(client, db, monkeypatch, api_module):
    """teach_log 无 type=5 活动（只有课件）→ results=[]，subj_problem_list 零调用。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    only_courseware = [
        api_module.Activity.model_validate(a)
        for a in load_fixture("teach_log.json")["data"]["activities"]
        if a["type"] != 5
    ]
    calls = _patch_batch_mocks(monkeypatch, api_module, acts=only_courseware)

    r = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "results": []}
    assert calls["teach"] == 1
    assert calls["subj"] == 0

    # 空结果同样入缓存：第二次请求不打雨课堂
    client.get("/api/yuketang/classes/910001/exams/gradable")
    assert (calls["teach"], calls["subj"]) == (1, 0)


def test_classroom_exams_gradable_requires_connection(client):
    """无会话行调批量端点 → 400 yuketang_not_connected（且不产生缓存假命中）。"""
    r = client.get("/api/yuketang/classes/910001/exams/gradable")
    assert r.status_code == 400
    assert r.json()["code"] == "yuketang_not_connected"


# ------------------------------------------------------------------
# P-044：详情聚合进程内短 TTL 缓存（key=(classroom_id, exam_id)，60s，force=1）
# ------------------------------------------------------------------

def _patch_detail_mocks(monkeypatch, api_module):
    """详情聚合五个雨课堂子源全部打桩为正常形态（有主观题 + stats_user 全班
    分页 + 提交名单），返回各子源调用计数。缓存命中时五个计数均不应增长。"""
    problems = [
        api_module.SubjectProblem.model_validate(p)
        for p in load_fixture("subj_problem_list.json")["data"]["problem_list"]
    ]
    users = [
        api_module.SubjectUser.model_validate(u)
        for u in load_fixture("subj_user_list_page1.json")["data"]["user_exercise_list"]
    ]
    paged = load_fixture("stats_user_paged.json")["data"]
    rows = [api_module.StatsUserRow.model_validate(r) for r in paged["user_list"]]
    basic = load_fixture("stats_basic.json")["data"]
    calls = {"subj": 0, "basic": 0, "stats_user": 0, "full": 0, "user_list": 0}

    def _subj(c, cid, eid):
        calls["subj"] += 1
        return problems

    def _basic(c, cid, eid):
        calls["basic"] += 1
        return basic

    def _stats_user(c, cid, eid):
        calls["stats_user"] += 1
        return paged

    def _full(c, cid, eid):
        calls["full"] += 1
        return rows, dict(paged)

    def _user_list(c, cid, eid, pid, page_size=100):
        calls["user_list"] += 1
        return users

    monkeypatch.setattr(api_module, "subj_problem_list", _subj)
    monkeypatch.setattr(api_module, "stats_basic", _basic)
    monkeypatch.setattr(api_module, "stats_user", _stats_user)
    monkeypatch.setattr(api_module, "stats_user_full", _full)
    monkeypatch.setattr(api_module, "subj_user_list", _user_list)
    return calls


def _detail_call_tuple(calls):
    """按聚合实际调用顺序排列的五子源计数。"""
    return tuple(calls[k] for k in ("subj", "basic", "stats_user", "full", "user_list"))


def test_exam_detail_cache_hit_skips_yuketang(client, db, monkeypatch, api_module):
    """TTL 内第二次请求命中进程内缓存：五个雨课堂 mock 零调用，响应原样返回。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_detail_mocks(monkeypatch, api_module)

    r1 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r1.status_code == 200
    first = r1.json()
    assert _detail_call_tuple(calls) == (1, 1, 1, 1, 1)

    r2 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r2.status_code == 200
    assert r2.json() == first
    # 命中缓存：subj_problem_list/stats_basic/stats_user/stats_user_full/subj_user_list
    # 计数均不增长
    assert _detail_call_tuple(calls) == (1, 1, 1, 1, 1)


def test_exam_detail_cache_keyed_by_classroom_and_exam(client, db, monkeypatch, api_module):
    """缓存 key=(classroom_id, exam_id)：换 exam_id 不串缓存，各聚合一次，
    再回头请求第一场仍命中第一场缓存。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_detail_mocks(monkeypatch, api_module)

    client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert _detail_call_tuple(calls) == (1, 1, 1, 1, 1)
    client.get("/api/yuketang/exams/920003", params={"classroom_id": 910001})
    assert _detail_call_tuple(calls) == (2, 2, 2, 2, 2)
    # 回到第一场：命中缓存，不再聚合
    client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert _detail_call_tuple(calls) == (2, 2, 2, 2, 2)


def test_exam_detail_force_skips_cache(client, db, monkeypatch, api_module):
    """force=1：跳过缓存强制重聚合，五子源再打一遍并覆盖缓存；随后普通请求
    命中强刷结果（计数不再增长）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_detail_mocks(monkeypatch, api_module)

    r1 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r1.status_code == 200
    assert _detail_call_tuple(calls) == (1, 1, 1, 1, 1)

    r2 = client.get(
        "/api/yuketang/exams/920001",
        params={"classroom_id": 910001, "force": 1},
    )
    assert r2.status_code == 200
    assert r2.json() == r1.json()
    assert _detail_call_tuple(calls) == (2, 2, 2, 2, 2)

    r3 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r3.status_code == 200
    assert _detail_call_tuple(calls) == (2, 2, 2, 2, 2)


def test_exam_detail_expired_ttl_refetches(client, db, monkeypatch, api_module):
    """TTL 过期（常量置负模拟）：普通请求也重新打雨课堂。"""
    from app.routers import yuketang as ykt_router

    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = _patch_detail_mocks(monkeypatch, api_module)

    r1 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r1.status_code == 200
    assert _detail_call_tuple(calls) == (1, 1, 1, 1, 1)

    monkeypatch.setattr(ykt_router, "_DETAIL_TTL_SECONDS", -1)
    r2 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r2.status_code == 200
    assert _detail_call_tuple(calls) == (2, 2, 2, 2, 2)


def test_exam_detail_cache_stores_degraded_payload(client, db, monkeypatch, api_module):
    """降级形态（subj_problem_list 失败 problems=[] + stats_user error）同样入
    缓存：第二次命中零雨课堂调用、降级响应原样返回（雨课堂侧故障不会秒级恢复）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    calls = {"subj": 0, "basic": 0, "stats_user": 0}

    def _subj_boom(c, cid, eid):
        calls["subj"] += 1
        raise AppError("yuketang_request_failed", "雨课堂接口返回 500", status_code=502)

    def _stats_user_boom(c, cid, eid):
        calls["stats_user"] += 1
        raise AppError("yuketang_session_expired", "登录态失效", status_code=401)

    def _basic(c, cid, eid):
        calls["basic"] += 1
        return {}

    monkeypatch.setattr(api_module, "subj_problem_list", _subj_boom)
    monkeypatch.setattr(api_module, "stats_basic", _basic)

    def _forbidden_full(*args, **kwargs):
        raise AssertionError("stats_user 已降级 error，不应再调 stats_user_full")

    def _forbidden_users(*args, **kwargs):
        raise AssertionError("problems 为空时不应调 subj_user_list")

    monkeypatch.setattr(api_module, "stats_user", _stats_user_boom)
    monkeypatch.setattr(api_module, "stats_user_full", _forbidden_full)
    monkeypatch.setattr(api_module, "subj_user_list", _forbidden_users)

    r1 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r1.status_code == 200
    first = r1.json()
    assert first["problems"] == []
    assert "yuketang_request_failed" in first["problems_note"]
    assert first["stats_user"] == {"error": "yuketang_session_expired", "message": "登录态失效"}
    assert first["user_list"] == []
    assert first["user_list_note"] == "无主观题，无学生名单"
    assert (calls["subj"], calls["basic"], calls["stats_user"]) == (1, 1, 1)

    # 第二次：命中缓存，降级形态原样返回，三个被调子源计数不增长
    r2 = client.get("/api/yuketang/exams/920001", params={"classroom_id": 910001})
    assert r2.status_code == 200
    assert r2.json() == first
    assert (calls["subj"], calls["basic"], calls["stats_user"]) == (1, 1, 1)
