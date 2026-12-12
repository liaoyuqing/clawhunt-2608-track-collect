"""SQLAlchemy engine, declarative base and session dependency."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Iterator

from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Schema is fixed at import time so every mapper/table shares one MetaData.
DB_SCHEMA = os.getenv("TRACK_DB_SCHEMA", "public")

metadata = MetaData(schema=DB_SCHEMA)


class Base(DeclarativeBase):
    metadata = metadata


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10)


@lru_cache(maxsize=1)
def get_sessionmaker() -> sessionmaker:
    return sessionmaker(bind=get_engine(), expire_on_commit=False, class_=Session)


def get_session() -> Iterator[Session]:
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()
