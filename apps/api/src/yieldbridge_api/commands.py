from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

CommandType = Literal["pause", "resume", "reset", "activate_blinded_fault"]
CommandOutcome = Literal["applied", "failed"]
SIMULATOR_SAFE_FAILURE_CODES = frozenset({
    "simulator_apply_failed",
    "simulator_state_mismatch",
    "simulator_runtime_error",
})


class CommandError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _job(row: Any) -> dict[str, Any]:
    def milliseconds(value: datetime | None) -> datetime | None:
        return value.replace(microsecond=(value.microsecond // 1000) * 1000) if value is not None else None

    return {
        "job_id": row.id,
        "job_type": row.job_type,
        "resource_id": row.resource_id,
        "status": row.status,
        "command_version": row.command_version,
        "created_at": milliseconds(row.created_at),
        "completed_at": milliseconds(row.completed_at),
        "result_resource_id": row.result_resource_id,
        "safe_failure_code": row.safe_failure_code,
    }


def _parse_job_json(payload: dict[str, Any]) -> dict[str, Any]:
    parsed = dict(payload)
    for field in ("created_at", "completed_at"):
        value = parsed.get(field)
        if isinstance(value, str):
            parsed[field] = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed


def command_source_state_valid(command_type: str, state: str) -> bool:
    if command_type == "pause":
        return state == "running"
    if command_type == "resume":
        return state == "paused"
    if command_type == "reset":
        return state in ("running", "paused")
    if command_type == "activate_blinded_fault":
        return state == "running"
    return False


def ack_deadline_is_open(
    now: datetime,
    current_deadline: datetime | None,
    first_delivered_at: datetime | None,
    absolute_deadline_seconds: int = 30,
) -> bool:
    if current_deadline is None or first_delivered_at is None:
        return False
    return now <= current_deadline and now <= first_delivered_at + timedelta(seconds=absolute_deadline_seconds)


def append_audit(
    connection: Connection,
    *,
    actor_user_id: str | None,
    actor_role: str | None,
    action: str,
    resource_type: str,
    resource_id: str,
    request_id: str,
    before_version: int | None,
    after_version: int | None,
    details: dict[str, object],
) -> str:
    """Append an allowlisted, serialized hash-chain audit entry."""

    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('yieldbridge-audit-chain'))"))
    previous_hash = connection.execute(
        text("SELECT entry_hash FROM audit_logs ORDER BY occurred_at DESC,id DESC LIMIT 1")
    ).scalar_one_or_none()
    audit_id = f"aud_{uuid.uuid4().hex}"
    payload = {
        "id": audit_id, "actor_user_id": actor_user_id, "actor_role": actor_role,
        "action": action, "resource_type": resource_type, "resource_id": resource_id,
        "request_id": request_id, "before_version": before_version,
        "after_version": after_version, "details": details,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    entry_hash = hashlib.sha256((previous_hash or "").encode("ascii") + encoded).hexdigest()
    connection.execute(
        text("""
            INSERT INTO audit_logs
              (id,actor_user_id,actor_role,action,resource_type,resource_id,request_id,
               before_version,after_version,details_json,previous_hash,entry_hash)
            VALUES (:id,:actor,:role,:action,:resource_type,:resource_id,:request_id,
                    :before,:after,CAST(:details AS jsonb),:previous,:hash)
        """),
        {"id": audit_id, "actor": actor_user_id, "role": actor_role, "action": action,
         "resource_type": resource_type, "resource_id": resource_id, "request_id": request_id,
         "before": before_version, "after": after_version,
         "details": json.dumps(details, sort_keys=True, separators=(",", ":")),
         "previous": previous_hash, "hash": entry_hash},
    )
    return audit_id


def append_outbox(
    connection: Connection,
    *,
    event_type: str,
    resource_type: str,
    resource_id: str,
    resource_version: int,
    payload: dict[str, object],
) -> None:
    connection.execute(
        text("""
            INSERT INTO outbox_events
              (id,event_type,resource_type,resource_id,resource_version,payload_json)
            VALUES (:id,:event_type,:resource_type,:resource_id,:version,CAST(:payload AS jsonb))
        """),
        {"id": f"out_{uuid.uuid4().hex}", "event_type": event_type,
         "resource_type": resource_type, "resource_id": resource_id, "version": resource_version,
         "payload": json.dumps(payload, sort_keys=True, separators=(",", ":"))},
    )


def issue_command(
    engine: Engine,
    *,
    run_id: str,
    command_type: CommandType,
    expected_version: int,
    actor_user_id: str,
    actor_role: str,
    request_id: str,
    idempotency_key: str | None = None,
    request_sha256: str | None = None,
) -> dict[str, Any]:
    route_suffix = "inject-blinded-fault" if command_type == "activate_blinded_fault" else command_type
    route = f"/api/v1/simulations/{run_id}/{route_suffix}"
    with engine.begin() as connection:
        if idempotency_key:
            if request_sha256 is None:
                raise ValueError("request_sha256 is required with idempotency_key")
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                               {"lock_key": f"{actor_user_id}|{route}|{idempotency_key}"})
            replay = connection.execute(
                text("""
                    SELECT request_sha256,response_json,expires_at FROM idempotency_keys
                    WHERE user_id=:user AND route=:route AND key=:key FOR UPDATE
                """),
                {"user": actor_user_id, "route": route, "key": idempotency_key},
            ).first()
            if replay and replay.expires_at > connection.execute(text("SELECT now()" )).scalar_one():
                if replay.request_sha256 != request_sha256:
                    raise CommandError(409, "idempotency_conflict", "Idempotency key was reused with a different request")
                return _parse_job_json(dict(replay.response_json))
            if replay:
                connection.execute(
                    text("DELETE FROM idempotency_keys WHERE user_id=:user AND route=:route AND key=:key"),
                    {"user": actor_user_id, "route": route, "key": idempotency_key},
                )

        run = connection.execute(
            text("""
                SELECT id,mode,state,version,last_issued_command_version,last_applied_command_version,
                       pending_command_id,blinded_fault_active
                FROM simulation_runs WHERE id=:run_id FOR UPDATE
            """),
            {"run_id": run_id},
        ).first()
        if not run:
            raise CommandError(404, "not_found", "Simulation run not found")
        if run.version != expected_version:
            raise CommandError(409, "stale_version", "Simulation run version is stale", {"current_version": run.version})
        if run.pending_command_id is not None:
            raise CommandError(409, "command_pending", "Another simulation command is pending")

        desired_state: str | None
        if command_type == "pause" and run.state == "running":
            desired_state = "paused"
        elif command_type == "resume" and run.state == "paused":
            desired_state = "running"
        elif command_type == "reset" and run.state in ("running", "paused"):
            desired_state = "reset"
        elif command_type == "activate_blinded_fault" and run.state == "running" and run.mode == "blinded_fault" \
                and not run.blinded_fault_active:
            desired_state = None
        else:
            raise CommandError(409, "invalid_state_transition", "Command is not valid for the applied run state")

        command_version = int(run.last_issued_command_version) + 1
        command_id = f"cmd_{uuid.uuid4().hex}"
        job_id = f"job_{uuid.uuid4().hex}"
        job_type = {
            "pause": "simulation_pause", "resume": "simulation_resume",
            "reset": "simulation_reset", "activate_blinded_fault": "blinded_fault_activation",
        }[command_type]
        job_row = connection.execute(
            text("""
                INSERT INTO jobs(id,job_type,resource_id,requester_user_id,status,command_version)
                VALUES (:id,:type,:run,:requester,'queued',:version)
                RETURNING *
            """),
            {"id": job_id, "type": job_type, "run": run_id,
             "requester": actor_user_id, "version": command_version},
        ).one()
        connection.execute(
            text("""
                INSERT INTO simulation_commands
                  (id,run_id,command_version,command_type,desired_state,status,job_id)
                VALUES (:id,:run,:version,:type,:desired,'pending',:job)
            """),
            {"id": command_id, "run": run_id, "version": command_version,
             "type": command_type, "desired": desired_state, "job": job_id},
        )
        new_version = int(run.version) + 1
        connection.execute(
            text("""
                UPDATE simulation_runs SET desired_state=:desired,pending_command_id=:command,
                    last_issued_command_version=:command_version,version=:version
                WHERE id=:run
            """),
            {"desired": desired_state, "command": command_id, "command_version": command_version,
             "version": new_version, "run": run_id},
        )
        append_audit(
            connection, actor_user_id=actor_user_id, actor_role=actor_role,
            action="simulation.command_issued", resource_type="simulation_run", resource_id=run_id,
            request_id=request_id, before_version=run.version, after_version=new_version,
            details={"command_type": command_type, "command_version": command_version, "simulated": True},
        )
        append_outbox(
            connection, event_type="simulation.command_queued", resource_type="simulation_run",
            resource_id=run_id, resource_version=new_version,
            payload={"run_id": run_id, "command_version": command_version, "simulated": True},
        )
        result = _job(job_row)
        if idempotency_key:
            connection.execute(
                text("""
                    INSERT INTO idempotency_keys
                      (user_id,route,key,request_sha256,response_status,response_json,expires_at)
                    VALUES (:user,:route,:key,:hash,202,CAST(:response AS jsonb),now()+interval '24 hours')
                """),
                {"user": actor_user_id, "route": route, "key": idempotency_key,
                 "hash": request_sha256, "response": json.dumps(_jsonable(result), separators=(",", ":"))},
            )
        return result


def poll_next_command(
    engine: Engine,
    *,
    run_id: str,
    simulator_instance_id: str,
    lease_id: str,
    lease_generation: int,
    last_applied_command_version: int,
    ack_timeout_seconds: int = 5,
    max_attempts: int = 3,
    absolute_deadline_seconds: int = 30,
) -> dict[str, Any] | None:
    with engine.begin() as connection:
        run = connection.execute(
            text("SELECT id,last_applied_command_version,state FROM simulation_runs WHERE id=:run FOR UPDATE"),
            {"run": run_id},
        ).first()
        if not run:
            raise CommandError(404, "not_found", "Simulation run not found")
        if int(run.last_applied_command_version) != last_applied_command_version:
            raise CommandError(409, "command_cursor_mismatch", "Command cursor does not match applied state")
        command = connection.execute(
            text("""
                SELECT * FROM simulation_commands
                WHERE run_id=:run AND command_version=:version FOR UPDATE
            """),
            {"run": run_id, "version": last_applied_command_version + 1},
        ).first()
        job = None
        if command is not None:
            job = connection.execute(text("SELECT * FROM jobs WHERE id=:id FOR UPDATE"), {"id": command.job_id}).one()
        holder = connection.execute(
            text("""
                SELECT run_id,lease_id,lease_generation,simulator_instance_id,acknowledged_at,revoked_at
                FROM private.simulator_leases WHERE run_id=:run FOR UPDATE
            """), {"run": run_id},
        ).first()
        if not holder or holder.acknowledged_at is None or holder.revoked_at is not None \
                or holder.lease_id != lease_id or holder.lease_generation != lease_generation \
                or holder.simulator_instance_id != simulator_instance_id:
            raise CommandError(403, "lease_owner_mismatch", "Simulator lease owner does not match")
        connection.execute(
            text("UPDATE private.simulator_leases SET holder_last_seen_at=now() WHERE run_id=:run"),
            {"run": run_id},
        )
        if command is None or command.status not in ("pending", "delivered"):
            return None
        if not command_source_state_valid(command.command_type, run.state):
            raise CommandError(409, "command_cursor_mismatch", "Applied run state no longer accepts this command")

        now = connection.execute(text("SELECT now()" )).scalar_one()
        if command.status == "pending":
            attempt = 1
            command = connection.execute(
                text("""
                    UPDATE simulation_commands SET status='delivered',first_delivered_at=now(),
                      delivery_attempts=1,ack_deadline=now()+(:seconds * interval '1 second')
                    WHERE id=:id RETURNING *
                """), {"id": command.id, "seconds": ack_timeout_seconds},
            ).one()
            connection.execute(text("UPDATE jobs SET status='running' WHERE id=:id AND status='queued'"),
                               {"id": job.id})
        elif command.ack_deadline is not None and command.ack_deadline <= now:
            absolute_expired = command.first_delivered_at is None or command.first_delivered_at <= now - timedelta(
                seconds=absolute_deadline_seconds)
            if command.delivery_attempts >= max_attempts or absolute_expired:
                _timeout_command(connection, run, command, job, "simulation_command_timeout")
                return None
            attempt = int(command.delivery_attempts) + 1
            command = connection.execute(
                text("""
                    UPDATE simulation_commands SET delivery_attempts=:attempt,
                      ack_deadline=LEAST(
                        now()+(:seconds * interval '1 second'),
                        first_delivered_at+(:absolute * interval '1 second'))
                    WHERE id=:id RETURNING *
                """), {"id": command.id, "attempt": attempt, "seconds": ack_timeout_seconds,
                         "absolute": absolute_deadline_seconds},
            ).one()
        else:
            attempt = int(command.delivery_attempts)
        return {
            "command_id": command.id, "run_id": command.run_id,
            "command_version": command.command_version, "command_type": command.command_type,
            "desired_state": command.desired_state, "delivery_attempt": attempt,
            "ack_deadline": command.ack_deadline,
        }


def acknowledge_command(
    engine: Engine,
    *,
    run_id: str,
    command_version: int,
    simulator_instance_id: str,
    lease_id: str,
    lease_generation: int,
    command_id: str,
    outcome: CommandOutcome,
    observed_state: Literal["running", "paused", "reset", "failed"],
    safe_failure_code: str | None,
    absolute_deadline_seconds: int = 30,
) -> dict[str, Any]:
    with engine.begin() as connection:
        run = connection.execute(
            text("SELECT * FROM simulation_runs WHERE id=:run FOR UPDATE"), {"run": run_id}
        ).first()
        if not run:
            raise CommandError(409, "command_cursor_mismatch", "Command is missing or out of order")
        command = connection.execute(
            text("SELECT * FROM simulation_commands WHERE run_id=:run AND command_version=:version FOR UPDATE"),
            {"run": run_id, "version": command_version},
        ).first()
        if not command:
            raise CommandError(409, "command_cursor_mismatch", "Command is missing or out of order")
        job = connection.execute(text("SELECT * FROM jobs WHERE id=:id FOR UPDATE"), {"id": command.job_id}).one()
        if command.status in ("applied", "failed"):
            matched = (
                command.id == command_id and command.ack_instance_id == simulator_instance_id
                and command.ack_lease_id == lease_id and command.ack_lease_generation == lease_generation
                and command.ack_outcome == outcome and command.observed_state == observed_state
                and command.safe_failure_code == safe_failure_code
            )
            if not matched:
                raise CommandError(409, "ack_conflict", "Command was acknowledged with different values")
            return {
                "run_id": run_id, "command_id": command.id, "command_version": command.command_version,
                "status": command.status, "public_run_version": command.ack_public_run_version,
                "applied_state": command.observed_state, "acknowledged_at": command.acknowledged_at,
            }
        if command.status == "timed_out":
            raise CommandError(409, "ack_conflict", "Command acknowledgement deadline has passed")
        if command.id != command_id or command.status != "delivered":
            raise CommandError(409, "command_cursor_mismatch", "Command is missing or out of order")
        now = connection.execute(text("SELECT clock_timestamp()" )).scalar_one()
        if not ack_deadline_is_open(
            now, command.ack_deadline, command.first_delivered_at, absolute_deadline_seconds
        ):
            raise CommandError(409, "ack_deadline_expired", "Command acknowledgement deadline has passed")
        holder = connection.execute(
            text("SELECT * FROM private.simulator_leases WHERE run_id=:run FOR UPDATE"), {"run": run_id}
        ).first()
        if not holder or holder.acknowledged_at is None or holder.revoked_at is not None \
                or holder.lease_id != lease_id or holder.lease_generation != lease_generation \
                or holder.simulator_instance_id != simulator_instance_id:
            raise CommandError(403, "lease_owner_mismatch", "Simulator lease owner does not match")
        if command_version != int(run.last_applied_command_version) + 1:
            raise CommandError(409, "command_cursor_mismatch", "Command is missing or out of order")
        if not command_source_state_valid(command.command_type, run.state):
            raise CommandError(409, "ack_conflict", "Applied run state no longer accepts this command")

        expected_applied = {
            "pause": "paused", "resume": "running", "reset": "reset",
            "activate_blinded_fault": "running",
        }[command.command_type]
        if outcome == "applied":
            if observed_state != expected_applied or safe_failure_code is not None:
                raise CommandError(409, "ack_conflict", "Applied acknowledgement does not match the command")
            terminal_status = "applied"
            failure_code = None
            new_state = observed_state
            health = "healthy"
            job_status = "succeeded"
        else:
            if observed_state != "failed" or safe_failure_code not in SIMULATOR_SAFE_FAILURE_CODES:
                raise CommandError(409, "ack_conflict", "Failed acknowledgement requires a safe failure code")
            terminal_status = "failed"
            failure_code = "simulation_command_failed"
            new_state = "failed"
            health = "failed"
            job_status = "failed"

        acknowledged_at = now
        new_public_version = int(run.version) + 1
        connection.execute(
            text("""
                UPDATE simulation_commands SET status=:status,acknowledged_at=:ack,
                  safe_failure_code=:safe,ack_instance_id=:instance,ack_lease_id=:lease,
                  ack_lease_generation=:generation,ack_outcome=:outcome,observed_state=:observed,
                  ack_public_run_version=:public_version
                WHERE id=:id
            """),
            {"status": terminal_status, "ack": acknowledged_at, "safe": safe_failure_code,
             "instance": simulator_instance_id, "lease": lease_id, "generation": lease_generation,
             "outcome": outcome, "observed": observed_state, "public_version": new_public_version,
             "id": command.id},
        )
        connection.execute(
            text("""
                UPDATE jobs SET status=:status,completed_at=:ack,result_resource_id=:resource,
                  safe_failure_code=:safe WHERE id=:id
            """),
            {"status": job_status, "ack": acknowledged_at,
             "resource": run_id if outcome == "applied" else None,
             "safe": safe_failure_code, "id": job.id},
        )
        applied_version = command_version if outcome == "applied" else run.last_applied_command_version
        connection.execute(
            text("""
                UPDATE simulation_runs SET state=:state,health=:health,failure_code=:failure,
                  desired_state=NULL,pending_command_id=NULL,last_applied_command_version=:applied,
                  blinded_fault_active=CASE WHEN :activate AND :outcome='applied' THEN true ELSE blinded_fault_active END,
                  completed_at=CASE WHEN :state IN ('reset','failed') THEN :ack ELSE completed_at END,
                  version=:version WHERE id=:run
            """),
            {"state": new_state, "health": health, "failure": failure_code, "applied": applied_version,
             "activate": command.command_type == "activate_blinded_fault", "outcome": outcome,
             "ack": acknowledged_at, "version": new_public_version, "run": run_id},
        )
        if command.command_type == "activate_blinded_fault" and outcome == "applied":
            connection.execute(
                text("UPDATE private.simulation_ground_truth SET fault_activated_at=:ack WHERE run_id=:run"),
                {"ack": acknowledged_at, "run": run_id},
            )
        append_audit(
            connection, actor_user_id=simulator_instance_id, actor_role="service",
            action=f"simulation.command_{terminal_status}", resource_type="simulation_run", resource_id=run_id,
            request_id=f"internal-command-{command_version}", before_version=run.version,
            after_version=new_public_version,
            details={"command_type": command.command_type, "command_version": command_version,
                     "outcome": outcome, "simulated": True},
        )
        append_outbox(
            connection, event_type=f"simulation.command_{terminal_status}",
            resource_type="simulation_run", resource_id=run_id, resource_version=new_public_version,
            payload={"run_id": run_id, "command_version": command_version,
                     "status": terminal_status, "simulated": True},
        )
        return {
            "run_id": run_id, "command_id": command.id, "command_version": command_version,
            "status": terminal_status, "public_run_version": new_public_version,
            "applied_state": new_state, "acknowledged_at": acknowledged_at,
        }


def _timeout_command(connection: Connection, run: Any, command: Any, job: Any, failure_code: str) -> None:
    run_id = run.id
    new_version = int(run.version) + 1
    connection.execute(
        text("""
            UPDATE simulation_commands SET status='timed_out',safe_failure_code=:failure,
              acknowledged_at=now() WHERE id=:id AND status='delivered'
        """), {"id": command.id, "failure": failure_code},
    )
    connection.execute(
        text("""
            UPDATE jobs SET status='failed',completed_at=now(),safe_failure_code=:failure
            WHERE id=:id
        """), {"id": job.id, "failure": failure_code},
    )
    connection.execute(
        text("""
            UPDATE simulation_runs SET state='failed',health='failed',
              failure_code='simulation_command_timeout',desired_state=NULL,pending_command_id=NULL,
              completed_at=now(),version=:version WHERE id=:run
        """), {"run": run_id, "version": new_version},
    )
    connection.execute(
        text("UPDATE private.simulator_leases SET revoked_at=COALESCE(revoked_at,now()) WHERE run_id=:run"),
        {"run": run_id},
    )
    append_audit(
        connection, actor_user_id=None, actor_role="service", action="simulation.command_timed_out",
        resource_type="simulation_run", resource_id=run_id, request_id=f"watchdog-{command.id}",
        before_version=run.version, after_version=new_version,
        details={"command_version": command.command_version, "simulated": True},
    )
    append_outbox(
        connection, event_type="simulation.command_timed_out", resource_type="simulation_run",
        resource_id=run_id, resource_version=new_version,
        payload={"run_id": run_id, "command_version": command.command_version, "simulated": True},
    )


def get_job(engine: Engine, job_id: str, requester_user_id: str, requester_role: str) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = connection.execute(text("SELECT * FROM jobs WHERE id=:id"), {"id": job_id}).first()
    if row is None:
        return None
    if requester_role not in ("admin", "auditor") and row.requester_user_id != requester_user_id:
        return None
    return _job(row)
