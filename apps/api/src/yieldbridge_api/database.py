from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from yieldbridge_api.config import AppSettings


def create_public_engine(settings: AppSettings) -> Engine:
    return create_engine(settings.database_url_value, pool_pre_ping=True, pool_size=5, max_overflow=5)


def create_truth_engine(settings: AppSettings) -> Engine:
    return create_engine(settings.truth_database_url_value, pool_pre_ping=True, pool_size=2, max_overflow=0)
