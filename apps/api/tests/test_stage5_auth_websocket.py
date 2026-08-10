from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from yieldbridge_api.api.routes.websocket import OutboxRow, project_outbox_message, router
from yieldbridge_api.auth import AuthorizationContext, issue_ws_ticket
from yieldbridge_api.config import AppSettings
from yieldbridge_api.models import metadata


USER_ID = "usr_" + "a" * 32


def _fixture() -> tuple[FastAPI, object, AppSettings]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata.create_all(engine)
    settings = AppSettings(
        _env_file=None,
        jwt_secret="stage5-websocket-secret-" + "w" * 48,
        auth_demo_password="local-websocket-demo",
    )
    now = datetime.now(UTC)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO users(id,username,role,password_hash,enabled,created_at,updated_at) "
            "VALUES(:id,'operator','operator','$argon2id$fixture',true,:now,:now)"
        ), {"id": USER_ID, "now": now})
    app = FastAPI()
    app.state.public_engine = engine
    app.state.settings = settings
    app.include_router(router, prefix="/api/v1")
    return app, engine, settings


def _ticket(engine: object, settings: AppSettings, now: datetime | None = None) -> str:
    return issue_ws_ticket(
        engine,
        settings,
        AuthorizationContext(user_id=USER_ID, role="operator"),
        "f" * 64,
        now=now,
    ).ticket


def _outbox(
    engine: object,
    *,
    event_id: str,
    event_type: str,
    resource_type: str,
    resource_id: str,
    created_at: datetime,
    payload: dict[str, object],
) -> None:
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO outbox_events(id,event_type,resource_type,resource_id,resource_version,"
            "payload_json,created_at) VALUES(:id,:event_type,:resource_type,:resource_id,1,"
            ":payload,:created_at)"
        ), {
            "id": event_id,
            "event_type": event_type,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "payload": json.dumps(payload),
            "created_at": created_at,
        })


def test_ws_ticket_authenticates_once_and_streams_allowlisted_summary() -> None:
    app, engine, settings = _fixture()
    now = datetime.now(UTC)
    anchor = "out_" + "1" * 32
    target = "out_" + "2" * 32
    _outbox(
        engine, event_id=anchor, event_type="maintenance.recorded",
        resource_type="maintenance_event", resource_id="mnt_fixture",
        created_at=now, payload={"simulated": True},
    )
    _outbox(
        engine, event_id=target, event_type="kpi.updated", resource_type="kpi",
        resource_id="yield", created_at=now + timedelta(milliseconds=1),
        payload={
            "run_id": "run_fixture", "metric_name": "yield", "value": 0.95,
            "unit": "ratio", "data_status": "available", "simulated": True,
            "raw_telemetry": [1, 2, 3], "scenario": "handler_thermal_instability",
            "password": "must-not-escape",
        },
    )
    ticket = _ticket(engine, settings)
    with TestClient(app) as client:
        with client.websocket_connect(f"/api/v1/ws?ticket={ticket}") as socket:
            socket.send_json({
                "type": "subscribe",
                "channels": ["factory.SIM-FAB-01.kpis"],
                "last_event_cursor": anchor,
            })
            message = socket.receive_json()
    assert message == {
        "message_id": target,
        "cursor": target,
        "type": "kpi.updated",
        "occurred_at": (now + timedelta(milliseconds=1)).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z"),
        "resource": {"kind": "kpi", "id": "yield", "version": 1},
        "summary": {
            "run_id": "run_fixture", "metric_name": "yield", "value": 0.95,
            "unit": "ratio", "data_status": "available",
        },
        "simulated": True,
    }

    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as replay:
            with client.websocket_connect(f"/api/v1/ws?ticket={ticket}"):
                pass
    assert replay.value.code == 4401


@pytest.mark.parametrize("failure", ["expired", "disabled"])
def test_ws_rejects_expired_ticket_and_disabled_user(failure: str) -> None:
    app, engine, settings = _fixture()
    issued_at = datetime.now(UTC) - timedelta(seconds=61) if failure == "expired" else None
    ticket = _ticket(engine, settings, issued_at)
    if failure == "disabled":
        with engine.begin() as connection:
            connection.execute(text("UPDATE users SET enabled=false WHERE id=:id"), {"id": USER_ID})
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as rejected:
            with client.websocket_connect(f"/api/v1/ws?ticket={ticket}"):
                pass
    assert rejected.value.code == 4401


def test_ws_denies_unknown_channel_and_closed_subscription_fields() -> None:
    app, engine, settings = _fixture()
    with TestClient(app) as client:
        ticket = _ticket(engine, settings)
        with client.websocket_connect(f"/api/v1/ws?ticket={ticket}") as socket:
            socket.send_json({
                "type": "subscribe", "channels": ["private.truth"],
                "last_event_cursor": None,
            })
            with pytest.raises(WebSocketDisconnect) as forbidden:
                socket.receive_json()
        assert forbidden.value.code == 4403

        ticket = _ticket(engine, settings)
        with client.websocket_connect(f"/api/v1/ws?ticket={ticket}") as socket:
            socket.send_json({
                "type": "subscribe", "channels": ["factory.SIM-FAB-01.kpis"],
                "last_event_cursor": None, "extra": True,
            })
            with pytest.raises(WebSocketDisconnect) as invalid:
                socket.receive_json()
        assert invalid.value.code == 4400


@pytest.mark.parametrize("path", ["/api/v1/ws", "/api/v1/ws?unexpected=value"])
def test_ws_requires_exactly_one_ticket_query_parameter(path: str) -> None:
    app, _, _ = _fixture()
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as rejected:
            with client.websocket_connect(path):
                pass
    assert rejected.value.code == 4401


def test_ws_missing_cursor_requires_rest_resync() -> None:
    app, engine, settings = _fixture()
    ticket = _ticket(engine, settings)
    with TestClient(app) as client:
        with client.websocket_connect(f"/api/v1/ws?ticket={ticket}") as socket:
            socket.send_json({
                "type": "subscribe",
                "channels": ["factory.SIM-FAB-01.stations"],
                "last_event_cursor": "out_" + "f" * 32,
            })
            message = socket.receive_json()
    assert message["type"] == "resync_required"
    assert message["resource"] is None
    assert message["summary"] == {"reason": "cursor_unavailable"}
    assert message["simulated"] is True


def test_projection_is_stable_and_cannot_leak_raw_or_private_values() -> None:
    app, engine, _ = _fixture()
    del app
    row = OutboxRow(
        id="out_" + "a" * 32,
        event_type="simulation.command_queued",
        resource_type="simulation_run",
        resource_id="run_fixture",
        resource_version=3,
        payload={
            "run_id": "run_fixture", "state": "running", "mode": "blinded_fault",
            "status": "handler_site3_contact_degradation", "scenario": "pkg_alignment_drift",
            "raw_payload": {"CONTACT_FALSE_REJECT": True}, "secret": "not-public",
        },
        created_at=datetime.now(UTC),
    )
    channel = frozenset({"run.run_fixture.simulation"})
    first = project_outbox_message(engine, row, channel)
    second = project_outbox_message(engine, row, channel)
    assert first is not None and second is not None
    assert first.message_id == second.message_id == row.id
    assert first.cursor == second.cursor == row.id
    assert first.summary == {
        "run_id": "run_fixture", "state": "running", "mode": "blinded_fault",
    }
    serialized = first.model_dump_json().casefold()
    for fragment in (
        "scenario", "contact_false_reject", "handler_site3_contact_degradation",
        "raw_payload", "secret",
    ):
        assert fragment not in serialized
