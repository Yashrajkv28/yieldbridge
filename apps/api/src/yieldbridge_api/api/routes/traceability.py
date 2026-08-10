from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_contracts import STATION_ROUTE_STEP, StationId
from yieldbridge_api.auth import require_authenticated_user

router = APIRouter(dependencies=[Depends(require_authenticated_user)])


def _rfc3339_milliseconds(value: datetime) -> str:
    """Serialize public API timestamps exactly as the frozen contract requires."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_serializer("*", check_fields=False)
    def serialize_public_fields(self, value: object) -> object:
        if isinstance(value, datetime):
            return _rfc3339_milliseconds(value)
        return value


class Measurement(ClosedModel):
    name: str
    value: float | None
    unit: str
    quality: Literal["valid", "anomalous", "missing"]
    event_timestamp: datetime | None


class LotSummary(ClosedModel):
    lot_id: str
    simulation_run_id: str
    ordinal: int
    status: Literal["created", "in_progress", "completed", "aborted"]
    planned_devices: int
    completed_devices: int
    pass_count: int
    fail_count: int
    yield_value: float | None
    data_status: Literal["available", "insufficient_data"]
    started_at: datetime | None
    completed_at: datetime | None
    simulated: Literal[True] = True


class DeviceSummary(ClosedModel):
    device_id: str
    lot_id: str
    simulation_run_id: str
    ordinal: int
    status: Literal["created", "in_process", "completed", "failed_route"]
    site_id: int | None
    result: Literal["pass", "fail"] | None
    simulated: Literal[True] = True


class LotPage(ClosedModel):
    items: list[LotSummary]
    next_cursor: str | None = None


class DevicePage(ClosedModel):
    items: list[DeviceSummary]
    next_cursor: str | None = None


class LotDetail(ClosedModel):
    lot: LotSummary
    devices: DevicePage
    failure_code_counts: dict[str, int]


class TraceEvent(ClosedModel):
    event_id: str
    timestamp: datetime
    sequence_number: int
    station_id: StationId
    route_step: int = Field(ge=1, le=4)
    kind: Literal["process_enter", "process_exit", "telemetry", "test_result"]
    state: str
    site_id: int | None
    measurements: list[Measurement]
    data_quality_warning_codes: list[str]


class FinalResult(ClosedModel):
    result: Literal["pass", "fail"]
    failure_codes: list[str]
    test_result_id: str


class DeviceTrace(ClosedModel):
    device: DeviceSummary
    route_complete: bool
    events: list[TraceEvent]
    final_result: FinalResult | None
    related_incident_ids: list[str]
    simulated: Literal[True] = True


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "public_engine", None)
    if engine is None:
        raise HTTPException(503, detail={"code": "database_unavailable", "message": "Database unavailable"})
    return engine


def _lot_summary(row: object) -> LotSummary:
    completed = int(row.completed_devices)
    tested = int(row.pass_count) + int(row.fail_count)
    return LotSummary(
        lot_id=row.lot_id,
        simulation_run_id=row.run_id,
        ordinal=row.ordinal,
        status=row.status,
        planned_devices=row.planned_device_count,
        completed_devices=completed,
        pass_count=int(row.pass_count),
        fail_count=int(row.fail_count),
        yield_value=(int(row.pass_count) / tested) if tested else None,
        data_status="available" if tested else "insufficient_data",
        started_at=row.started_at,
        completed_at=row.completed_at,
    )


LOT_SELECT = """
    SELECT l.id AS lot_id,l.run_id,l.ordinal,l.status,l.planned_device_count,l.started_at,l.completed_at,
           count(DISTINCT d.id) FILTER (WHERE d.status='completed') AS completed_devices,
           count(DISTINCT tr.id) FILTER (WHERE tr.result='pass') AS pass_count,
           count(DISTINCT tr.id) FILTER (WHERE tr.result='fail') AS fail_count
    FROM lots l
    LEFT JOIN devices d ON d.lot_id=l.id
    LEFT JOIN test_results tr ON tr.device_id=d.id
"""


@router.get("/lots", response_model=LotPage)
def list_lots(
    request: Request,
    run_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> LotPage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit}
    if run_id:
        conditions.append("l.run_id=:run_id")
        params["run_id"] = run_id
    if status:
        conditions.append("l.status=:status")
        params["status"] = status
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    query = LOT_SELECT + where + " GROUP BY l.id ORDER BY l.started_at DESC NULLS LAST,l.id LIMIT :limit"
    with _engine(request).connect() as connection:
        rows = connection.execute(text(query), params).all()
    return LotPage(items=[_lot_summary(row) for row in rows])


@router.get("/lots/{lot_id}", response_model=LotDetail)
def get_lot(lot_id: str, request: Request) -> LotDetail:
    with _engine(request).connect() as connection:
        row = connection.execute(
            text(LOT_SELECT + " WHERE l.id=:id GROUP BY l.id"), {"id": lot_id}
        ).first()
        if not row:
            raise HTTPException(404, detail={"code": "not_found", "message": "Lot not found"})
        devices = connection.execute(
            text("""
                SELECT d.id,d.lot_id,d.run_id,d.ordinal,d.status,d.assigned_site_id,tr.result
                FROM devices d LEFT JOIN test_results tr ON tr.device_id=d.id
                WHERE d.lot_id=:id ORDER BY d.ordinal
            """), {"id": lot_id}
        ).all()
        codes = connection.execute(
            text("SELECT failure_codes FROM test_results WHERE lot_id=:id"), {"id": lot_id}
        ).scalars().all()
    device_items = [
        DeviceSummary(
            device_id=item.id, lot_id=item.lot_id, simulation_run_id=item.run_id,
            ordinal=item.ordinal, status=item.status, site_id=item.assigned_site_id, result=item.result,
        ) for item in devices
    ]
    counts: dict[str, int] = {}
    for values in codes:
        for code in values:
            counts[code] = counts.get(code, 0) + 1
    return LotDetail(lot=_lot_summary(row), devices=DevicePage(items=device_items), failure_code_counts=counts)


@router.get("/devices/{device_id}/trace", response_model=DeviceTrace)
def get_device_trace(device_id: str, request: Request) -> DeviceTrace:
    with _engine(request).connect() as connection:
        device = connection.execute(
            text("""
                SELECT d.id,d.lot_id,d.run_id,d.ordinal,d.status,d.assigned_site_id,tr.result
                FROM devices d LEFT JOIN test_results tr ON tr.device_id=d.id WHERE d.id=:id
            """), {"id": device_id}
        ).first()
        if not device:
            raise HTTPException(404, detail={"code": "not_found", "message": "Device not found"})
        accepted = connection.execute(
            text("""
                SELECT event_id,event_type,station_id,sequence_number,event_timestamp
                FROM accepted_events WHERE device_id=:id
                ORDER BY event_timestamp,sequence_number,event_id
            """), {"id": device_id}
        ).all()
        process_rows = connection.execute(
            text("SELECT * FROM process_events WHERE device_id=:id"), {"id": device_id}
        ).all()
        telemetry_rows = connection.execute(
            text("SELECT * FROM telemetry WHERE device_id=:id ORDER BY measurement_name"), {"id": device_id}
        ).all()
        result = connection.execute(
            text("SELECT * FROM test_results WHERE device_id=:id"), {"id": device_id}
        ).first()
        warnings = connection.execute(
            text("SELECT event_id,warning_code FROM data_quality_warnings WHERE event_id IN (SELECT event_id FROM accepted_events WHERE device_id=:id)"),
            {"id": device_id},
        ).all()

    process_by_event = {row.source_event_id: row for row in process_rows}
    telemetry_by_event: dict[str, list[object]] = {}
    for row in telemetry_rows:
        telemetry_by_event.setdefault(row.source_event_id, []).append(row)
    warning_by_event: dict[str, list[str]] = {}
    for row in warnings:
        warning_by_event.setdefault(row.event_id, []).append(row.warning_code)
    trace_events: list[TraceEvent] = []
    for event in accepted:
        station = StationId(event.station_id)
        measurements: list[Measurement] = []
        site_id = None
        if event.event_type == "device.transition":
            process = process_by_event[event.event_id]
            kind = "process_enter" if process.transition == "enter" else "process_exit"
            state = process.transition if process.outcome is None else process.outcome
            site_id = process.site_id
        elif event.event_type == "telemetry.measurement":
            kind = "telemetry"
            state = "recorded"
            rows = telemetry_by_event[event.event_id]
            site_id = rows[0].site_id if rows else None
            measurements = [
                Measurement(name=row.measurement_name, value=row.value, unit=row.unit,
                            quality=row.quality, event_timestamp=row.event_timestamp)
                for row in rows
            ]
        else:
            kind = "test_result"
            state = result.result
            site_id = result.site_id
            result_units = {
                "breakdown_voltage_v": "V", "leakage_current_ua": "uA",
                "on_resistance_mohm": "mohm", "forward_voltage_v": "V",
                "thermal_resistance_c_per_w": "degC/W", "test_duration_ms": "ms",
            }
            measurements = [
                Measurement(name=name, value=getattr(result, name), unit=unit,
                            quality="valid", event_timestamp=result.event_timestamp)
                for name, unit in result_units.items()
            ]
        trace_events.append(
            TraceEvent(
                event_id=event.event_id, timestamp=event.event_timestamp,
                sequence_number=event.sequence_number, station_id=station,
                route_step=STATION_ROUTE_STEP[station], kind=kind, state=state,
                site_id=site_id, measurements=measurements,
                data_quality_warning_codes=warning_by_event.get(event.event_id, []),
            )
        )
    summary = DeviceSummary(
        device_id=device.id, lot_id=device.lot_id, simulation_run_id=device.run_id,
        ordinal=device.ordinal, status=device.status, site_id=device.assigned_site_id, result=device.result,
    )
    exits = {row.route_step for row in process_rows if row.transition == "exit" and row.outcome == "completed"}
    final = FinalResult(result=result.result, failure_codes=result.failure_codes, test_result_id=result.id) if result else None
    return DeviceTrace(
        device=summary, route_complete=exits == {1, 2, 3, 4} and result is not None,
        events=trace_events, final_result=final, related_incident_ids=[],
    )
