"""SQLAlchemy 2.x database engine, session lifecycle, and persistence helpers."""

from collections.abc import Generator
from datetime import date
from decimal import Decimal
import re
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.app.config import get_settings

if TYPE_CHECKING:
    from backend.app.models import Bill

DUPLICATE_BILL_CONSTRAINT_NAME = "uq_bills_duplicate_fingerprint"
_PG_SCHEME_PATTERN = re.compile(r"^postgres(?:ql)?://")


class Base(DeclarativeBase):
    """Declarative base class for all ClaimTwin AI ORM models."""


class DuplicateBillError(Exception):
    """Raised when the database rejects a duplicate bill fingerprint."""

    def __init__(
        self,
        vendor_normalized: str,
        bill_number: str,
        bill_date: date,
        amount: Decimal,
    ) -> None:
        self.vendor_normalized = vendor_normalized
        self.bill_number = bill_number
        self.bill_date = bill_date
        self.amount = amount
        super().__init__(
            "Duplicate bill detected for "
            f"vendor={vendor_normalized!r}, bill_number={bill_number!r}, "
            f"bill_date={bill_date.isoformat()}, amount={amount}."
        )


def normalize_database_url(database_url: str) -> str:
    """Ensure PostgreSQL URLs explicitly target the Psycopg 3 driver."""
    cleaned = database_url.strip()
    if not cleaned:
        raise RuntimeError("DATABASE_URL environment variable must not be empty.")
    return _PG_SCHEME_PATTERN.sub("postgresql+psycopg://", cleaned, count=1)


def get_configured_database_url() -> Optional[str]:
    """Return the normalized DATABASE_URL from settings, or None if unconfigured."""
    secret_url = get_settings().database_url
    if secret_url is None:
        return None
    raw_value = secret_url.get_secret_value().strip()
    if not raw_value:
        return None
    return normalize_database_url(raw_value)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2.x engine configured for PostgreSQL/Psycopg 3."""
    return create_engine(
        normalize_database_url(database_url),
        pool_pre_ping=True,
        future=True,
    )


_initial_url = get_configured_database_url()
engine: Optional[Engine] = create_db_engine(_initial_url) if _initial_url else None
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def get_engine() -> Engine:
    """Return the configured SQLAlchemy engine or raise if DATABASE_URL is unset."""
    global engine
    if engine is not None:
        return engine

    configured_url = get_configured_database_url()
    if configured_url is None:
        raise RuntimeError(
            "DATABASE_URL environment variable is not configured. "
            "Set DATABASE_URL before opening a database session."
        )

    engine = create_db_engine(configured_url)
    SessionLocal.configure(bind=engine)
    return engine


def get_session_factory() -> sessionmaker[Session]:
    """Return a SessionLocal factory bound to the configured database engine."""
    if SessionLocal.kw.get("bind") is None:
        SessionLocal.configure(bind=get_engine())
    return SessionLocal


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session with safe cleanup."""
    session_factory = get_session_factory()
    db = session_factory()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def is_duplicate_bill_error(exc: IntegrityError) -> bool:
    """Return True when an IntegrityError originates from the duplicate-bill constraint."""
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)

    if constraint_name == DUPLICATE_BILL_CONSTRAINT_NAME:
        return True
    if sqlstate == "23505" and DUPLICATE_BILL_CONSTRAINT_NAME in str(orig):
        return True
    return DUPLICATE_BILL_CONSTRAINT_NAME in str(exc)


def persist_bill(db: Session, bill: "Bill", *, commit: bool = True) -> "Bill":
    """Persist a Bill record and translate DB duplicate violations into DuplicateBillError."""
    db.add(bill)
    try:
        if commit:
            db.commit()
            db.refresh(bill)
        else:
            db.flush()
    except IntegrityError as exc:
        db.rollback()
        if is_duplicate_bill_error(exc):
            raise DuplicateBillError(
                vendor_normalized=bill.vendor_normalized,
                bill_number=bill.bill_number,
                bill_date=bill.bill_date,
                amount=bill.amount,
            ) from exc
        raise
    return bill
