# -*- coding: utf-8 -*-
"""P-023：未注册 `/api/*` 路径不再回落 SPA index.html，直接返回统一 JSON 404。

背景：旧 catch-all 把未匹配的 `/api/xxx` 也回落 index.html + 200，前端
`client.ts` 解析不到 `ok:true` 就报「响应格式异常（缺少 ok:true）」——后端仍是
旧进程/路由拼错时，故障被伪装成前端问题，排查成本高。

测试环境说明：`backend/static/` 是 .gitignore 的部署产物，`main.py` 按目录是否
存在条件注册 catch-all。本文件的 `spa_env` 夹具构造临时 `static/index.html` 并把
`_STATIC_DIR` 指过去；若当前进程启动时没有 static（未注册 catch-all），则把同一
`spa_fallback` handler 补挂到路由末尾（测试结束移除），确保断言真实覆盖 catch-all
分支而不是空跑。
"""
from __future__ import annotations

import pytest

import app.main as main


@pytest.fixture()
def spa_env(tmp_path, monkeypatch):
    """构造临时 static 目录并确保 catch-all 路由可用（条件注册环境兜底）。"""
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        "<!doctype html><html><body>P-023 SPA INDEX</body></html>",
        encoding="utf-8",
    )
    # 路由 handler 运行时读模块级 _STATIC_DIR，指向临时目录即可真实命中回落分支
    monkeypatch.setattr(main, "_STATIC_DIR", static_dir)

    added = []
    if not any(
        getattr(route, "name", None) == "spa_fallback"
        for route in main.app.router.routes
    ):
        before_ids = {id(route) for route in main.app.router.routes}
        main.app.add_api_route(
            "/{full_path:path}", main.spa_fallback, methods=["GET"], name="spa_fallback"
        )
        added = [r for r in main.app.router.routes if id(r) not in before_ids]

    yield static_dir

    # 开发态（无 static）补挂的路由只服务于本夹具，测试后移除避免影响其他用例
    for route in added:
        main.app.router.routes.remove(route)


class TestSpaFallbackApi404:
    def test_unregistered_api_path_returns_json_404(self, spa_env, client):
        """未注册的 /api 路径：404 + JSON 统一错误体（不是 html/200）。"""
        resp = client.get("/api/definitely-not-a-route")
        assert resp.status_code == 404, resp.text
        assert resp.headers["content-type"].startswith("application/json")
        assert resp.json() == {
            "ok": False,
            "code": "not_found",
            "message": "接口不存在: /api/definitely-not-a-route",
        }

    def test_unregistered_grade_subpath_returns_json_404(self, spa_env, client):
        """已注册 grade 路由的未匹配子路径同样 404 JSON（真实场景：旧进程无新端点）。"""
        resp = client.get("/api/grades/1/xxx")
        assert resp.status_code == 404, resp.text
        assert resp.headers["content-type"].startswith("application/json")
        body = resp.json()
        assert body["ok"] is False
        assert body["code"] == "not_found"
        assert body["message"] == "接口不存在: /api/grades/1/xxx"

    def test_non_api_unknown_path_still_spa_fallback(self, spa_env, client):
        """非 /api 未知路径回归保护：仍回落 index.html + 200（前端 history 路由依赖）。"""
        resp = client.get("/batches/1/results")
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/html")
        assert "P-023 SPA INDEX" in resp.text

    def test_api_root_returns_json_404(self, spa_env, client):
        """/api 本身也归 API 命名空间：404 JSON，不回落 index.html。"""
        resp = client.get("/api")
        assert resp.status_code == 404, resp.text
        assert resp.headers["content-type"].startswith("application/json")
        assert resp.json()["code"] == "not_found"
