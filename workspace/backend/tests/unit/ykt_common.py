# -*- coding: utf-8 -*-
"""雨课堂测试共用件：固定 Fernet key 注入、会话行构造、FakeClient。

纪律：全 mock 零真接口（testing-strategy §1）；fixtures 里 user_id/学号/姓名
一律明显假值（2024000000xx / 测试学生X）。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.integrations.yuketang import auth

# 仅测试用的固定 Fernet key（非真实凭证；固定 = 断言可复现）
TEST_YKT_KEY = "MrzB3foz7Jhb0pFKsrhaPgFdegib4S9WegxYYTSHAfg="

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


def make_session_row(db, cookies: list[dict] | None = None):
    """用固定 key 加密构造一条 yuketang_sessions 行（单行语义）。"""
    from app.models import YuketangSession

    auth._reset_crypto_for_tests()
    row = YuketangSession(
        cookie_encrypted=auth.encrypt_cookies(
            cookies
            if cookies is not None
            else [{"name": "session_id", "value": "fake-session-value",
                   "domain": ".yuketang.cn", "path": "/"}]
        ),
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
