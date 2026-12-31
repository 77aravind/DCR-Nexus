"""Database engine, session factory, and transaction-scoped RLS helper."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Generator, Optional

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/dcr_nexus"


def get_database_url(override_url: Optional[str] = None) -> str:
    if override_url:
        return override_url
    load_dotenv(_PROJECT_ROOT / ".env", override=False)
    return os.getenv("DATABASE_URL") or DEFAULT_DATABASE_URL


def create_db_engine(database_url: Optional[str] = None) -> Engine:
    url = get_database_url(database_url)
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def set_rls_tenant_context(db: Session, organization_id: Optional[uuid.UUID]) -> None:
    """Set transaction-local tenant context for PostgreSQL Row-Level Security.

    Safe no-op on non-PostgreSQL backends (e.g., SQLite unit tests).
    """
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        val = str(organization_id) if organization_id is not None else ""
        db.execute(text("SELECT set_config('app.current_org_id', :org_id, true)"), {"org_id": val})


_default_engine: Optional[Engine] = None
_default_session_factory: Optional[sessionmaker[Session]] = None
_default_url: Optional[str] = None


def get_session_factory() -> sessionmaker[Session]:
    global _default_engine, _default_session_factory, _default_url
    url = get_database_url()
    if _default_session_factory is None or _default_url != url:
        if _default_engine is not None:
            _default_engine.dispose()
        _default_engine = create_db_engine(url)
        _default_session_factory = create_session_factory(_default_engine)
        _default_url = url
    return _default_session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transaction-managed SQLAlchemy Session."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
