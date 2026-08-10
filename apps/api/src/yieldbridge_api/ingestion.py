from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from yieldbridge_contracts import (
    EventEnvelope,
    EventType,
    StationId,
    canonical_complete_sha256,
    measurement_unit,
    parse_json_strict,
    topic_matches_event,
    verify_event_signature,
)
from yieldbridge_contracts.signing import DuplicateJsonKeyError, UnsafeIntegerError
from yieldbridge_api.commands import append_audit, append_outbox

logger = logging.getLogger("yieldbridge.ingestion")


@dataclass(frozen=True)
class IngestResult:
    outcome: Literal["accepted", "duplicate_accepted", "quarantined"]
    event_id: str | None
    reason_code: str | None = None


class EventRejected(Exception):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


def run_accepts_event(run_state: str, event: EventEnvelope) -> bool:
    if event.event_type == EventType.SIMULATION_LIFECYCLE:
        return run_state in ("running", "paused", "reset") and event.payload["state"] == run_state
    return run_state == "running"


def sequence_gap_warning_values(event: EventEnvelope, previous: int) -> dict[str, object]:
    return {
        "id": f"dqw_{uuid.uuid4().hex}", "run": event.simulation_run_id,
        "station": event.station_id.value if event.station_id is not None else None,
        "event": event.event_id,
        "details": json.dumps({"previous": previous, "received": event.sequence_number}),
    }


class EventIngestor:
    def __init__(self, engine: Engine, key_id: str, secret: str, max_payload_bytes: int = 131_072) -> None:
        self.engine = engine
        self.key_id = key_id
        self.secret = secret
        self.max_payload_bytes = max_payload_bytes

    def ingest(self, topic: str, raw: bytes) -> IngestResult:
        parsed: dict[str, Any] | None = None
        if len(raw) > self.max_payload_bytes:
            return self._quarantine(topic, raw, None, "payload_too_large")
        try:
            parsed = parse_json_strict(raw)
        except DuplicateJsonKeyError:
            return self._quarantine(topic, raw, None, "duplicate_json_key")
        except UnsafeIntegerError:
            return self._quarantine(topic, raw, None, "integer_not_jcs_safe")
        except (UnicodeError, ValueError, TypeError):
            return self._quarantine(topic, raw, None, "invalid_json")

        if parsed.get("schema_version") != "1.0":
            return self._quarantine(topic, raw, parsed, "unknown_schema_version")
        if parsed.get("simulated") is not True:
            return self._quarantine(topic, raw, parsed, "simulated_flag_required")
        if parsed.get("key_id") != self.key_id:
            return self._quarantine(topic, raw, parsed, "unknown_key_id")
        if not verify_event_signature(parsed, self.secret):
            return self._quarantine(topic, raw, parsed, "invalid_hmac")
        try:
            envelope = EventEnvelope.model_validate(parsed)
        except ValidationError as error:
            messages = " ".join(str(item.get("msg", "")) for item in error.errors()).lower()
            if "broad bound" in messages:
                reason = "broad_bound_violation"
            elif "identity" in messages or "lot_id" in messages or "device-scoped" in messages:
                reason = "missing_required_identity"
            elif "result" in messages or "failure" in messages:
                reason = "result_contract_violation"
            else:
                reason = "invalid_json"
            return self._quarantine(topic, raw, parsed, reason)
        if not topic_matches_event(topic, envelope):
            return self._quarantine(topic, raw, parsed, "topic_envelope_mismatch")

        event_hash = canonical_complete_sha256(parsed)
        try:
            with self.engine.begin() as connection:
                existing = connection.execute(
                    text("SELECT canonical_sha256 FROM accepted_events WHERE event_id=:id"),
                    {"id": envelope.event_id},
                ).scalar_one_or_none()
                if existing is not None:
                    if existing == event_hash:
                        return IngestResult("duplicate_accepted", envelope.event_id)
                    raise EventRejected("event_id_content_conflict")

                run = connection.execute(
                    text("SELECT run_token,state FROM simulation_runs WHERE id=:run_id FOR UPDATE"),
                    {"run_id": envelope.simulation_run_id},
                ).first()
                if not run:
                    raise EventRejected("unknown_identity")
                if not run_accepts_event(run.state, envelope):
                    raise EventRejected("run_not_accepting_events")

                if envelope.device_id is not None and envelope.lot_id is not None:
                    identity = connection.execute(
                        text("""
                            SELECT l.run_id AS lot_run,d.run_id AS device_run,d.lot_id,d.status
                            FROM lots l JOIN devices d ON d.id=:device_id
                            WHERE l.id=:lot_id
                        """),
                        {"lot_id": envelope.lot_id, "device_id": envelope.device_id},
                    ).first()
                    if not identity or identity.lot_run != envelope.simulation_run_id \
                            or identity.device_run != envelope.simulation_run_id or identity.lot_id != envelope.lot_id:
                        raise EventRejected("unknown_identity")
                    if run.run_token not in envelope.lot_id or run.run_token not in envelope.device_id:
                        raise EventRejected("unknown_identity")

                stream_id = envelope.station_id.value if envelope.station_id is not None else "SIM"
                offset = connection.execute(
                    text("""
                        SELECT high_water_sequence FROM stream_offsets
                        WHERE run_id=:run_id AND stream_id=:stream_id FOR UPDATE
                    """),
                    {"run_id": envelope.simulation_run_id, "stream_id": stream_id},
                ).scalar_one_or_none()
                if offset is not None and envelope.sequence_number <= offset:
                    raise EventRejected("sequence_regression")

                self._validate_route(connection, envelope)
                self._validate_site(connection, envelope)
                self._validate_lifecycle(connection, envelope)
                if envelope.event_type == EventType.TEST_RESULT:
                    self._validate_pkg_visual_code(connection, envelope)
                connection.execute(
                    text("""
                        INSERT INTO accepted_events
                          (event_id,run_id,event_type,station_id,lot_id,device_id,stream_id,
                           sequence_number,event_timestamp,canonical_sha256,schema_version,key_id)
                        VALUES (:event_id,:run_id,:event_type,:station_id,:lot_id,:device_id,:stream_id,
                                :sequence_number,:event_timestamp,:canonical_sha256,'1.0',:key_id)
                    """),
                    {
                        "event_id": envelope.event_id,
                        "run_id": envelope.simulation_run_id,
                        "event_type": envelope.event_type.value,
                        "station_id": envelope.station_id.value if envelope.station_id is not None else None,
                        "lot_id": envelope.lot_id,
                        "device_id": envelope.device_id,
                        "stream_id": stream_id,
                        "sequence_number": envelope.sequence_number,
                        "event_timestamp": envelope.timestamp,
                        "canonical_sha256": event_hash,
                        "key_id": envelope.key_id,
                    },
                )
                if offset is None:
                    connection.execute(
                        text("INSERT INTO stream_offsets(run_id,stream_id,high_water_sequence) VALUES (:r,:s,:n)"),
                        {"r": envelope.simulation_run_id, "s": stream_id, "n": envelope.sequence_number},
                    )
                else:
                    if envelope.sequence_number > offset + 1:
                        connection.execute(
                            text("""
                                INSERT INTO data_quality_warnings(id,run_id,station_id,event_id,warning_code,details_json)
                                VALUES (:id,:run,:station,:event,'sequence_gap',CAST(:details AS jsonb))
                            """),
                            sequence_gap_warning_values(envelope, offset),
                        )
                    connection.execute(
                        text("""
                            UPDATE stream_offsets SET high_water_sequence=:n,updated_at=now()
                            WHERE run_id=:r AND stream_id=:s
                        """),
                        {"r": envelope.simulation_run_id, "s": stream_id, "n": envelope.sequence_number},
                    )
                self._insert_domain_facts(connection, envelope)
            return IngestResult("accepted", envelope.event_id)
        except EventRejected as error:
            return self._quarantine(topic, raw, parsed, error.reason_code)

    def _validate_route(self, connection: Connection, event: EventEnvelope) -> None:
        if event.event_type == EventType.TEST_RESULT:
            entered = connection.execute(
                text("""
                    SELECT count(*) FROM process_events
                    WHERE device_id=:device AND route_step=4 AND transition='enter'
                """), {"device": event.device_id}
            ).scalar_one()
            exited = connection.execute(
                text("""
                    SELECT count(*) FROM process_events
                    WHERE device_id=:device AND route_step=4 AND transition='exit'
                """), {"device": event.device_id}
            ).scalar_one()
            if entered != 1 or exited != 0:
                raise EventRejected("invalid_state_transition")
            return
        if event.event_type != EventType.DEVICE_TRANSITION:
            return
        payload = event.payload
        step = payload["route_step"]
        if payload["transition"] == "enter":
            prior_exit = 1 if step == 1 else connection.execute(
                text("""
                    SELECT count(*) FROM process_events
                    WHERE device_id=:device AND route_step=:step AND transition='exit' AND outcome='completed'
                """), {"device": event.device_id, "step": step - 1}
            ).scalar_one()
            if prior_exit != 1:
                raise EventRejected("invalid_state_transition")
        else:
            entered = connection.execute(
                text("""
                    SELECT count(*) FROM process_events
                    WHERE device_id=:device AND route_step=:step AND transition='enter'
                """), {"device": event.device_id, "step": step}
            ).scalar_one()
            if entered != 1:
                raise EventRejected("invalid_state_transition")
            if step == 4 and payload["outcome"] == "completed":
                tested = connection.execute(
                    text("SELECT count(*) FROM test_results WHERE device_id=:device"),
                    {"device": event.device_id},
                ).scalar_one()
                if tested != 1:
                    raise EventRejected("invalid_state_transition")

    def _validate_pkg_visual_code(self, connection: Connection, event: EventEnvelope) -> None:
        """Bind PKG_VISUAL_LOW to the accepted upstream die-visual measurement.

        The final result's other failure codes are recomputable from its own
        tester values by the shared wire validator. This cross-event check is
        intentionally fail-closed because a missing packaging fact cannot
        support a visual-result attribution.
        """

        score = connection.execute(
            text("""
                SELECT value FROM telemetry
                WHERE run_id=:run AND device_id=:device AND station_id='PKG-01'
                  AND measurement_name='die_visual_score' AND sample_kind='device_cycle'
                ORDER BY event_timestamp DESC,id DESC LIMIT 1
            """),
            {"run": event.simulation_run_id, "device": event.device_id},
        ).scalar_one_or_none()
        if score is None:
            raise EventRejected("result_contract_violation")
        has_code = "PKG_VISUAL_LOW" in event.payload["failure_codes"]
        if has_code != (float(score) < 70.0):
            raise EventRejected("result_contract_violation")

    def _validate_lifecycle(self, connection: Connection, event: EventEnvelope) -> None:
        if event.event_type != EventType.SIMULATION_LIFECYCLE or event.payload["state"] not in ("paused", "reset"):
            return
        existing = connection.execute(
            text("SELECT 1 FROM simulation_lifecycle_events WHERE run_id=:run AND state=:state"),
            {"run": event.simulation_run_id, "state": event.payload["state"]},
        ).scalar_one_or_none()
        if existing is not None:
            raise EventRejected("invalid_state_transition")

    def _validate_site(self, connection: Connection, event: EventEnvelope) -> None:
        if event.device_id is None or event.station_id not in (StationId.TST_01, StationId.TST_02):
            return
        payload = event.payload
        if event.event_type == EventType.DEVICE_TRANSITION:
            event_site = payload["site_id"]
            may_assign = (event.station_id == StationId.TST_01 and payload["route_step"] == 3
                          and payload["transition"] == "enter")
        elif event.event_type in (EventType.TELEMETRY_MEASUREMENT, EventType.TEST_RESULT):
            event_site = payload["site_id"]
            may_assign = False
        else:
            return
        assigned_site = connection.execute(
            text("SELECT assigned_site_id FROM devices WHERE id=:device FOR UPDATE"),
            {"device": event.device_id},
        ).scalar_one_or_none()
        if event_site is None or (assigned_site is None and not may_assign) \
                or (assigned_site is not None and int(assigned_site) != int(event_site)):
            raise EventRejected("invalid_state_transition")

    def _insert_domain_facts(self, connection: Connection, event: EventEnvelope) -> None:
        payload = event.payload
        if event.event_type == EventType.DEVICE_TRANSITION:
            connection.execute(
                text("""
                    INSERT INTO process_events
                      (id,source_event_id,run_id,lot_id,device_id,station_id,route_step,
                       transition,outcome,site_id,cycle_index,event_timestamp)
                    VALUES (:id,:source,:run,:lot,:device,:station,:step,:transition,:outcome,:site,:cycle,:timestamp)
                """),
                {
                    "id": f"proc_{uuid.uuid4().hex}", "source": event.event_id,
                    "run": event.simulation_run_id, "lot": event.lot_id, "device": event.device_id,
                    "station": event.station_id.value, "step": payload["route_step"],
                    "transition": payload["transition"], "outcome": payload["outcome"],
                    "site": payload["site_id"], "cycle": payload["cycle_index"], "timestamp": event.timestamp,
                },
            )
            connection.execute(
                text("UPDATE devices SET status='in_process',assigned_site_id=COALESCE(:site,assigned_site_id) WHERE id=:id"),
                {"id": event.device_id, "site": payload["site_id"]},
            )
            connection.execute(
                text("UPDATE lots SET status='in_progress',started_at=COALESCE(started_at,:time) WHERE id=:id"),
                {"id": event.lot_id, "time": event.timestamp},
            )
            if payload["transition"] == "exit" and payload["route_step"] == 4 and payload["outcome"] == "completed":
                connection.execute(
                    text("UPDATE devices SET status='completed',completed_at=:time WHERE id=:id"),
                    {"id": event.device_id, "time": event.timestamp},
                )
                connection.execute(
                    text("""
                        UPDATE lots l SET status='completed',completed_at=:time
                        WHERE l.id=:id AND NOT EXISTS (
                          SELECT 1 FROM devices d WHERE d.lot_id=l.id AND d.status <> 'completed'
                        )
                    """), {"id": event.lot_id, "time": event.timestamp},
                )
                locked_result = connection.execute(
                    text("SELECT id,version,pending_command_id FROM simulation_runs WHERE id=:id FOR UPDATE"),
                    {"id": event.simulation_run_id},
                )
                first = getattr(locked_result, "first", None)
                if not callable(first):
                    connection.execute(
                        text("""
                            UPDATE simulation_runs SET state='completed',desired_state=NULL,
                              pending_command_id=NULL,completed_at=:time,version=version+1
                            WHERE id=:id AND state='running' AND NOT EXISTS (
                              SELECT 1 FROM devices d WHERE d.run_id=:id AND d.status <> 'completed')
                        """), {"id": event.simulation_run_id, "time": event.timestamp},
                    )
                    return
                locked_run = first()
                completed_run = connection.execute(
                    text("""
                        UPDATE simulation_runs SET state='completed',desired_state=NULL,
                          pending_command_id=NULL,completed_at=:time,version=version+1
                        WHERE id=:id AND state='running' AND NOT EXISTS (
                          SELECT 1 FROM devices d WHERE d.run_id=:id AND d.status <> 'completed')
                        RETURNING version
                    """), {"id": event.simulation_run_id, "time": event.timestamp},
                ).first()
                if completed_run is not None and locked_run.pending_command_id is not None:
                    command = connection.execute(
                        text("SELECT * FROM simulation_commands WHERE id=:id FOR UPDATE"),
                        {"id": locked_run.pending_command_id},
                    ).first()
                    if command is not None and command.status in ("pending", "delivered"):
                        job = connection.execute(text("SELECT * FROM jobs WHERE id=:id FOR UPDATE"),
                                                 {"id": command.job_id}).one()
                        connection.execute(
                            text("""
                                UPDATE simulation_commands SET status='failed',acknowledged_at=:time,
                                  safe_failure_code='runtime_completed_before_command' WHERE id=:id
                            """), {"id": command.id, "time": event.timestamp},
                        )
                        connection.execute(
                            text("""
                                UPDATE jobs SET status='failed',completed_at=:time,
                                  safe_failure_code='runtime_completed_before_command' WHERE id=:id
                            """), {"id": job.id, "time": event.timestamp},
                        )
                        append_audit(
                            connection, actor_user_id=None, actor_role="service",
                            action="simulation.command_failed_on_completion", resource_type="simulation_run",
                            resource_id=event.simulation_run_id,
                            request_id=f"completion-{event.event_id}", before_version=locked_run.version,
                            after_version=completed_run.version,
                            details={"command_version": command.command_version, "simulated": True},
                        )
                        append_outbox(
                            connection, event_type="simulation.completed", resource_type="simulation_run",
                            resource_id=event.simulation_run_id, resource_version=completed_run.version,
                            payload={"run_id": event.simulation_run_id,
                                     "failed_command_version": command.command_version, "simulated": True},
                        )
        elif event.event_type == EventType.TELEMETRY_MEASUREMENT:
            for name, value in payload["measurements"].items():
                connection.execute(
                    text("""
                        INSERT INTO telemetry
                          (id,source_event_id,run_id,station_id,lot_id,device_id,site_id,
                           measurement_name,value,unit,sample_kind,event_timestamp,quality)
                        VALUES (:id,:source,:run,:station,:lot,:device,:site,:name,:value,:unit,:kind,:timestamp,'valid')
                    """),
                    {
                        "id": f"tel_{uuid.uuid4().hex}", "source": event.event_id,
                        "run": event.simulation_run_id, "station": event.station_id.value,
                        "lot": event.lot_id, "device": event.device_id, "site": payload["site_id"],
                        "name": name, "value": value, "unit": measurement_unit(event.station_id, name),
                        "kind": payload["sample_kind"], "timestamp": event.timestamp,
                    },
                )
        elif event.event_type == EventType.TEST_RESULT:
            measurements = payload["measurements"]
            connection.execute(
                text("""
                    INSERT INTO test_results
                      (id,source_event_id,run_id,lot_id,device_id,site_id,breakdown_voltage_v,
                       leakage_current_ua,on_resistance_mohm,forward_voltage_v,
                       thermal_resistance_c_per_w,test_duration_ms,test_program_version,
                       result,failure_codes,event_timestamp)
                    VALUES (:id,:source,:run,:lot,:device,:site,:breakdown,:leakage,:onres,:forward,
                            :thermal,:duration,:program,:result,CAST(:codes AS jsonb),:timestamp)
                """),
                {
                    "id": f"test_{uuid.uuid4().hex}", "source": event.event_id,
                    "run": event.simulation_run_id, "lot": event.lot_id, "device": event.device_id,
                    "site": payload["site_id"], "breakdown": measurements["breakdown_voltage_v"],
                    "leakage": measurements["leakage_current_ua"], "onres": measurements["on_resistance_mohm"],
                    "forward": measurements["forward_voltage_v"], "thermal": measurements["thermal_resistance_c_per_w"],
                    "duration": measurements["test_duration_ms"], "program": payload["test_program_version"],
                    "result": payload["result"], "codes": json.dumps(payload["failure_codes"]), "timestamp": event.timestamp,
                },
            )
        elif event.event_type == EventType.SIMULATION_LIFECYCLE \
                and payload["state"] in ("paused", "reset"):
            connection.execute(
                text("""
                    INSERT INTO simulation_lifecycle_events(id,source_event_id,run_id,state,event_timestamp)
                    VALUES (:id,:source,:run,:state,:timestamp)
                """),
                {"id": f"life_{uuid.uuid4().hex}", "source": event.event_id,
                 "run": event.simulation_run_id, "state": payload["state"], "timestamp": event.timestamp},
            )

    def _quarantine(
        self, topic: str, raw: bytes, parsed: dict[str, Any] | None, reason_code: str
    ) -> IngestResult:
        event_id = parsed.get("event_id") if parsed and isinstance(parsed.get("event_id"), str) else None
        run_id = parsed.get("simulation_run_id") if parsed and isinstance(parsed.get("simulation_run_id"), str) else None
        excerpt = None
        if parsed:
            excerpt = json.dumps(
                {"event_id": event_id, "event_type": parsed.get("event_type"), "simulated": parsed.get("simulated")},
                separators=(",", ":"), sort_keys=True,
            )[:500]
        with self.engine.begin() as connection:
            connection.execute(
                text("""
                    INSERT INTO quarantined_events
                      (id,topic,raw_sha256,event_id_if_parseable,run_id_if_parseable,
                       reason_code,redacted_excerpt,resolution_status)
                    VALUES (:id,:topic,:hash,:event,:run,:reason,:excerpt,'open')
                """),
                {
                    "id": f"q_{uuid.uuid4().hex}", "topic": topic,
                    "hash": hashlib.sha256(raw).hexdigest(), "event": event_id,
                    "run": run_id, "reason": reason_code, "excerpt": excerpt,
                },
            )
        logger.warning("MQTT event quarantined", extra={"reason_code": reason_code, "event_id": event_id})
        return IngestResult("quarantined", event_id, reason_code)
