"""The database session every route asks for."""
from __future__ import annotations

from typing import Generator

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.job_repository import ensure_support_tables


def get_db() -> Generator[Session, None, None]:
    from app.api import main as api  # where the database is configured (and where tests replace it)

    if not api.DATABASE_PATH.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                f"JobPilot database was not found at {api.DATABASE_PATH}. "
                "Check JOBPILOT_DATABASE_PATH or restore jobpilot.db."
            ),
        )

    db = api.SessionLocal()
    try:
        ensure_support_tables(db.get_bind())
        yield db
    except SQLAlchemyError:
        db.rollback()
        raise
    finally:
        db.close()
