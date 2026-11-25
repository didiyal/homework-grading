# -*- coding: utf-8 -*-
"""雨课堂测试共用件：固定 Fernet key 注入、会话行构造（bundle 形状）、FakeClient。

纪律：全 mock 零真接口（testing-strategy §1）；fixtures 里 user_id/学号/姓名
一律明显假值（2024000000xx / 测试学生X）；JWT 一律假值 FAKE_YKT_JWT（红线：
真 token 不落任何文件/日志/汇报）。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.integrations.yuketang import auth

# 仅测试用的固定 Fernet key（非真实凭证；固定 = 断言可复现）
TEST_YKT_KEY = "MrzB3foz7Jhb0pFKsrhaPgFdegib4S9WegxYYTSHAfg="

# 假 JWT（裸 JWT 形态、无 Bearer 前缀，与真 token 同形状但明显非真值）
FAKE_YKT_JWT = "eyJ0eXAiOiJKfake.eyJmYWtlIjoxfQ.fake-signature"
# 假 Auth key（实测 localStorage['Auth'] 为 36 字符）
FAKE_AUTH_KEY = "fake-auth-key-0123456789abcdef01234567"
# 假雨课堂 user_id（teacher 侧，与学生 fixtures 94000x 区分）
FAKE_WX_USER_ID = 970001

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "yuketang"


def load_fixture(name: str) -> dict:
    """读脱敏 fixtures JSON（tests/fixtures/yuketang/）。"""
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def patch_fixed_key(monkeypatch) -> None:
    """把 settings.ykt_cookie_key 固定为 TEST_YKT_KEY（auth.client 共用该注入）。"""
    monkeypatch.setattr(
        "app.integrations.yuketang.auth.get_settings",
        lambda: SimpleNamespace(ykt_cookie_key=TEST_YKT_KEY),
    )
    auth._reset_crypto_for_tests()


def make_bundle(cookies: list[dict] | None = None) -> dict:
    """v1 凭证 bundle 形状（auth_header=裸 JWT 无 Bearer；cookie 默认假会话）。"""
    return {
        "v": 1,
        "cookies": cookies
        if cookies is not None
        else [
            {"name": "session_id", "value": "fake-session-value",
             "domain": ".yuketang.cn", "path": "/"}
        ],
        "auth_header": FAKE_YKT_JWT,
        "user_id": FAKE_WX_USER_ID,
        "auth_key": FAKE_AUTH_KEY,
        "x_client": "web",
    }


def make_session_row(db, cookies: list[dict] | None = None, bundle: dict | None = None):
    """用固定 key 加密构造一条 yuketang_sessions 行（单行语义）。

    默认 bundle 形状（make_bundle）；传 bundle= 可注入旧形状（裸 cookie 数组 /
    缺 auth_header 的 dict）做向后兼容回归。wx_user_id 保持 None（回填属
    _store_session 职责，重启同步快照断言依赖 None）。
    """
    from app.models import YuketangSession

    auth._reset_crypto_for_tests()
    payload = bundle if bundle is not None else make_bundle(cookies)
    row = YuketangSession(
        cookie_encrypted=auth.encrypt_cookies(payload),
        wx_user_id=None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def zero_request_interval(monkeypatch) -> None:
    """测试不打真间隔：把 0.3s 间隔清零。"""
    monkeypatch.setattr(
        "app.integrations.yuketang.client.REQUEST_INTERVAL_SECONDS", 0.0
    )


class FakeClient:
    """YuketangClient 的鸭子替身：get_data 按 path+page 路由到 fixtures。"""

    def __init__(self, routes: dict):
        # routes: path -> payload(单值) 或 callable(**params) -> payload
        self.routes = routes
        self.calls: list[tuple[str, dict]] = []

    def get_data(self, path: str, **params):
        self.calls.append((path, params))
        handler = self.routes[path]
        if callable(handler):
            return handler(**params)
        return handler
