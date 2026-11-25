# -*- coding: utf-8 -*-
"""雨课堂路由与状态机单测（v0.2.0 Step 1+2）：fake worker，零真接口。

覆盖：
- GET /session 三态快照（disconnected / connecting+qr / connected），
  断言零凭证字段回传；
- 服务重启同步：库有行 + 内存 disconnected → 视为已连接；
- POST /connect 冲突门（already_connected 409 / connecting 409）；
- DELETE /session 断开清行；
- GET /classes、/classes/{id}/exams（type=5 过滤 + 字段投影）、
  /exams/{id}（详情聚合 + stats 失败降级）；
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
    auth._reset_state()
    yield
    auth._reset_state()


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


def test_exam_detail_requires_classroom_param(client, db, monkeypatch):
    """classroom_id 缺失 → 422（FastAPI Query 校验）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db)
    r = client.get("/api/yuketang/exams/920001")
    assert r.status_code == 422
