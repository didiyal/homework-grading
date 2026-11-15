"""DB 引擎与请求级会话（从 main.py 拆出，避免 routers → main 的循环导入）。"""
from __future__ import annotations

from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

# —— 同步 SQLAlchemy 引擎 + 会话工厂 ——
engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,   # 远程 MySQL：取连接前探活，防陈旧连接
    pool_recycle=3600,    # MySQL wait_timeout 内回收
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    """请求级会话依赖：用完即关。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
