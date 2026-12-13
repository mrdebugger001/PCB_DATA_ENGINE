"""SQLAlchemy base, engine, and session management (SQLite & PostgreSQL compatible)."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def get_engine(database_url: str, echo: bool = False) -> Engine:
    """Create a SQLAlchemy engine compatible with SQLite or PostgreSQL."""
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(database_url, echo=echo, future=True, connect_args=connect_args)


def get_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured sessionmaker."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db(database_url: str, echo: bool = False) -> Engine:
    """Initialize all database tables and return the engine."""
    import database.models.entities  # noqa: F401

    engine = get_engine(database_url, echo=echo)
    Base.metadata.create_all(bind=engine)
    return engine
