import os
import threading

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from .config import settings

# True inside a Vercel serverless function (Vercel sets VERCEL=1).
ON_VERCEL = bool(os.getenv("VERCEL"))

# connect_args={"check_same_thread": False} was SQLite-only — not needed for PostgreSQL.
# pool_pre_ping keeps idle connections from going stale (important for Supabase's
# connection pooler which closes idle sockets after a few minutes).
db_url = settings.database_url
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
if db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+psycopg2://", 1)

if ON_VERCEL:
    # Serverless instances are frozen between requests and many can run at once;
    # a client-side pool would just hold dead sockets. Supabase's transaction
    # pooler (port 6543) does the pooling instead.
    engine = create_engine(db_url, poolclass=NullPool)
else:
    engine = create_engine(db_url, pool_pre_ping=True, pool_size=5, max_overflow=10)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


_schema_lock = threading.Lock()
_schema_ready = False


def ensure_schema() -> None:
    """Create any missing tables, once per process.

    Called from the app lifespan locally and lazily on the first request on
    Vercel (whose runtime doesn't guarantee ASGI lifespan events).
    """
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        from . import models  # noqa: F401  (register tables before create_all)

        Base.metadata.create_all(bind=engine)
        _schema_ready = True


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
