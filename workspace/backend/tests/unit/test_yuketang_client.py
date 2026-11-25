# -*- coding: utf-8 -*-
"""YuketangClient 单测（v0.2.0 Step 2）：respx 拦截，零真接口。

覆盖：
- 无会话行 → yuketang_not_connected 400；
- 正常 GET：Cookie 注入断言 + get_json/get_data 包络提取；
- 双要素回归锚（2026-11-25 真数据实测）：请求同时带 Authorization（裸 JWT）
  与 cookies，缺一即 401 errcode 401002；
- HTTP 401 → yuketang_session_expired 401；
- 重定向到登录页 → 过期 401；重定向到非登录 → request_failed 502；
- errcode 登录态类业务错误 → 过期 401；
- 库行密钥不符（解密失败）→ 过期 401；
- 旧形状 bundle（裸 cookie 数组 / 缺 auth_header / auth_header 空串）→ 过期 401；
- 网络异常 / 非法 JSON → request_failed 502；
- CookieRedactFilter 日志脱敏。
"""
from __future__ import annotations

import logging

import httpx
import pytest
import respx

from app.errors import AppError
from app.integrations.yuketang.client import (
    BASE_URL,
    CookieRedactFilter,
    YuketangClient,
)
from tests.unit.ykt_common import (
    FAKE_YKT_JWT,
    make_session_row,
    patch_fixed_key,
    zero_request_interval,
)

COURSES_PAYLOAD = {"errcode": 0, "data": {"list": [{"id": 900001, "name": "测试课程A", "classrooms": []}]}}


@pytest.fixture()
def connected_db(db, monkeypatch):
    """固定 key + 已连接会话行 + 零请求间隔。"""
    patch_fixed_key(monkeypatch)
    zero_request_interval(monkeypatch)
    make_session_row(db)
    return db


def test_not_connected_raises_400(db, monkeypatch):
    patch_fixed_key(monkeypatch)
    with pytest.raises(AppError) as ei:
        YuketangClient(db)
    assert ei.value.code == "yuketang_not_connected"
    assert ei.value.status_code == 400


@respx.mock
def test_get_json_and_cookie_injection(connected_db):
    route = respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(200, json=COURSES_PAYLOAD)
    )
    with YuketangClient(connected_db) as client:
        payload = client.get_json("/v2/api/web/courses/list", identity=1)
    assert payload == COURSES_PAYLOAD
    assert route.called
    sent = route.calls.last.request
    assert sent.headers["cookie"].startswith("session_id=fake-session-value")
    assert "identity=1" in str(sent.url)


@respx.mock
def test_dual_factor_authorization_header_and_cookies(connected_db):
    """双要素回归锚（2026-11-25 实测）：请求必须同时带 Authorization 与 cookies。

    Authorization = bundle 里的裸 JWT（无 Bearer 前缀），实测缺任一要素
    雨课堂都回 401 errcode 401002。
    """
    route = respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(200, json=COURSES_PAYLOAD)
    )
    with YuketangClient(connected_db) as client:
        client.get_json("/v2/api/web/courses/list", identity=1)
    sent = route.calls.last.request
    assert sent.headers["authorization"] == FAKE_YKT_JWT  # 裸 JWT 原样，无 Bearer
    assert sent.headers["cookie"].startswith("session_id=fake-session-value")


@respx.mock
def test_get_data_extracts_envelope(connected_db):
    respx.get(f"{BASE_URL}/v/exam/stats/basic").mock(
        return_value=httpx.Response(200, json={"errcode": 0, "data": {"finished": 73}})
    )
    with YuketangClient(connected_db) as client:
        assert client.get_data("/v/exam/stats/basic", classroom_id=1, exam_id=2) == {"finished": 73}


@respx.mock
def test_http_401_is_session_expired(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(401, json={"errcode": 401})
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


@respx.mock
def test_redirect_to_login_is_session_expired(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(
            302, headers={"location": f"{BASE_URL}/web?next=/v2/web/index&type=3"}
        )
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


@respx.mock
def test_redirect_elsewhere_is_request_failed(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(302, headers={"location": "https://example.invalid/other"})
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_request_failed"


@respx.mock
def test_errcode_login_like_is_session_expired(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(200, json={"errcode": 40001, "errmsg": "请先登录"})
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_session_expired"


@respx.mock
def test_errcode_business_error_is_request_failed(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(200, json={"errcode": 500, "errmsg": "服务器内部错误"})
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_request_failed"
    assert ei.value.status_code == 502


def test_row_with_foreign_key_is_expired(db, monkeypatch):
    """库行是另一把 key 加密的（密钥更换/重启）→ 过期 401。"""
    patch_fixed_key(monkeypatch)
    row = make_session_row(db)
    row.cookie_encrypted = "definitely-not-valid-ciphertext"
    db.commit()
    with pytest.raises(AppError) as ei:
        YuketangClient(db)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


def test_legacy_cookie_list_session_is_expired(db, monkeypatch):
    """旧版形状（裸 cookie 数组，无 auth_header）→ 过期 401 提示重扫（向后兼容）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db, bundle=[
        {"name": "session_id", "value": "legacy-value",
         "domain": ".yuketang.cn", "path": "/"},
    ])
    with pytest.raises(AppError) as ei:
        YuketangClient(db)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


def test_bundle_without_auth_header_is_expired(db, monkeypatch):
    """bundle 缺 auth_header 键（dict 旧形状）→ 过期 401（decrypt 层拒绝）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db, bundle={"v": 1, "cookies": []})
    with pytest.raises(AppError) as ei:
        YuketangClient(db)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


def test_bundle_with_empty_auth_header_is_expired(db, monkeypatch):
    """bundle auth_header 为空串（抓取不完整）→ 过期 401（client 层兜底）。"""
    patch_fixed_key(monkeypatch)
    make_session_row(db, bundle={
        "v": 1, "cookies": [
            {"name": "session_id", "value": "fake-session-value",
             "domain": ".yuketang.cn", "path": "/"},
        ],
        "auth_header": "", "user_id": "", "auth_key": "", "x_client": "",
    })
    with pytest.raises(AppError) as ei:
        YuketangClient(db)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


@respx.mock
def test_network_error_is_request_failed(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(side_effect=httpx.ConnectError("boom"))
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_request_failed"
    assert ei.value.status_code == 502


@respx.mock
def test_non_json_response_is_request_failed(connected_db):
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(200, text="<html>login page</html>")
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_json("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_request_failed"


@respx.mock
def test_missing_data_envelope_is_request_failed(connected_db):
    """200 但缺 data 包络（改版）→ request_failed 502（get_data 层防静默吞）。"""
    respx.get(f"{BASE_URL}/v2/api/web/courses/list").mock(
        return_value=httpx.Response(200, json={"unexpected": "shape"})
    )
    with YuketangClient(connected_db) as client:
        with pytest.raises(AppError) as ei:
            client.get_data("/v2/api/web/courses/list", identity=1)
    assert ei.value.code == "yuketang_request_failed"
    assert ei.value.status_code == 502


def test_cookie_redact_filter(caplog):
    """日志脱敏：cookie/session/token 键值 → ***（含 message 与 %s 参数）。"""
    flt = CookieRedactFilter()
    rec = logging.LogRecord(
        "grading", logging.INFO, "p", 1,
        "request sent with Cookie: session_id=SECRET123; foo=bar", None, None,
    )
    assert flt.filter(rec) is True
    assert "SECRET123" not in rec.getMessage()
    assert "***" in rec.getMessage()

    rec2 = logging.LogRecord(
        "grading", logging.INFO, "p", 1, "token=%s leaked", ("SUPERSECRET",), None,
    )
    flt.filter(rec2)
    assert "SUPERSECRET" not in rec2.getMessage()

    rec3 = logging.LogRecord(
        "grading", logging.INFO, "p", 1, "batch 3 parsed 76 files", None, None,
    )
    flt.filter(rec3)
    assert rec3.getMessage() == "batch 3 parsed 76 files"  # 无关消息不动


def test_install_filter_idempotent(db, monkeypatch):
    patch_fixed_key(monkeypatch)
    from app.integrations.yuketang import client as client_mod

    client_mod._FILTER_INSTALLED = False
    before = sum(len(h.filters) for h in logging.getLogger().handlers)
    client_mod.install_cookie_redact_filter()
    client_mod.install_cookie_redact_filter()  # 幂等
    after = sum(len(h.filters) for h in logging.getLogger().handlers)
    assert after - before == len(logging.getLogger().handlers)
