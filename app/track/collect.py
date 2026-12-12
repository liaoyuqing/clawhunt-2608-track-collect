"""POST /api/v1/track/collect: the collection pipeline.

Order is fixed and matters for the statistics:
1. dictionary lookup (unknown / disabled event is rejected and counted);
2. property pruning plus JSON Schema validation (type errors reject, unknown
   fields are dropped);
3. redaction of phone, identity-card and e-mail values (counted on the row);
4. rate limiting (a throttled request is neither stored nor counted as a
   reject, because it is not a data error).
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db import get_session
from app.track.dict_cache import EventDef
from app.track.models import TrackEvent, TrackRejectStat
from app.track.redact import RedactStats, redact_props
from app.track.validation import PropValidationError, prune_unknown, validate_props

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/track", tags=["track"])


class TrackPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    event: str = Field(
        min_length=1,
        max_length=64,
        validation_alias=AliasChoices("event", "event_name"),
    )
    anon_id: str | None = Field(default=None, max_length=64)
    contact_id: str | None = Field(default=None, max_length=64)
    org_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    props: dict[str, Any] = Field(default_factory=dict)
    client_ts: datetime | None = None


def resolve_ip(request: Request, trust_forwarded: bool) -> str:
    raw = ""
    if trust_forwarded:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            raw = forwarded.split(",")[0].strip()
    if not raw and request.client is not None:
        raw = request.client.host or ""
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return "unparsed"


def _record_reject(
    session: Session,
    payload: TrackPayload,
    reason: str,
    detail: str,
    status_code: int = 400,
) -> JSONResponse:
    stat_date = date.today()
    statement = pg_insert(TrackRejectStat).values(
        id=uuid.uuid4(),
        org_id=payload.org_id,
        site_id=payload.site_id,
        stat_date=stat_date,
        event_name=payload.event,
        reason=reason,
        count=1,
        created_by="track-collect",
    )
    statement = statement.on_conflict_do_update(
        constraint="uq_track_reject_stats_date_event_reason",
        set_={
            "count": TrackRejectStat.count + 1,
            "updated_at": func.now(),
        },
    )
    session.execute(statement)
    session.commit()
    logger.info("track event rejected: event=%s reason=%s", payload.event, reason)
    return JSONResponse(
        status_code=status_code,
        content={
            "accepted": False,
            "error": reason,
            "event": payload.event,
            "detail": detail,
        },
    )


@router.post("/collect")
def collect(
    payload: TrackPayload,
    request: Request,
    session: Session = Depends(get_session),
) -> JSONResponse:
    settings = request.app.state.settings
    cache = request.app.state.dict_cache
    limiter = request.app.state.rate_limiter

    event: EventDef | None = cache.get(payload.event)
    if event is None:
        return _record_reject(session, payload, "unknown_event", "event is not in the active dictionary")
    if event.status == "disabled":
        return _record_reject(session, payload, "disabled_event", "event is disabled in the dictionary")

    try:
        pruned, dropped = prune_unknown(payload.props, event.schema)
        validate_props(pruned, event.schema)
    except PropValidationError as exc:
        return _record_reject(session, payload, exc.reason, exc.detail)

    stats = RedactStats()
    redacted_props = redact_props(pruned, stats, settings.redact_substring)

    ip = resolve_ip(request, settings.trust_forwarded)
    decision = limiter.check(payload.anon_id, payload.contact_id, ip)
    if not decision.allowed:
        logger.info(
            "track event throttled: dimension=%s retry_after=%s",
            decision.dimension,
            decision.retry_after,
        )
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(decision.retry_after)},
            content={
                "accepted": False,
                "error": "rate_limited",
                "dimension": decision.dimension,
                "limit": decision.limit,
                "window_s": decision.window_s,
                "retry_after": decision.retry_after,
            },
        )

    row = TrackEvent(
        event_name=payload.event,
        anon_id=payload.anon_id,
        contact_id=payload.contact_id,
        org_id=payload.org_id,
        site_id=payload.site_id,
        ip_hash=hashlib.sha256(ip.encode("utf-8")).hexdigest()[:32],
        props=redacted_props,
        props_redacted=stats.total,
        deprecated=event.status == "deprecated",
        client_ts=payload.client_ts,
        created_by="track-collect",
    )
    session.add(row)
    session.commit()
    return JSONResponse(
        status_code=200,
        content={
            "accepted": True,
            "event_id": str(row.id),
            "event": payload.event,
            "deprecated": event.status == "deprecated",
            "dropped_fields": dropped,
            "redacted": stats.as_dict(),
        },
    )
