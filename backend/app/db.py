import logging
import os
import threading

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from .config import settings

logger = logging.getLogger(__name__)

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


def _lock_down(conn) -> None:
    """Close Supabase's public REST API to this app's tables.

    Supabase lets its `anon` and `authenticated` roles read and write every new
    table in `public` unless row-level security is on. This app connects as the
    tables' owner, which row-level security doesn't restrict.
    """
    if conn.dialect.name != "postgresql":
        return
    exposed = conn.scalars(
        text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND NOT rowsecurity AND tablename = ANY(:names)"
        ),
        {"names": list(Base.metadata.tables)},
    ).all()
    if not exposed:
        return
    roles = conn.scalars(
        text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
    ).all()
    conn.execute(text("SET LOCAL lock_timeout = '5s'"))
    for table in exposed:
        conn.execute(text(f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY'))
        for role in roles:
            conn.execute(text(f'REVOKE ALL ON public."{table}" FROM {role}'))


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

        with engine.begin() as conn:
            Base.metadata.create_all(bind=conn)
            try:
                # Same transaction, so a new table is never visible unprotected.
                with conn.begin_nested():
                    _lock_down(conn)
            except Exception:
                logger.exception("Could not turn on row-level security")
        _schema_ready = True


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
