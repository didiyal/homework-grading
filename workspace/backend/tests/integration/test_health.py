"""集成测试：健康检查端点。

用 TestClient 直接打 /api/health，不依赖真实 MySQL（health 不查库）。
"""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_ok():
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["app"] == "grading"
    assert body["version"] == "0.1.0"
