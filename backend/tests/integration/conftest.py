"""集成测试公共夹具：隔离 data 目录与数据库，绝不污染真实环境。

- data_dir → pytest tmp_path（monkeypatch storage 内的 get_settings）；
- 数据库 → 每测试一个 SQLite 内存库（依赖覆盖 app.db.get_db），不碰真实 MySQL；
- Step 0 的 test_health 不依赖夹具，仍走原路径。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.main import app
from app.models import Base


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """隔离版 TestClient：临时 data 目录 + 每测试全新内存库。"""
    # 1) 覆盖 storage 里的 settings：上传文件全部落进 tmp_path
    fake_settings = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr("app.services.storage.get_settings", lambda: fake_settings)

    # 2) SQLite 内存库（StaticPool 让多会话共享同一内存库；模型无 MySQL 专有类型）
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    Base.metadata.create_all(engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)

    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture()
def db(client):
    """与 client 同一内存库的直连会话：测试里直接插 Student/Submission 等记录。

    依赖 client 夹具（数据库由 client 建），测试结束由 client 的清理统一关引擎。
    """
    # 从 app 的依赖覆盖里拿同一个 sessionmaker：与 HTTP 侧完全同库
    override = app.dependency_overrides[get_db]
    session = next(override())
    try:
        yield session
    finally:
        session.close()
