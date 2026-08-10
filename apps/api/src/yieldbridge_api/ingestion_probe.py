"""Executable local integration probe for signed ingestion edge cases."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import rfc8785
from sqlalchemy import text

from yieldbridge_api.config import get_settings
from yieldbridge_api.database import create_public_engine
from yieldbridge_api.ingestion import EventIngestor
from yieldbridge_contracts import sign_event

TOKEN = uuid4().hex[:8].upper()
RUN_ID = f"run_{TOKEN}"
LOT_ID = f"LOT-{TOKEN}-0001"
DEVICE_ID = f"DEV-{TOKEN}-0001-0001"
EVENT_PREFIX = f"evt_{TOKEN}"
TOPIC = "yieldbridge/v1/SIM-FAB-01/device/transition"


def cleanup(engine: Any) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM data_quality_warnings WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM process_events WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM telemetry WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM test_results WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM accepted_events WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM stream_offsets WHERE run_id=:run"), {"run": RUN_ID})
        # Quarantine is intentionally append-only for the application role. Each probe
        # uses unique identifiers, so its redacted rejection evidence can remain visible
        # to an auditor without granting destructive cleanup privileges.
        connection.execute(text("DELETE FROM devices WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM lots WHERE run_id=:run"), {"run": RUN_ID})
        connection.execute(text("DELETE FROM simulation_runs WHERE id=:run"), {"run": RUN_ID})


def provision(engine: Any) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO simulation_runs
                  (id,run_token,factory_id,seed,mode,state,health,speed_multiplier,devices_per_lot,lot_count,version)
                VALUES (:run,:token,'SIM-FAB-01',9,'normal','running','healthy',1,1,1,1)
            """), {"run": RUN_ID, "token": TOKEN},
        )
        connection.execute(
            text("""
                INSERT INTO lots(id,run_id,product_id,ordinal,status,planned_device_count)
                VALUES (:lot,:run,'PROD-SIM-POWER-01',1,'created',1)
            """), {"lot": LOT_ID, "run": RUN_ID},
        )
        connection.execute(
            text("""
                INSERT INTO devices(id,run_id,lot_id,ordinal,status)
                VALUES (:device,:run,:lot,1,'created')
            """), {"device": DEVICE_ID, "run": RUN_ID, "lot": LOT_ID},
        )


def event(event_id: str, sequence: int, secret: str, cycle_index: int = 1) -> dict[str, Any]:
    result: dict[str, Any] = {
        "event_id": event_id,
        "event_type": "device.transition",
        "schema_version": "1.0",
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "factory_id": "SIM-FAB-01",
        "station_id": "PKG-01",
        "simulation_run_id": RUN_ID,
        "lot_id": LOT_ID,
        "device_id": DEVICE_ID,
        "sequence_number": sequence,
        "payload": {"transition": "enter", "route_step": 1, "outcome": None, "site_id": None,
                    "cycle_index": cycle_index},
        "simulated": True,
        "key_id": "local-v1",
    }
    result["signature"] = sign_event(result, secret)
    return result


def raw(value: dict[str, Any]) -> bytes:
    return rfc8785.dumps(value)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    settings = get_settings()
    secret = settings.mqtt_hmac_secret.get_secret_value()
    engine = create_public_engine(settings)
    ingestor = EventIngestor(engine, settings.mqtt_hmac_key_id, secret)
    results: dict[str, int | str] = {}
    try:
        cleanup(engine)
        provision(engine)
        fixture = event(f"{EVENT_PREFIX}_1", 1, secret)
        accepted = ingestor.ingest(TOPIC, raw(fixture))
        duplicate = ingestor.ingest(TOPIC, raw(fixture))
        require(accepted.outcome == "accepted", "valid signed fixture was not accepted")
        require(duplicate.outcome == "duplicate_accepted", "exact duplicate was not idempotent")

        conflict = event(f"{EVENT_PREFIX}_1", 1, secret, cycle_index=2)
        conflict_result = ingestor.ingest(TOPIC, raw(conflict))
        require(conflict_result.reason_code == "event_id_content_conflict", "event ID conflict not quarantined")

        regression = event(f"{EVENT_PREFIX}_2", 1, secret)
        regression_result = ingestor.ingest(TOPIC, raw(regression))
        require(regression_result.reason_code == "sequence_regression", "sequence regression not quarantined")

        invalid_hmac = event(f"{EVENT_PREFIX}_3", 2, secret)
        invalid_hmac["signature"] = "A" * 43
        hmac_result = ingestor.ingest(TOPIC, raw(invalid_hmac))
        require(hmac_result.reason_code == "invalid_hmac", "invalid HMAC not quarantined")

        mismatch = event(f"{EVENT_PREFIX}_4", 2, secret)
        mismatch_result = ingestor.ingest("yieldbridge/v1/SIM-FAB-01/TST-01/telemetry", raw(mismatch))
        require(mismatch_result.reason_code == "topic_envelope_mismatch", "topic mismatch not quarantined")

        unsafe_raw = ("{\"event_id\":\"" + EVENT_PREFIX + "_5\",\"simulation_run_id\":\"" + RUN_ID
                      + "\",\"sequence_number\":9007199254740992}").encode()
        unsafe_sha256 = hashlib.sha256(unsafe_raw).hexdigest()
        unsafe_result = ingestor.ingest(TOPIC, unsafe_raw)
        require(unsafe_result.reason_code == "integer_not_jcs_safe", "unsafe integer not quarantined")

        with engine.connect() as connection:
            counts = connection.execute(
                text("""
                    SELECT
                      (SELECT count(*) FROM accepted_events WHERE run_id=:run) AS accepted,
                      (SELECT count(*) FROM process_events WHERE run_id=:run) AS process,
                      (SELECT count(*) FROM quarantined_events
                       WHERE run_id_if_parseable=:run OR event_id_if_parseable LIKE :event_prefix
                          OR raw_sha256=:unsafe_sha256) AS quarantined
                """), {"run": RUN_ID, "event_prefix": f"{EVENT_PREFIX}%", "unsafe_sha256": unsafe_sha256},
            ).one()
        require((counts.accepted, counts.process, counts.quarantined) == (1, 1, 5),
                f"unexpected integration counts {(counts.accepted, counts.process, counts.quarantined)}")
        results = {
            "accepted_count": counts.accepted,
            "domain_process_count": counts.process,
            "duplicate_outcome": duplicate.outcome,
            "quarantine_count": counts.quarantined,
            "event_id_conflict_status": conflict_result.reason_code,
            "sequence_regression_status": regression_result.reason_code,
            "invalid_hmac_status": hmac_result.reason_code,
            "topic_mismatch_status": mismatch_result.reason_code,
            "unsafe_integer_status": unsafe_result.reason_code,
            "quarantine_retention": "append_only_for_audit",
        }
    finally:
        cleanup(engine)
        engine.dispose()
    print(json.dumps(results, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
