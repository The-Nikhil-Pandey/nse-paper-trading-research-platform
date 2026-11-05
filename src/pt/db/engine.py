from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from pt.config import get_secrets


def app_url(database: str | None = None) -> URL:
    s = get_secrets()
    return URL.create("mysql+pymysql", username=s.db_user, password=s.db_pass.get_secret_value(),
                      host=s.db_host, port=s.db_port, database=database or s.db_name,
                      query={"charset": "utf8mb4"})


def admin_url() -> URL:
    s = get_secrets()
    if not s.db_admin_user:
        raise RuntimeError("DB_ADMIN_USER/DB_ADMIN_PASS not set in .env (needed only for bootstrap)")
    return URL.create("mysql+pymysql", username=s.db_admin_user, password=s.db_admin_pass.get_secret_value(),
                      host=s.db_host, port=s.db_port, query={"charset": "utf8mb4"})


@lru_cache
def get_engine() -> Engine:
    # time_zone pinned to UTC: all DATETIME columns store UTC; conversion to IST happens in code.
    return create_engine(app_url(), pool_pre_ping=True, pool_recycle=1800, future=True,
                         connect_args={"init_command": "SET time_zone='+00:00'", "connect_timeout": 15})


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    s = _session_factory()()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
