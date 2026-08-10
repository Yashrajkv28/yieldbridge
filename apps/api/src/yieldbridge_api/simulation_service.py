from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.commands import _timeout_command, append_audit, append_outbox
from yieldbridge_api.provisioning import CROCKFORD, ProvisionedRun


class SimulationMutationError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class GroundTruthRevealRecord:
    run_id: str
    incident_id: str
    analysis_id: str
    exact_scenario: Literal[
        "normal",
        "pkg_alignment_drift",
        "handler_site3_contact_degradation",
        "handler_thermal_instability",
    ]
    true_hypothesis: str | None
    affected_station_id: str | None
    affected_site_id: int | None
    fault_start_ordinal: int | None
    fault_end_ordinal: int | None
    prediction_matched: bool | None
    revealed_at: datetime
    audit_id: str


def _new_run_identity(connection: Any) -> tuple[str, str]:
    for _ in range(32):
        token = "".join(secrets.choice(CROCKFORD) for _ in range(8))
        exists = connection.execute(
            text("/* simulation-replay:token-exists */ SELECT 1 FROM simulation_runs WHERE run_token=:token"),
            {"token": token},
        ).scalar_one_or_none()
        if exists is None:
            return f"run_{token}", token
    raise SimulationMutationError(503, "provisioning_failed", "Unable to allocate a run identifier")


def _replay_request_hash(expected_version: int, speed_multiplier: float | None) -> str:
    body = {
        "confirmation": True,
        "expected_version": expected_version,
        "speed_multiplier": speed_multiplier,
    }
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def replay_simulation_run(
    engine: Engine,
    *,
    source_run_id: str,
    expected_version: int,
    speed_multiplier: float | None,
    actor_user_id: str,
    actor_role: str,
    request_id: str,
    idempotency_key: str | None = None,
) -> ProvisionedRun:
    """Create an independently blinded run from one completed local source run.

    This must execute through the truth-role engine: public callers supply only
    the source run ID and public replay controls, while the exact scenario and
    private formula configuration are copied without crossing the REST boundary.
    """

    route = f"/api/v1/simulations/{source_run_id}/replay"
    request_hash = _replay_request_hash(expected_version, speed_multiplier)
    with engine.begin() as connection:
        if idempotency_key is not None:
            connection.execute(
                text("/* simulation-replay:idempotency-lock */ SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"{actor_user_id}|{route}|{idempotency_key}"},
            )
            prior = connection.execute(
                text("""/* simulation-replay:idempotency-read */
                    SELECT request_sha256,response_json,(expires_at > now()) AS is_live
                    FROM idempotency_keys
                    WHERE user_id=:user AND route=:route AND key=:key FOR UPDATE
                """),
                {"user": actor_user_id, "route": route, "key": idempotency_key},
            ).first()
            if prior is not None and prior.is_live:
                if prior.request_sha256 != request_hash:
                    raise SimulationMutationError(
                        409, "idempotency_conflict",
                        "Idempotency key was reused with a different request",
                    )
                payload = dict(prior.response_json)
                return ProvisionedRun(run_id=str(payload["run_id"]), run_token=str(payload["run_token"]))
            if prior is not None:
                connection.execute(
                    text("""/* simulation-replay:idempotency-expire */
                        DELETE FROM idempotency_keys WHERE user_id=:user AND route=:route AND key=:key
                    """),
                    {"user": actor_user_id, "route": route, "key": idempotency_key},
                )

        connection.execute(
            text("/* simulation-replay:active-lock */ SELECT pg_advisory_xact_lock(hashtext('SIM-FAB-01-active-run'))")
        )
        source = connection.execute(
            text("""/* simulation-replay:source */
                SELECT id,factory_id,seed,mode,state,speed_multiplier,devices_per_lot,
                       lot_count,version
                FROM simulation_runs WHERE id=:run FOR UPDATE
            """),
            {"run": source_run_id},
        ).first()
        if source is None:
            raise SimulationMutationError(404, "source_not_found", "Replay source run not found")
        if int(source.version) != expected_version:
            raise SimulationMutationError(
                409, "stale_version", "Simulation run version is stale",
                {"current_version": int(source.version)},
            )
        if source.state not in ("completed", "reset"):
            raise SimulationMutationError(
                409, "source_not_replayable",
                "Only a completed or reset simulated run can be replayed",
            )
        active = connection.execute(
            text("""/* simulation-replay:active */
                SELECT id FROM simulation_runs
                WHERE factory_id=:factory AND state IN ('provisioning','running','paused') LIMIT 1
            """),
            {"factory": source.factory_id},
        ).scalar_one_or_none()
        if active is not None:
            raise SimulationMutationError(409, "run_active", "A simulated run is already active")
        truth = connection.execute(
            text("""/* simulation-replay:truth */
                SELECT truth_version,exact_scenario,true_hypothesis,formula_id,private_config_json,
                       blinding_secret_version,fault_start_ordinal,fault_end_ordinal,
                       affected_station_id,affected_site_id,expected_measurements_json,
                       segmentation_parameters_json
                FROM private.simulation_ground_truth WHERE run_id=:run FOR UPDATE
            """),
            {"run": source_run_id},
        ).first()
        if truth is None:
            raise SimulationMutationError(
                409, "source_not_replayable", "The simulated source run is not replayable",
            )

        run_id, run_token = _new_run_identity(connection)
        replay_speed = float(source.speed_multiplier if speed_multiplier is None else speed_multiplier)
        connection.execute(
            text("""/* simulation-replay:insert-run */
                INSERT INTO simulation_runs
                  (id,run_token,factory_id,source_run_id,seed,mode,state,desired_state,health,
                   speed_multiplier,devices_per_lot,lot_count,version,
                   last_issued_command_version,last_applied_command_version,blinded_fault_active)
                VALUES (:id,:token,:factory,:source,:seed,:mode,'provisioning',NULL,'healthy',
                        :speed,:devices,:lots,1,0,0,false)
            """),
            {
                "id": run_id, "token": run_token, "factory": source.factory_id,
                "source": source_run_id, "seed": int(source.seed), "mode": source.mode,
                "speed": replay_speed, "devices": int(source.devices_per_lot),
                "lots": int(source.lot_count),
            },
        )
        for lot_ordinal in range(1, int(source.lot_count) + 1):
            lot_id = f"LOT-{run_token}-{lot_ordinal:04d}"
            connection.execute(
                text("""/* simulation-replay:insert-lot */
                    INSERT INTO lots(id,run_id,product_id,ordinal,status,planned_device_count)
                    VALUES (:id,:run,'PROD-SIM-POWER-01',:ordinal,'created',:count)
                """),
                {
                    "id": lot_id, "run": run_id, "ordinal": lot_ordinal,
                    "count": int(source.devices_per_lot),
                },
            )
            connection.execute(
                text("""/* simulation-replay:insert-devices */
                    INSERT INTO devices(id,run_id,lot_id,ordinal,status)
                    SELECT 'DEV-' || :token || '-' || lpad(CAST(:lot AS text),4,'0') || '-' ||
                           lpad(n::text,4,'0'),:run,:lot_id,n,'created'
                    FROM generate_series(1,:count) AS n
                """),
                {
                    "token": run_token, "lot": lot_ordinal, "run": run_id,
                    "lot_id": lot_id, "count": int(source.devices_per_lot),
                },
            )

        private_config = dict(truth.private_config_json)
        private_config["run_id"] = run_id
        private_config["speed_multiplier"] = replay_speed
        connection.execute(
            text("""/* simulation-replay:insert-truth */
                INSERT INTO private.simulation_ground_truth
                  (run_id,truth_version,exact_scenario,true_hypothesis,formula_id,private_config_json,
                   blinding_secret_version,fault_start_ordinal,fault_end_ordinal,affected_station_id,
                   affected_site_id,expected_measurements_json,segmentation_parameters_json)
                VALUES (:run,:truth_version,:scenario,:hypothesis,:formula,CAST(:config AS jsonb),
                        :secret_version,:start,:end,:station,:site,CAST(:measurements AS jsonb),
                        CAST(:segmentation AS jsonb))
            """),
            {
                "run": run_id, "truth_version": truth.truth_version,
                "scenario": truth.exact_scenario, "hypothesis": truth.true_hypothesis,
                "formula": truth.formula_id,
                "config": json.dumps(private_config, sort_keys=True, separators=(",", ":")),
                "secret_version": truth.blinding_secret_version,
                "start": truth.fault_start_ordinal, "end": truth.fault_end_ordinal,
                "station": truth.affected_station_id, "site": truth.affected_site_id,
                "measurements": json.dumps(truth.expected_measurements_json, separators=(",", ":")),
                "segmentation": json.dumps(truth.segmentation_parameters_json, separators=(",", ":")),
            },
        )
        append_audit(
            connection,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="simulation.replayed",
            resource_type="simulation_run",
            resource_id=run_id,
            request_id=request_id,
            before_version=None,
            after_version=1,
            details={
                "source_run_id": source_run_id,
                "speed_overridden": speed_multiplier is not None,
                "simulated": True,
            },
        )
        result = ProvisionedRun(run_id=run_id, run_token=run_token)
        if idempotency_key is not None:
            connection.execute(
                text("""/* simulation-replay:idempotency-write */
                    INSERT INTO idempotency_keys
                      (user_id,route,key,request_sha256,response_status,response_json,expires_at)
                    VALUES (:user,:route,:key,:hash,201,CAST(:response AS jsonb),now()+interval '24 hours')
                """),
                {
                    "user": actor_user_id, "route": route, "key": idempotency_key,
                    "hash": request_hash,
                    "response": json.dumps(
                        {"run_id": run_id, "run_token": run_token}, separators=(",", ":")
                    ),
                },
            )
        return result


def reveal_simulation_ground_truth(
    engine: Engine,
    *,
    run_id: str,
    incident_id: str,
    analysis_id: str,
    actor_user_id: str,
    actor_role: str,
    request_id: str,
) -> GroundTruthRevealRecord:
    """Reveal one completed run only after a current, verified analysis is stored."""

    with engine.begin() as connection:
        run = connection.execute(
            text("""/* simulation-reveal:run */
                SELECT id,state FROM simulation_runs WHERE id=:run FOR UPDATE
            """),
            {"run": run_id},
        ).first()
        if run is None:
            raise SimulationMutationError(404, "not_found", "Simulation run not found")
        if run.state != "completed":
            raise SimulationMutationError(
                409, "analysis_required",
                "The simulated run must be completed and analyzed before ground-truth reveal",
            )
        prediction = connection.execute(
            text("""/* simulation-reveal:analysis */
                SELECT i.id AS incident_id,i.run_id,i.version,i.latest_analysis_id,
                       a.id AS analysis_id,a.incident_version,a.leading_hypothesis,
                       a.verification_status
                FROM incidents i
                LEFT JOIN incident_analyses a ON a.id=:analysis AND a.incident_id=i.id
                WHERE i.id=:incident
            """),
            {"incident": incident_id, "analysis": analysis_id},
        ).first()
        if (
            prediction is None
            or prediction.run_id != run_id
            or prediction.analysis_id is None
            or prediction.latest_analysis_id != analysis_id
            or int(prediction.incident_version) != int(prediction.version)
            or prediction.verification_status != "passed"
        ):
            raise SimulationMutationError(
                409, "analysis_required",
                "A current verified incident analysis for this simulated run is required",
            )
        truth = connection.execute(
            text("""/* simulation-reveal:truth */
                SELECT exact_scenario,true_hypothesis,affected_station_id,affected_site_id,
                       fault_start_ordinal,fault_end_ordinal,revealed_at
                FROM private.simulation_ground_truth WHERE run_id=:run FOR UPDATE
            """),
            {"run": run_id},
        ).first()
        if truth is None:
            raise SimulationMutationError(404, "not_found", "Simulation ground truth not found")
        if truth.revealed_at is not None:
            raise SimulationMutationError(
                409, "already_revealed", "Simulation ground truth was already revealed",
            )
        revealed_at = connection.execute(
            text("""/* simulation-reveal:update */
                UPDATE private.simulation_ground_truth
                SET revealed_at=clock_timestamp(),revealed_by=:actor
                WHERE run_id=:run AND revealed_at IS NULL
                RETURNING revealed_at
            """),
            {"run": run_id, "actor": actor_user_id},
        ).scalar_one()
        audit_id = append_audit(
            connection,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="simulation.ground_truth_revealed",
            resource_type="simulation_run",
            resource_id=run_id,
            request_id=request_id,
            before_version=None,
            after_version=None,
            details={
                "incident_id": incident_id,
                "analysis_id": analysis_id,
                "simulated": True,
            },
        )
        prediction_matched = (
            None
            if truth.true_hypothesis is None
            else prediction.leading_hypothesis == truth.true_hypothesis
        )
        return GroundTruthRevealRecord(
            run_id=run_id,
            incident_id=incident_id,
            analysis_id=analysis_id,
            exact_scenario=truth.exact_scenario,
            true_hypothesis=truth.true_hypothesis,
            affected_station_id=truth.affected_station_id,
            affected_site_id=truth.affected_site_id,
            fault_start_ordinal=truth.fault_start_ordinal,
            fault_end_ordinal=truth.fault_end_ordinal,
            prediction_matched=prediction_matched,
            revealed_at=revealed_at,
            audit_id=audit_id,
        )


@dataclass(frozen=True)
class WatchdogResult:
    lease_failures: int = 0
    command_timeouts: int = 0
    holders_degraded: int = 0
    holder_failures: int = 0


def run_watchdog(
    engine: Engine,
    *,
    command_max_age_seconds: int = 30,
    degraded_after_seconds: int = 10,
    failed_after_seconds: int = 30,
) -> WatchdogResult:
    """Fail closed when lease/command ownership becomes uncertain.

    The truth-role engine is required because holder revocation lives in the
    private schema. One advisory lock makes multiple API workers harmless.
    """

    lease_failures = command_timeouts = holders_degraded = holder_failures = 0
    with engine.begin() as connection:
        acquired = connection.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtext('yieldbridge-runtime-watchdog'))")
        ).scalar_one()
        if not acquired:
            return WatchdogResult()

        exhausted = connection.execute(
            text("""
                SELECT r.id,r.version,l.lease_generation
                FROM simulation_runs r JOIN private.simulator_leases l ON l.run_id=r.id
                WHERE r.state='provisioning' AND l.acknowledged_at IS NULL AND l.revoked_at IS NULL
                  AND l.lease_expires_at <= now() AND l.lease_generation >= 3
                FOR UPDATE OF r,l
            """)
        ).all()
        for row in exhausted:
            new_version = int(row.version) + 1
            connection.execute(
                text("""
                    UPDATE simulation_runs SET state='failed',health='failed',
                      failure_code='simulator_lease_failed',completed_at=now(),version=:version
                    WHERE id=:run
                """), {"run": row.id, "version": new_version},
            )
            connection.execute(
                text("UPDATE private.simulator_leases SET revoked_at=now() WHERE run_id=:run"),
                {"run": row.id},
            )
            append_audit(
                connection, actor_user_id=None, actor_role="service",
                action="simulation.lease_failed", resource_type="simulation_run", resource_id=row.id,
                request_id=f"watchdog-lease-{row.id}", before_version=row.version, after_version=new_version,
                details={"lease_generation": row.lease_generation, "simulated": True},
            )
            append_outbox(
                connection, event_type="simulation.lease_failed", resource_type="simulation_run",
                resource_id=row.id, resource_version=new_version,
                payload={"run_id": row.id, "simulated": True},
            )
            lease_failures += 1

        timed_out_candidates = connection.execute(
            text("""
                SELECT c.id,c.run_id FROM simulation_commands c
                JOIN simulation_runs r ON r.id=c.run_id
                WHERE c.status='delivered' AND
                  ((c.delivery_attempts >= 3 AND c.ack_deadline <= now()) OR
                   c.first_delivered_at <= now()-(:max_age * interval '1 second'))
                  AND r.state NOT IN ('failed','completed','reset')
            """), {"max_age": command_max_age_seconds},
        ).all()
        for candidate in timed_out_candidates:
            run = connection.execute(
                text("SELECT * FROM simulation_runs WHERE id=:run FOR UPDATE"), {"run": candidate.run_id}
            ).one()
            command = connection.execute(
                text("SELECT * FROM simulation_commands WHERE id=:id FOR UPDATE"), {"id": candidate.id}
            ).one()
            if command.status != "delivered":
                continue
            now = connection.execute(text("SELECT clock_timestamp()" )).scalar_one()
            deadline_expired = command.ack_deadline is None or command.ack_deadline <= now
            absolute_expired = (command.first_delivered_at is None
                                or command.first_delivered_at <= now - timedelta(seconds=command_max_age_seconds))
            if not ((command.delivery_attempts >= 3 and deadline_expired) or absolute_expired):
                continue
            job = connection.execute(text("SELECT * FROM jobs WHERE id=:id FOR UPDATE"),
                                     {"id": command.job_id}).one()
            _timeout_command(connection, run, command, job, "simulation_command_timeout")
            command_timeouts += 1

        stale_holder_candidates = connection.execute(
            text("""
                SELECT r.id
                FROM simulation_runs r JOIN private.simulator_leases l ON l.run_id=r.id
                WHERE r.state IN ('running','paused') AND l.acknowledged_at IS NOT NULL
                  AND l.revoked_at IS NULL
                  AND COALESCE(l.holder_last_seen_at,l.acknowledged_at)
                      <= now()-(:degraded * interval '1 second')
            """), {"degraded": degraded_after_seconds},
        ).all()
        for candidate in stale_holder_candidates:
            row = connection.execute(
                text("SELECT id,version,health,pending_command_id,state FROM simulation_runs WHERE id=:run FOR UPDATE"),
                {"run": candidate.id},
            ).one()
            command = job = None
            if row.pending_command_id:
                command = connection.execute(
                    text("SELECT * FROM simulation_commands WHERE id=:id FOR UPDATE"),
                    {"id": row.pending_command_id},
                ).first()
                if command is not None:
                    job = connection.execute(text("SELECT * FROM jobs WHERE id=:id FOR UPDATE"),
                                             {"id": command.job_id}).one()
            lease = connection.execute(
                text("SELECT * FROM private.simulator_leases WHERE run_id=:run FOR UPDATE"),
                {"run": row.id},
            ).one()
            now = connection.execute(text("SELECT clock_timestamp()" )).scalar_one()
            last_seen = lease.holder_last_seen_at or lease.acknowledged_at
            if row.state not in ("running", "paused") or lease.revoked_at is not None or last_seen is None:
                continue
            silence = (now - last_seen).total_seconds()
            if silence <= degraded_after_seconds:
                continue
            new_version = int(row.version) + 1
            if silence > failed_after_seconds:
                connection.execute(
                    text("""
                        UPDATE simulation_runs SET state='failed',health='failed',failure_code='runtime_failed',
                          desired_state=NULL,pending_command_id=NULL,completed_at=now(),version=:version
                        WHERE id=:run
                    """), {"run": row.id, "version": new_version},
                )
                connection.execute(
                    text("UPDATE private.simulator_leases SET revoked_at=now() WHERE run_id=:run"),
                    {"run": row.id},
                )
                if command is not None and job is not None:
                    connection.execute(
                        text("""
                            UPDATE simulation_commands SET status='failed',safe_failure_code='runtime_failed',
                              acknowledged_at=now() WHERE id=:id AND status IN ('pending','delivered')
                        """), {"id": command.id},
                    )
                    connection.execute(
                        text("""
                            UPDATE jobs SET status='failed',safe_failure_code='runtime_failed',completed_at=now()
                            WHERE id=(SELECT job_id FROM simulation_commands WHERE id=:id)
                        """), {"id": command.id},
                    )
                action = "simulation.holder_failed"
                event_type = "simulation.runtime_failed"
                holder_failures += 1
            elif row.health == "healthy":
                connection.execute(
                    text("UPDATE simulation_runs SET health='degraded',version=:version WHERE id=:run"),
                    {"run": row.id, "version": new_version},
                )
                action = "simulation.holder_degraded"
                event_type = "simulation.health_degraded"
                holders_degraded += 1
            else:
                continue
            append_audit(
                connection, actor_user_id=None, actor_role="service", action=action,
                resource_type="simulation_run", resource_id=row.id,
                request_id=f"watchdog-holder-{row.id}", before_version=row.version,
                after_version=new_version,
                details={"health": "failed" if silence > failed_after_seconds else "degraded", "simulated": True},
            )
            append_outbox(
                connection, event_type=event_type, resource_type="simulation_run",
                resource_id=row.id, resource_version=new_version,
                payload={"run_id": row.id, "simulated": True},
            )

    return WatchdogResult(lease_failures, command_timeouts, holders_degraded, holder_failures)
