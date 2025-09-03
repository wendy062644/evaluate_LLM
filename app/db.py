from __future__ import annotations
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


DB_PATH = os.path.join(os.path.dirname(__file__), 'app.db')
DATABASE_URL = f'sqlite:///{DB_PATH}'


engine = create_engine(
  DATABASE_URL,
  connect_args={"check_same_thread": False}, # SQLite thread-safe for FastAPI dev
  future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


# 小工具：取得 Session（搭配 FastAPI 依賴注入）
from contextlib import contextmanager
@contextmanager
def get_session():
  from .models import Base # lazy import to avoid circular
  Base.metadata.create_all(engine)
  db = SessionLocal()
  try:
    yield db
  finally:
    db.close()