"""Shared GitHub provider backoff, separate from the catalogue refresh schedule."""
from datetime import datetime, timedelta
from math import ceil

from sqlalchemy import select, text

from app.models import SystemSetting
from app.services import catalogue_source as source

BACKOFF_KEY = "connector_catalogue.provider_backoff"


def try_request_lock(db):
    # A package retrieval holds this nonblocking transaction lock over its
    # bounded provider requests. Refresh takes it only to claim its durable lease.
    return db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext('atlas-catalogue-provider'))"))


def current_backoff(db):
    value = db.scalar(select(SystemSetting.value_).where(SystemSetting.key == BACKOFF_KEY))
    if value is None:
        return None
    try:
        code = value["code"]
        retry_at = datetime.fromisoformat(value["retry_at"])
        if code not in ("source_rate_limited", "source_unavailable") or retry_at.utcoffset() is None:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise source.SourceError("provider_backoff_unavailable") from None
    return ProviderBackoff(code, retry_at) if retry_at > source.utcnow() else None


class ProviderBackoff(source.SourceError):
    def __init__(self, code, retry_at):
        super().__init__(code, retry_after=max(1, ceil((retry_at - source.utcnow()).total_seconds())))
        self.retry_at = retry_at


def record_backoff(db, error):
    # Ordinary transport errors and routine successful refreshes set no provider
    # deadline. GithubReader bounds numeric/date Retry-After and rate resets.
    if not isinstance(error, source.SourceError) or error.code not in (
        "source_rate_limited", "source_unavailable",
    ) or error.retry_after <= 0:
        return None
    retry_at = source.utcnow() + timedelta(seconds=error.retry_after)
    existing = current_backoff(db)
    if existing is not None and existing.retry_at >= retry_at:
        return existing
    record = db.scalar(select(SystemSetting).where(SystemSetting.key == BACKOFF_KEY).with_for_update())
    if record is None:
        record = SystemSetting(key=BACKOFF_KEY, sensitive=True,
                               description="Official Connector provider retry deadline")
        db.add(record)
    record.value_ = {"code": error.code, "retry_at": retry_at.isoformat()}
    return ProviderBackoff(error.code, retry_at)


def commit_backoff(db, error):
    backoff = record_backoff(db, error)
    if backoff is not None:
        db.commit()
    return backoff
