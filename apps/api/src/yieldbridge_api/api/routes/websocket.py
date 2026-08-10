"""Authenticated, public-only WebSocket projection of the durable outbox."""

from __future__ import annotations

import asyncio
import json
import math
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_serializer, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.auth import (
    AuthDependenciesUnavailable,
    InvalidCredentialsError,
    consume_ws_ticket,
    request_fingerprint,
)


router = APIRouter(tags=["events"])

STATIC_CHANNELS = frozenset({
    "factory.SIM-FAB-01.stations",
    "factory.SIM-FAB-01.kpis",
})
RUN_CHANNEL = re.compile(r"^run\.([A-Za-z0-9_-]{1,200})\.(incidents|simulation)$")
ANALYSIS_CHANNEL = re.compile(r"^analysis\.([A-Za-z0-9_-]{1,200})$")
MESSAGE_TYPES = frozenset({
    "station.updated", "kpi.updated", "alarm.updated", "incident.created",
    "incident.updated", "simulation.updated", "analysis.updated",
})
FORBIDDEN_KEYS = frozenset({
    "scenario", "true_cause", "fault_start_ordinal", "fault_end_ordinal",
    "private_config", "formula_id", "authorization", "password", "secret",
    "api_key", "token", "raw_telemetry", "raw_payload",
})
FORBIDDEN_VALUE_FRAGMENTS = (
    "pkg_alignment_drift",
    "handler_site3_contact_degradation",
    "handler_thermal_instability",
    "contact_false_reject",
    "true_cause",
    "fault_start_ordinal",
    "fault_end_ordinal",
    "private_config",
    "formula_id",
    "authorization",
    "password",
    "secret",
    "api_key",
    "token",
)
SUMMARY_KEYS: dict[str, frozenset[str]] = {
    "station.updated": frozenset({
        "station_id", "state", "health", "run_id", "cycle_count", "updated_at",
    }),
    "kpi.updated": frozenset({
        "run_id", "metric_name", "value", "unit", "data_status", "window_end",
    }),
    "alarm.updated": frozenset({
        "alarm_id", "run_id", "station_id", "status", "severity", "alarm_type",
    }),
    "incident.created": frozenset({
        "incident_id", "run_id", "status", "severity", "version", "title",
    }),
    "incident.updated": frozenset({
        "incident_id", "run_id", "status", "severity", "version", "change",
    }),
    "simulation.updated": frozenset({
        "run_id", "state", "desired_state", "health", "mode", "version",
        "command_type", "command_version", "status",
    }),
    "analysis.updated": frozenset({
        "analysis_id", "incident_id", "analysis_mode", "leading_hypothesis",
        "confidence_label", "verification_status", "incident_version",
    }),
}


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_serializer("*", check_fields=False)
    def serialize_datetimes(self, value: object) -> object:
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return value


Channel = Annotated[str, Field(min_length=1, max_length=240)]


class SubscribeRequest(ClosedModel):
    type: Literal["subscribe"]
    channels: list[Channel] = Field(min_length=1, max_length=20)
    last_event_cursor: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("channels")
    @classmethod
    def channels_are_unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("channels must be unique")
        return value


class WsResource(ClosedModel):
    kind: str = Field(min_length=1, max_length=40)
    id: str = Field(min_length=1, max_length=240)
    version: int | None = Field(default=None, ge=0, le=9_007_199_254_740_991)


SummaryValue = str | int | float | bool | None


class WsMessage(ClosedModel):
    message_id: str = Field(min_length=1, max_length=128)
    cursor: str = Field(min_length=1, max_length=128)
    type: Literal[
        "station.updated", "kpi.updated", "alarm.updated", "incident.created",
        "incident.updated", "simulation.updated", "analysis.updated", "heartbeat",
        "resync_required",
    ]
    occurred_at: datetime
    resource: WsResource | None
    summary: dict[str, SummaryValue]
    simulated: Literal[True] = True


@dataclass(frozen=True)
class OutboxPosition:
    cursor: str
    created_at: datetime


@dataclass(frozen=True)
class OutboxRow:
    id: str
    event_type: str
    resource_type: str
    resource_id: str
    resource_version: int | None
    payload: dict[str, object]
    created_at: datetime


def _engine(websocket: WebSocket) -> Engine:
    engine = getattr(websocket.app.state, "public_engine", None)
    if engine is None:
        raise RuntimeError("public database is unavailable")
    return engine


def _utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _latest_position(engine: Engine) -> OutboxPosition | None:
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT id,created_at FROM outbox_events ORDER BY created_at DESC,id DESC LIMIT 1"
        )).first()
    return None if row is None else OutboxPosition(str(row.id), _utc(row.created_at))


def _position_for_cursor(engine: Engine, cursor: str) -> OutboxPosition | None:
    if cursor == "origin":
        return None
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT id,created_at FROM outbox_events WHERE id=:id"), {"id": cursor}
        ).first()
    return None if row is None else OutboxPosition(str(row.id), _utc(row.created_at))


def _outbox_after(engine: Engine, position: OutboxPosition | None) -> tuple[OutboxRow, ...]:
    params: dict[str, object] = {"limit": 100}
    where = ""
    if position is not None:
        where = "WHERE (created_at>:created_at OR (created_at=:created_at AND id>:id))"
        params.update({"created_at": position.created_at, "id": position.cursor})
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT id,event_type,resource_type,resource_id,resource_version,payload_json,created_at "
            f"FROM outbox_events {where} ORDER BY created_at,id LIMIT :limit"
        ), params).all()
    result: list[OutboxRow] = []
    for row in rows:
        payload = row.payload_json
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        if not isinstance(payload, dict):
            payload = {}
        result.append(OutboxRow(
            id=str(row.id), event_type=str(row.event_type), resource_type=str(row.resource_type),
            resource_id=str(row.resource_id), resource_version=row.resource_version,
            payload=payload, created_at=_utc(row.created_at),
        ))
    return tuple(result)


def _channel_exists(engine: Engine, channel: str) -> bool:
    if channel in STATIC_CHANNELS:
        return True
    run_match = RUN_CHANNEL.fullmatch(channel)
    if run_match is not None:
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT 1 FROM simulation_runs WHERE id=:id"), {"id": run_match.group(1)}
            ).scalar_one_or_none() is not None
    analysis_match = ANALYSIS_CHANNEL.fullmatch(channel)
    if analysis_match is not None:
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT 1 FROM incident_analyses WHERE id=:id"),
                {"id": analysis_match.group(1)},
            ).scalar_one_or_none() is not None
    return False


def _incident_run_id(engine: Engine, incident_id: str) -> str | None:
    with engine.connect() as connection:
        value = connection.execute(
            text("SELECT run_id FROM incidents WHERE id=:id"), {"id": incident_id}
        ).scalar_one_or_none()
    return None if value is None else str(value)


def _mapped_type(row: OutboxRow) -> str | None:
    if row.event_type in MESSAGE_TYPES:
        return row.event_type
    if row.event_type.startswith("simulation.") or row.resource_type == "simulation_run":
        return "simulation.updated"
    if row.resource_type == "incident":
        return "incident.updated"
    if row.resource_type in {"incident_analysis", "analysis"}:
        return "analysis.updated"
    return None


def _event_channel(engine: Engine, row: OutboxRow, message_type: str) -> str | None:
    if message_type in {"station.updated", "alarm.updated"}:
        return "factory.SIM-FAB-01.stations"
    if message_type == "kpi.updated":
        return "factory.SIM-FAB-01.kpis"
    if message_type in {"incident.created", "incident.updated"}:
        run_id = row.payload.get("run_id")
        if not isinstance(run_id, str):
            run_id = _incident_run_id(engine, row.resource_id)
        return None if run_id is None else f"run.{run_id}.incidents"
    if message_type == "simulation.updated":
        return f"run.{row.resource_id}.simulation"
    if message_type == "analysis.updated":
        return f"analysis.{row.resource_id}"
    return None


def _safe_scalar(value: object) -> SummaryValue | None:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 9_007_199_254_740_991 else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if not isinstance(value, str) or len(value) > 240:
        return None
    lowered = value.casefold()
    if any(fragment in lowered for fragment in FORBIDDEN_VALUE_FRAGMENTS):
        return None
    return value


def _safe_summary(message_type: str, payload: dict[str, object]) -> dict[str, SummaryValue]:
    summary: dict[str, SummaryValue] = {}
    for key in SUMMARY_KEYS[message_type]:
        if key in FORBIDDEN_KEYS or key not in payload:
            continue
        value = _safe_scalar(payload[key])
        if value is not None or payload[key] is None:
            summary[key] = value
    if summary.get("mode") not in (None, "normal", "blinded_fault"):
        summary.pop("mode", None)
    return summary


def project_outbox_message(
    engine: Engine,
    row: OutboxRow,
    subscribed_channels: frozenset[str],
) -> WsMessage | None:
    message_type = _mapped_type(row)
    if message_type is None:
        return None
    channel = _event_channel(engine, row, message_type)
    if channel is None or channel not in subscribed_channels:
        return None
    kind = {
        "station.updated": "station", "kpi.updated": "kpi", "alarm.updated": "alarm",
        "incident.created": "incident", "incident.updated": "incident",
        "simulation.updated": "simulation", "analysis.updated": "analysis",
    }[message_type]
    return WsMessage(
        message_id=row.id,
        cursor=row.id,
        type=message_type,
        occurred_at=row.created_at,
        resource=WsResource(kind=kind, id=row.resource_id, version=row.resource_version),
        summary=_safe_summary(message_type, row.payload),
    )


def _control_message(kind: Literal["heartbeat", "resync_required"], cursor: str) -> WsMessage:
    return WsMessage(
        message_id=f"wsm_{secrets.token_hex(16)}",
        cursor=cursor,
        type=kind,
        occurred_at=datetime.now(UTC),
        resource=None,
        summary={"status": "connected"} if kind == "heartbeat" else {"reason": "cursor_unavailable"},
    )


async def _close(websocket: WebSocket, code: int, reason: str) -> None:
    await websocket.close(code=code, reason=reason)


@router.websocket("/ws")
async def event_stream(websocket: WebSocket) -> None:
    tickets = websocket.query_params.getlist("ticket")
    if set(websocket.query_params.keys()) != {"ticket"} or len(tickets) != 1 or not tickets[0]:
        await _close(websocket, 4401, "Invalid credentials")
        return
    try:
        engine = _engine(websocket)
        await asyncio.to_thread(
            consume_ws_ticket,
            engine,
            websocket.app.state.settings,
            tickets[0],
            request_fingerprint(websocket, websocket.app.state.settings),
        )
    except (InvalidCredentialsError, AuthDependenciesUnavailable, RuntimeError):
        await _close(websocket, 4401, "Invalid credentials")
        return

    await websocket.accept()
    try:
        try:
            subscription = SubscribeRequest.model_validate(
                await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
            )
        except (ValidationError, ValueError, TypeError, TimeoutError):
            await _close(websocket, 4400, "Invalid subscription")
            return
        channels = frozenset(subscription.channels)
        valid = await asyncio.gather(*(
            asyncio.to_thread(_channel_exists, engine, channel) for channel in channels
        ))
        if not all(valid):
            await _close(websocket, 4403, "Forbidden channel")
            return

        requested_cursor = subscription.last_event_cursor
        missing_cursor = False
        if requested_cursor is None:
            position = await asyncio.to_thread(_latest_position, engine)
        else:
            position = await asyncio.to_thread(_position_for_cursor, engine, requested_cursor)
            missing_cursor = requested_cursor != "origin" and position is None
            if missing_cursor:
                position = await asyncio.to_thread(_latest_position, engine)
                cursor = "origin" if position is None else position.cursor
                await websocket.send_json(
                    _control_message("resync_required", cursor).model_dump(mode="json")
                )

        cursor = "origin" if position is None else position.cursor
        last_heartbeat = asyncio.get_running_loop().time()
        while True:
            rows = await asyncio.to_thread(_outbox_after, engine, position)
            for row in rows:
                position = OutboxPosition(row.id, row.created_at)
                cursor = row.id
                projected = await asyncio.to_thread(project_outbox_message, engine, row, channels)
                if projected is not None:
                    await websocket.send_json(projected.model_dump(mode="json"))
            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= 10.0:
                await websocket.send_json(
                    _control_message("heartbeat", cursor).model_dump(mode="json")
                )
                last_heartbeat = now
            await asyncio.sleep(0.25)
    except WebSocketDisconnect:
        return
