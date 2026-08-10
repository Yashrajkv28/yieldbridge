"""Executable local integration probe for the private simulator lease protocol.

This module is not imported by the API and exposes no route. It is run inside
the API container by scripts/verify-lease-protocol.ps1 so secrets and private
configuration never cross the Docker-private boundary or appear in output.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy import text

from yieldbridge_api.config import get_settings
from yieldbridge_api.database import create_truth_engine

BASE_URL = "http://127.0.0.1:8000/internal/v1/simulator"
FIXTURE_RUNS = ("run_1EASE001", "run_1EASE002")


def post(path: str, body: dict[str, Any], token: str | None) -> tuple[int, dict[str, Any] | None]:
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(body, separators=(",", ":")).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, None if response.status == 204 else json.load(response)
    except urllib.error.HTTPError as error:
        try:
            payload = json.load(error)
        except ValueError:
            payload = None
        return error.code, payload


def cleanup(engine: Any) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM private.simulator_leases WHERE run_id IN (:a,:b)"),
            {"a": FIXTURE_RUNS[0], "b": FIXTURE_RUNS[1]},
        )
        connection.execute(
            text("DELETE FROM private.simulation_ground_truth WHERE run_id IN (:a,:b)"),
            {"a": FIXTURE_RUNS[0], "b": FIXTURE_RUNS[1]},
        )
        connection.execute(
            text("DELETE FROM simulation_runs WHERE id IN (:a,:b)"),
            {"a": FIXTURE_RUNS[0], "b": FIXTURE_RUNS[1]},
        )


def provision_fixture(engine: Any, run_id: str) -> None:
    token = run_id.removeprefix("run_")
    config = {
        "run_id": run_id,
        "seed": 7,
        "exact_scenario": "normal",
        "formula_id": "causal-model-v1",
        "station_baselines_version": "station-baselines-v1",
        "devices_per_lot": 1,
        "lot_count": 1,
        "speed_multiplier": 1,
        "fault": {"type": "normal"},
    }
    with engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO simulation_runs
                  (id,run_token,factory_id,seed,mode,state,health,speed_multiplier,devices_per_lot,lot_count,version)
                VALUES (:id,:token,'SIM-FAB-01',7,'normal','provisioning','healthy',1,1,1,1)
            """),
            {"id": run_id, "token": token},
        )
        connection.execute(
            text("""
                INSERT INTO private.simulation_ground_truth
                  (run_id,truth_version,exact_scenario,formula_id,private_config_json)
                VALUES (:id,'truth-v1','normal','causal-model-v1',CAST(:config AS jsonb))
            """),
            {"id": run_id, "config": json.dumps(config, separators=(",", ":"))},
        )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    settings = get_settings()
    token = settings.simulator_service_token.get_secret_value()
    engine = create_truth_engine(settings)
    results: dict[str, int | bool] = {}
    try:
        cleanup(engine)
        request_body = {"simulator_instance_id": "simulator-probe-a", "request_id": "request-auth-probe"}
        missing, _ = post("/claims/next", request_body, None)
        wrong, _ = post("/claims/next", request_body, "wrong-service-token")
        require(missing == wrong == 401, "service authentication did not fail closed")
        results["unauthorized_status"] = 401

        provision_fixture(engine, FIXTURE_RUNS[0])
        bodies = (
            {"simulator_instance_id": "simulator-probe-a", "request_id": "request-concurrent-a"},
            {"simulator_instance_id": "simulator-probe-b", "request_id": "request-concurrent-b"},
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda body: post("/claims/next", body, token), bodies))
        statuses = sorted(status for status, _ in responses)
        require(statuses == [200, 204], f"concurrent claim statuses were {statuses}")
        winner_index = next(index for index, response in enumerate(responses) if response[0] == 200)
        lease = responses[winner_index][1]
        require(lease is not None, "winning lease body missing")
        repeat_status, repeat = post("/claims/next", bodies[winner_index], token)
        require(repeat_status == 200 and repeat == lease, "same request lease retry was not idempotent")
        wrong_owner_status, _ = post(
            f"/claims/{lease['lease_id']}/ack",
            {"simulator_instance_id": "simulator-wrong-owner", "lease_generation": lease["lease_generation"]},
            token,
        )
        require(wrong_owner_status == 403, "wrong lease owner was not rejected")
        ack_body = {
            "simulator_instance_id": lease["simulator_instance_id"],
            "lease_generation": lease["lease_generation"],
        }
        ack_status, ack = post(f"/claims/{lease['lease_id']}/ack", ack_body, token)
        retry_status, retry_ack = post(f"/claims/{lease['lease_id']}/ack", ack_body, token)
        require(ack_status == retry_status == 200 and ack == retry_ack, "lease ACK retry was not idempotent")
        conflict_status, _ = post(
            f"/claims/{lease['lease_id']}/ack",
            {"simulator_instance_id": "simulator-probe-conflict", "lease_generation": lease["lease_generation"]},
            token,
        )
        require(conflict_status == 409, "conflicting ACK was not rejected")
        results["concurrent_claim_winners"] = 1
        results["idempotent_claim"] = True
        results["wrong_owner_status"] = 403
        results["idempotent_ack"] = True
        results["ack_conflict_status"] = 409

        with engine.begin() as connection:
            connection.execute(
                text("UPDATE simulation_runs SET state='completed',completed_at=now() WHERE id=:id"),
                {"id": FIXTURE_RUNS[0]},
            )
        provision_fixture(engine, FIXTURE_RUNS[1])
        expiry_request = {"simulator_instance_id": "simulator-expiry-a", "request_id": "request-expiry-a"}
        first_status, first = post("/claims/next", expiry_request, token)
        require(first_status == 200 and first is not None, "expiry fixture lease was not issued")
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE private.simulator_leases SET lease_expires_at=now()-interval '1 second' WHERE lease_id=:id"),
                {"id": first["lease_id"]},
            )
        expired_status, _ = post(
            f"/claims/{first['lease_id']}/ack",
            {"simulator_instance_id": first["simulator_instance_id"], "lease_generation": first["lease_generation"]},
            token,
        )
        require(expired_status == 409, "expired first ACK was not rejected")
        second_status, second = post(
            "/claims/next",
            {"simulator_instance_id": "simulator-expiry-b", "request_id": "request-expiry-b"},
            token,
        )
        require(second_status == 200 and second is not None and second["lease_generation"] == 2,
                "expired lease was not reclaimed at generation 2")
        stale_status, _ = post(
            f"/claims/{first['lease_id']}/ack",
            {"simulator_instance_id": first["simulator_instance_id"], "lease_generation": first["lease_generation"]},
            token,
        )
        require(stale_status == 409, "reclaimed stale lease ACK was not rejected")
        second_ack_status, _ = post(
            f"/claims/{second['lease_id']}/ack",
            {"simulator_instance_id": second["simulator_instance_id"], "lease_generation": second["lease_generation"]},
            token,
        )
        require(second_ack_status == 200, "reclaimed lease ACK failed")
        results["expired_ack_status"] = 409
        results["reclaimed_generation"] = 2
        results["stale_ack_status"] = 409
        results["reclaimed_ack_status"] = 200
    finally:
        cleanup(engine)
        engine.dispose()
    print(json.dumps(results, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
