from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.commands import append_audit, append_outbox


class LeaseError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _response(row: Any) -> dict[str, Any]:
    return {
        "lease_id": row.lease_id,
        "lease_generation": row.lease_generation,
        "simulator_instance_id": row.simulator_instance_id,
        "request_id": row.request_id,
        "lease_expires_at": row.lease_expires_at,
        "config": row.private_config_json,
    }


def claim_next(engine: Engine, instance_id: str, request_id: str) -> dict[str, Any] | None:
    with engine.begin() as connection:
        existing = connection.execute(
            text("""
                SELECT l.lease_id,l.lease_generation,l.simulator_instance_id,l.request_id,
                       l.lease_expires_at,t.private_config_json
                FROM private.simulator_leases l
                JOIN private.simulation_ground_truth t ON t.run_id=l.run_id
                WHERE l.simulator_instance_id=:instance_id AND l.request_id=:request_id
                  AND l.acknowledged_at IS NULL AND l.revoked_at IS NULL
                  AND l.lease_expires_at > now()
            """),
            {"instance_id": instance_id, "request_id": request_id},
        ).first()
        if existing:
            return _response(existing)

        candidate = connection.execute(
            text("""
                SELECT r.id,r.version,l.lease_generation,l.lease_expires_at
                FROM simulation_runs r
                LEFT JOIN private.simulator_leases l ON l.run_id=r.id
                WHERE r.state='provisioning'
                  AND (l.run_id IS NULL OR (l.acknowledged_at IS NULL AND l.lease_expires_at <= now()))
                ORDER BY r.created_at
                FOR UPDATE OF r SKIP LOCKED
                LIMIT 1
            """)
        ).first()
        if not candidate:
            return None
        if candidate.lease_generation is not None and candidate.lease_generation >= 3:
            failed = connection.execute(
                text("""
                    UPDATE simulation_runs SET state='failed',health='failed',
                      failure_code='simulator_lease_failed',completed_at=now(),version=version+1
                    WHERE id=:id RETURNING version
                """),
                {"id": candidate.id},
            ).one()
            connection.execute(
                text("UPDATE private.simulator_leases SET revoked_at=now() WHERE run_id=:id"),
                {"id": candidate.id},
            )
            append_audit(
                connection, actor_user_id=None, actor_role="service",
                action="simulation.lease_failed", resource_type="simulation_run",
                resource_id=candidate.id, request_id=f"lease-exhausted-{candidate.id}",
                before_version=candidate.version, after_version=failed.version,
                details={"lease_generation": candidate.lease_generation, "simulated": True},
            )
            append_outbox(
                connection, event_type="simulation.lease_failed", resource_type="simulation_run",
                resource_id=candidate.id, resource_version=failed.version,
                payload={"run_id": candidate.id, "simulated": True},
            )
            return None

        generation = (candidate.lease_generation or 0) + 1
        lease_id = f"lease_{secrets.token_urlsafe(18)}"
        row = connection.execute(
            text("""
                INSERT INTO private.simulator_leases
                  (run_id,lease_id,lease_generation,simulator_instance_id,request_id,lease_expires_at)
                VALUES (:run_id,:lease_id,:generation,:instance_id,:request_id,now()+interval '30 seconds')
                ON CONFLICT (run_id) DO UPDATE SET
                  lease_id=EXCLUDED.lease_id, lease_generation=EXCLUDED.lease_generation,
                  simulator_instance_id=EXCLUDED.simulator_instance_id, request_id=EXCLUDED.request_id,
                  leased_at=now(), lease_expires_at=EXCLUDED.lease_expires_at,
                  acknowledged_at=NULL, revoked_at=NULL
                RETURNING lease_id,lease_generation,simulator_instance_id,request_id,lease_expires_at
            """),
            {
                "run_id": candidate.id,
                "lease_id": lease_id,
                "generation": generation,
                "instance_id": instance_id,
                "request_id": request_id,
            },
        ).one()
        truth = connection.execute(
            text("SELECT private_config_json FROM private.simulation_ground_truth WHERE run_id=:id"),
            {"id": candidate.id},
        ).scalar_one()
        return _response(type("LeaseRow", (), {**row._mapping, "private_config_json": truth})())


def acknowledge_lease(
    engine: Engine, lease_id: str, instance_id: str, generation: int
) -> dict[str, Any]:
    with engine.begin() as connection:
        run_id = connection.execute(
            text("SELECT run_id FROM private.simulator_leases WHERE lease_id=:lease_id"),
            {"lease_id": lease_id},
        ).scalar_one_or_none()
        if run_id is None:
            raise LeaseError(409, "lease_expired", "Lease is expired or stale")
        locked_run = connection.execute(
            text("SELECT id,version,state FROM simulation_runs WHERE id=:run_id FOR UPDATE"),
            {"run_id": run_id},
        ).first()
        if locked_run is None:
            raise LeaseError(409, "lease_expired", "Lease is expired or stale")
        row = connection.execute(
            text("""
                SELECT run_id,lease_id,lease_generation,simulator_instance_id,
                       lease_expires_at,acknowledged_at,revoked_at
                FROM private.simulator_leases WHERE run_id=:run_id
                FOR UPDATE
            """),
            {"run_id": run_id},
        ).first()
        if not row or row.lease_id != lease_id or row.revoked_at is not None:
            raise LeaseError(409, "lease_expired", "Lease is expired or stale")
        if row.acknowledged_at is not None:
            if row.simulator_instance_id == instance_id and row.lease_generation == generation:
                return {
                    "run_id": row.run_id,
                    "lease_id": row.lease_id,
                    "lease_generation": row.lease_generation,
                    "state": "running",
                    "acknowledged_at": row.acknowledged_at,
                }
            raise LeaseError(409, "ack_conflict", "Lease was acknowledged with different ownership")
        if row.simulator_instance_id != instance_id or row.lease_generation != generation:
            raise LeaseError(403, "lease_owner_mismatch", "Lease owner does not match")
        now: datetime = connection.execute(text("SELECT now()" )).scalar_one()
        if row.lease_expires_at <= now:
            raise LeaseError(409, "lease_expired", "Lease is expired or stale")
        acknowledged_at = connection.execute(
            text("""
                UPDATE private.simulator_leases SET acknowledged_at=now(),holder_last_seen_at=now()
                WHERE lease_id=:lease_id RETURNING acknowledged_at
            """), {"lease_id": lease_id}
        ).scalar_one()
        updated = connection.execute(
            text("""
                UPDATE simulation_runs
                SET state='running',desired_state=NULL,health='healthy',failure_code=NULL,
                    started_at=COALESCE(started_at,now()),simulator_version='1.0.0',version=version+1
                WHERE id=:run_id AND state='provisioning' RETURNING id,version
            """), {"run_id": row.run_id}
        ).first()
        if not updated:
            raise LeaseError(409, "ack_conflict", "Run is not awaiting a lease acknowledgement")
        append_audit(
            connection, actor_user_id=instance_id, actor_role="service",
            action="simulation.lease_acknowledged", resource_type="simulation_run",
            resource_id=row.run_id, request_id=f"lease-ack-{row.lease_generation}",
            before_version=locked_run.version, after_version=updated.version,
            details={"lease_generation": row.lease_generation, "simulated": True},
        )
        append_outbox(
            connection, event_type="simulation.running", resource_type="simulation_run",
            resource_id=row.run_id, resource_version=updated.version,
            payload={"run_id": row.run_id, "state": "running", "simulated": True},
        )
        return {
            "run_id": row.run_id,
            "lease_id": row.lease_id,
            "lease_generation": row.lease_generation,
            "state": "running",
            "acknowledged_at": acknowledged_at,
        }


def recover_holder_config(
    engine: Engine,
    run_id: str,
    instance_id: str,
    lease_id: str,
    generation: int,
) -> dict[str, Any]:
    """Return private config only to the current acknowledged, unrevoked holder."""

    with engine.begin() as connection:
        run = connection.execute(
            text("SELECT id,state FROM simulation_runs WHERE id=:run FOR UPDATE"), {"run": run_id}
        ).first()
        if run is None:
            raise LeaseError(409, "holder_not_recoverable", "Simulator holder cannot recover this run")
        row = connection.execute(
            text("""
                SELECT l.lease_id,l.lease_generation,l.simulator_instance_id,l.request_id,
                       l.lease_expires_at,l.acknowledged_at,l.revoked_at,t.private_config_json
                FROM private.simulator_leases l
                JOIN private.simulation_ground_truth t ON t.run_id=l.run_id
                WHERE l.run_id=:run FOR UPDATE OF l,t
            """), {"run": run_id},
        ).first()
        if row is None or row.lease_id != lease_id or row.lease_generation != generation \
                or row.simulator_instance_id != instance_id:
            raise LeaseError(403, "lease_owner_mismatch", "Simulator lease owner does not match")
        if row.acknowledged_at is None:
            raise LeaseError(409, "lease_not_acknowledged", "Simulator lease is not acknowledged")
        if row.revoked_at is not None:
            raise LeaseError(409, "lease_revoked", "Simulator lease is revoked")
        if run.state not in ("running", "paused"):
            raise LeaseError(409, "holder_not_recoverable", "Simulator holder cannot recover this run")
        connection.execute(
            text("UPDATE private.simulator_leases SET holder_last_seen_at=now() WHERE run_id=:run"),
            {"run": run_id},
        )
        return _response(row)
