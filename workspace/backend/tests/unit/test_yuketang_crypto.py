# -*- coding: utf-8 -*-
"""Fernet 凭证加解密单测（v0.2.0 Step 1）。

覆盖：
- 固定 key 往返（凭证 bundle JSON → 密文 → 明文）；
- 空密钥 → 临时密钥生成 + warning；进程内往返可用；
- 「重启」（重置临时密钥单例）后旧密文解不开 → yuketang_session_expired 401；
- 密文被篡改 / 格式异常 → 同码 401；
- 旧形状 payload（裸 cookie 数组 / 缺 auth_header 的 dict）→ 同码 401；
- 登录态判定 helper（URL 离开登录页 / 会话 Cookie 特征名）；
- localStorage 鉴权要素抓取 / bundle 组装 / user_id 解析 / wx_user_id 回填。
"""
from __future__ import annotations

import logging

import pytest

from app.errors import AppError
from app.integrations.yuketang import auth
from tests.unit.ykt_common import (
    FAKE_AUTH_KEY,
    FAKE_YKT_JWT,
    TEST_YKT_KEY,
    patch_fixed_key,
)


def _fake_bundle() -> dict:
    """测试用 bundle 形状（JWT 全假值）。"""
    return {
        "v": 1,
        "cookies": [
            {"name": "session_id", "value": "fake-abc", "domain": ".yuketang.cn", "path": "/", "httpOnly": True},
            {"name": "csrftoken", "value": "fake-csrf", "domain": "changjiang.yuketang.cn", "path": "/"},
        ],
        "auth_header": FAKE_YKT_JWT,
        "user_id": 970001,
        "auth_key": "fake-auth-key-0123456789abcdef01234567",
        "x_client": "web",
    }


def test_roundtrip_with_fixed_key(monkeypatch):
    """固定 key：加密 → 解密往返无损（bundle 形状）。"""
    patch_fixed_key(monkeypatch)
    bundle = _fake_bundle()
    token = auth.encrypt_cookies(bundle)
    assert token != str(bundle)  # 密文不含明文
    assert auth.decrypt_cookies(token) == bundle


def test_empty_key_generates_ephemeral_with_warning(monkeypatch, caplog):
    """空密钥：自动生成临时密钥并 warning（重启需重连口径）。"""
    monkeypatch.setattr(
        "app.integrations.yuketang.auth.get_settings",
        lambda: __import__("types").SimpleNamespace(ykt_cookie_key=""),
    )
    auth._reset_crypto_for_tests()
    with caplog.at_level(logging.WARNING, logger="grading"):
        token = auth.encrypt_cookies(_fake_bundle())
    assert any("YKT_COOKIE_KEY" in r.message for r in caplog.records)
    # 同进程（同临时密钥）可解
    assert auth.decrypt_cookies(token) == _fake_bundle()


def test_ephemeral_key_rotation_simulates_restart(monkeypatch):
    """模拟重启：临时密钥单例重置后，旧密文解不开 → 401 过期码。"""
    monkeypatch.setattr(
        "app.integrations.yuketang.auth.get_settings",
        lambda: __import__("types").SimpleNamespace(ykt_cookie_key=""),
    )
    auth._reset_crypto_for_tests()
    old_token = auth.encrypt_cookies(_fake_bundle())
    auth._reset_crypto_for_tests()  # = 重启后的新临时密钥
    with pytest.raises(AppError) as ei:
        auth.decrypt_cookies(old_token)
    assert ei.value.code == "yuketang_session_expired"
    assert ei.value.status_code == 401


def test_tampered_or_foreign_ciphertext(monkeypatch):
    """异 key 密文与坏密文 → yuketang_session_expired 401（不裸抛 InvalidToken）。"""
    patch_fixed_key(monkeypatch)
    good = auth.encrypt_cookies([{"name": "session_id", "value": "fake-abc"}])
    with pytest.raises(AppError) as ei:
        auth.decrypt_cookies(good[:-4] + "AAAA")
    assert ei.value.code == "yuketang_session_expired"
    with pytest.raises(AppError) as ei2:
        auth.decrypt_cookies("not-a-fernet-token")
    assert ei2.value.code == "yuketang_session_expired"


def test_decrypt_rejects_non_list_payload(monkeypatch):
    """密文解出来不是 cookie 数组 → 401 过期码（防御畸形库行）。"""
    patch_fixed_key(monkeypatch)
    token = auth.encrypt_cookies({"weird": "dict"})
    with pytest.raises(AppError) as ei:
        auth.decrypt_cookies(token)
    assert ei.value.code == "yuketang_session_expired"


def test_login_state_helpers():
    """URL 离开登录页 / 会话 Cookie 特征名两个判定。"""
    assert auth._is_logged_in_url("https://changjiang.yuketang.cn/v2/web/index?type=3")
    assert not auth._is_logged_in_url(
        "https://changjiang.yuketang.cn/web?next=/v2/web/index&type=3"
    )
    assert not auth._is_logged_in_url("about:blank")
    assert auth._has_session_cookie([{"name": "session_id", "value": "x"}])
    assert not auth._has_session_cookie([{"name": "xtbz", "value": "yk"}])  # 平台标记不算登录态


def test_state_machine_isolation():
    """_reset_state 后回到 disconnected 全空态。"""
    auth._set_state(state="failed", failed_reason="x", qr_image="q")
    auth._reset_state()
    snap = dict(auth._AUTH_STATE)
    assert snap == {
        "state": "disconnected", "qr_image": None, "connected_at": None,
        "wx_user_id": None, "failed_reason": None,
    }
    assert TEST_YKT_KEY  # 占位引用：固定 key 常量被其他模块复用


# ======================================================================
# v0.2.0 真数据实测修正（2026-11-25）：bundle 抓取/组装/回填
# ======================================================================

def test_capture_auth_bundle_normalizes_missing_keys():
    """localStorage 抓取：取不到的键留空串；evaluate 异常收敛为全空（不炸）。"""
    class _FakePage:
        def __init__(self, data):
            self._data = data

        def evaluate(self, _script):
            return self._data

    page = _FakePage({
        "auth": FAKE_YKT_JWT, "user_id": None,
        "auth_key": "fake-auth-key", "x_client": None,
    })
    assert auth._capture_auth_bundle(page) == {
        "auth_header": FAKE_YKT_JWT, "user_id": "",
        "auth_key": "fake-auth-key", "x_client": "",
    }

    class _BoomPage:
        def evaluate(self, _script):
            raise RuntimeError("navigating")

    assert auth._capture_auth_bundle(_BoomPage()) == {
        "auth_header": "", "user_id": "", "auth_key": "", "x_client": "",
    }


def test_build_bundle_shape():
    """build_bundle：v1 形状 = cookies + auth_header + user_id + auth_key + x_client。"""
    cookies = [{"name": "session_id", "value": "s"}]
    bundle = auth.build_bundle(cookies, {
        "auth_header": FAKE_YKT_JWT, "user_id": "970001",
        "auth_key": "fake-auth-key", "x_client": "web",
    })
    assert bundle["v"] == auth.BUNDLE_VERSION
    assert bundle["cookies"] is cookies
    assert bundle["auth_header"] == FAKE_YKT_JWT
    assert bundle["user_id"] == "970001"
    assert bundle["auth_key"] == "fake-auth-key"
    assert bundle["x_client"] == "web"
    # 取不到的键留空
    empty = auth.build_bundle(cookies, {})
    assert empty["v"] == auth.BUNDLE_VERSION
    assert empty["auth_header"] == "" and empty["user_id"] == ""


def test_parse_user_id():
    """bundle.user_id（localStorage 为字符串）→ int；空/非数字 → None。"""
    assert auth._parse_user_id("970001") == 970001
    assert auth._parse_user_id(970001) == 970001
    assert auth._parse_user_id(" 970001 ") == 970001
    assert auth._parse_user_id("") is None
    assert auth._parse_user_id(None) is None
    assert auth._parse_user_id("not-a-number") is None


def test_store_session_backfills_wx_user_id(db):
    """_store_session：新行回填 wx_user_id；已有行已有值保持（不覆盖）。"""
    from app.models import YuketangSession

    auth._store_session(db, "cipher-1", wx_user_id=970001)
    row = db.query(YuketangSession).first()
    assert row.wx_user_id == 970001

    # 覆盖密文时已有 wx_user_id → 保持
    auth._store_session(db, "cipher-2", wx_user_id=970002)
    row = db.query(YuketangSession).first()
    assert row.cookie_encrypted == "cipher-2"
    assert row.wx_user_id == 970001

    # bundle 无 user_id（None）→ 不清已有值
    auth._store_session(db, "cipher-3")
    row = db.query(YuketangSession).first()
    assert row.wx_user_id == 970001


# ======================================================================
# 2026-11-25 误报修复回归（PM 真数据 CDP 取证）：登录态 Cookie 判据收严
# + JWT 缺失两分支语义（辅助判定 → failed 不写库 / 主判定 → 留空入库）
# ======================================================================

def test_prelogin_cookie_set_does_not_signal_login():
    """回归锚：未登录页 cookie 集 = {csrftoken, login_type, xtbz, platform_type,
    django_language}（CDP 取证 2026-11-25），不得误判已登录。

    防「二维码刚出现就已连接」：csrftoken 是 Django 无条件下发（登录页一加载
    就有），曾被当登录判据导致 _capture_auth_bundle 抓到全空 localStorage。
    """
    prelogin = [
        {"name": "csrftoken", "value": "x"},
        {"name": "login_type", "value": "WECHAT"},
        {"name": "xtbz", "value": "yk"},
        {"name": "platform_type", "value": "web"},
        {"name": "django_language", "value": "zh-cn"},
    ]
    assert not auth._has_session_cookie(prelogin)


def test_real_sessionid_signals_login():
    """真登录态 cookie = sessionid（无下划线、httpOnly，CDP 取证 2026-11-25）。"""
    assert auth._has_session_cookie([{"name": "sessionid", "value": "x"}])
    # 分隔符容错：历史名单拼写 "session_id"（带下划线，实测不存在）归一化后
    # 命中同一判据——既有断言（session_id → True）语义由容错承接
    assert auth._has_session_cookie([{"name": "session_id", "value": "x"}])


def test_aux_cookie_hit_without_auth_header_fails_without_store(db, monkeypatch):
    """辅助判定命中（sessionid 出现）但重试后仍无 auth_header → failed 且不写库。

    防「假已连接」：静默入库空 JWT 会让前端显示已连接但所有请求 401
    （errcode 401002）；失败原因透出、可重试。
    """
    patch_fixed_key(monkeypatch)
    auth._reset_state()
    stored: list = []
    monkeypatch.setattr(auth, "_store_session", lambda *a, **k: stored.append(1))
    try:
        bundle = auth._finalize_login(
            db,
            cookies=[{"name": "sessionid", "value": "x"}],
            auth_info={"auth_header": "", "user_id": "", "auth_key": "", "x_client": ""},
            via_aux_cookie=True,
        )
        assert bundle is None
        snap = dict(auth._AUTH_STATE)
        assert snap["state"] == "failed"
        assert "登录态已确认" in snap["failed_reason"]
        assert stored == []  # monkeypatch 断言：未写库
    finally:
        auth._reset_state()


def test_aux_cookie_hit_with_auth_header_stores_and_connects(db, monkeypatch):
    """辅助判定命中且抓到 JWT → 正常入库 + connected（修复不影响正常路径）。"""
    patch_fixed_key(monkeypatch)
    auth._reset_state()
    try:
        bundle = auth._finalize_login(
            db,
            cookies=[{"name": "sessionid", "value": "x"}],
            auth_info={"auth_header": FAKE_YKT_JWT, "user_id": "970001",
                       "auth_key": FAKE_AUTH_KEY, "x_client": "web"},
            via_aux_cookie=True,
        )
        assert bundle is not None and bundle["auth_header"] == FAKE_YKT_JWT
        from app.models import YuketangSession

        row = db.query(YuketangSession).first()
        assert row is not None
        assert auth.decrypt_cookies(row.cookie_encrypted)["auth_header"] == FAKE_YKT_JWT
        assert row.wx_user_id == 970001
        assert dict(auth._AUTH_STATE)["state"] == "connected"
    finally:
        auth._reset_state()


def test_main_url_branch_missing_jwt_still_stores_empty(db, monkeypatch):
    """主判定分支（URL 已离开登录页）JWT 缺失：重试后留空入库（现状保持）。

    该分支官方跳转已证实登录，JWT 迟到属 SPA 异步；留空由 client 过期提示
    兜底重扫——与辅助判定分支（failed 不写库）的差异见 _finalize_login。
    """
    patch_fixed_key(monkeypatch)
    auth._reset_state()
    try:
        bundle = auth._finalize_login(
            db,
            cookies=[{"name": "sessionid", "value": "x"}],
            auth_info={"auth_header": "", "user_id": "", "auth_key": "", "x_client": ""},
            via_aux_cookie=False,
        )
        assert bundle is not None and bundle["auth_header"] == ""
        from app.models import YuketangSession

        row = db.query(YuketangSession).first()
        assert row is not None
        assert auth.decrypt_cookies(row.cookie_encrypted)["auth_header"] == ""
        assert dict(auth._AUTH_STATE)["state"] == "connected"
    finally:
        auth._reset_state()
