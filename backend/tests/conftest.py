"""tests 根级 conftest：把 integration 的 client/db 夹具提升为全测试树可用。

- tests/integration/conftest.py 的夹具仅在其目录可见 → unit 下的 LLM 集成测试
  （contracts 路由）拿不到 client。按 pytest conftest 机制，把「隔离 data 目录 +
  SQLite 内存库 + get_db 覆盖」的实现上移到根 conftest，integration/conftest.py
  变为纯 re-import（老测试不受影响）。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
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

    # 打开 SQLite 外键强制（默认关闭）：生产 MySQL InnoDB 的 ondelete=CASCADE /
    # SET NULL 在 DB 层生效，SQLite 必须显式 PRAGMA 才等价（批次删除级联测试依赖）
    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_conn, _record):  # pragma: no cover - 简单 pragma
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    Base.metadata.create_all(engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    # startup 恢复（main.recover_running_batches → grading_runner.recover_interrupted）
    # 用生产 SessionLocal 会连真远程 MySQL——patch 到同一内存库，测试全程不碰远程库
    monkeypatch.setattr("app.services.grading_runner.SessionLocal", TestingSession)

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
