from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlalchemy.engine import Engine

DEMO_RUN_ID = "run_STG2DEM0"
DEMO_RUN_TOKEN = "STG2DEM0"
DEMO_LOT_ID = "LOT-STG2DEM0-0001"
DEMO_DEVICE_ID = "DEV-STG2DEM0-0001-0001"

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SCENARIOS = (
    "pkg_alignment_drift",
    "handler_site3_contact_degradation",
    "handler_thermal_instability",
)
ExactScenario = Literal[
    "normal",
    "pkg_alignment_drift",
    "handler_site3_contact_degradation",
    "handler_thermal_instability",
]


class ProvisioningError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ProvisionedRun:
    run_id: str
    run_token: str


def select_blinded_scenario(seed: int, secret: str) -> ExactScenario:
    """Frozen HMAC selector. The secret is never persisted or logged."""

    if not 0 <= seed <= 4_294_967_295:
        raise ValueError("seed must be an unsigned 32-bit integer")
    if not secret:
        raise ValueError("a versioned blinding secret is required")
    message = f"yb-scenario-v1|{seed}".encode("ascii")
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return SCENARIOS[int.from_bytes(digest, "big") % 3]  # type: ignore[return-value]


def _fault_for(scenario: ExactScenario) -> dict[str, object]:
    if scenario == "normal":
        return {"type": "normal"}
    if scenario == "pkg_alignment_drift":
        return {"type": scenario, "start_global_ordinal": 40, "ramp_devices": 60, "max_addition_um": 32}
    if scenario == "handler_site3_contact_degradation":
        return {
            "type": scenario, "site_id": 3, "first_site_exposure_index": 11,
            "ramp_site_exposures": 40, "max_addition_mohm": 220,
        }
    return {"type": scenario, "start_global_ordinal": 40, "amplitude_c": 14, "period_devices": 8}


def _truth_provenance(scenario: ExactScenario, total_devices: int) -> dict[str, object]:
    if scenario == "normal":
        return {
            "true_hypothesis": None, "fault_start_ordinal": None, "fault_end_ordinal": None,
            "affected_station_id": None, "affected_site_id": None,
            "expected_measurements": [], "segmentation": {"kind": "none"},
        }
    if scenario == "pkg_alignment_drift":
        return {
            "true_hypothesis": "PKG_ALIGNMENT_DRIFT", "fault_start_ordinal": 40,
            "fault_end_ordinal": total_devices, "affected_station_id": "PKG-01", "affected_site_id": None,
            "expected_measurements": ["alignment_error_um", "die_visual_score", "leakage_current_ua",
                                      "breakdown_voltage_v", "thermal_resistance_c_per_w"],
            "segmentation": {"kind": "late_device_cohort", "across_sites": True, "across_lots": True},
        }
    if scenario == "handler_site3_contact_degradation":
        return {
            "true_hypothesis": "HANDLER_CONTACT_DEGRADATION", "fault_start_ordinal": 43,
            "fault_end_ordinal": total_devices, "affected_station_id": "TST-01", "affected_site_id": 3,
            "expected_measurements": ["socket_contact_resistance_mohm", "on_resistance_mohm",
                                      "forward_voltage_v", "leakage_current_ua"],
            "segmentation": {"kind": "handler_site", "site_id": 3, "across_lots": True},
        }
    return {
        "true_hypothesis": "HANDLER_THERMAL_INSTABILITY", "fault_start_ordinal": 40,
        "fault_end_ordinal": total_devices, "affected_station_id": "TST-01", "affected_site_id": None,
        "expected_measurements": ["chamber_temperature_c", "thermal_resistance_c_per_w",
                                  "leakage_current_ua", "forward_voltage_v", "test_duration_ms"],
        "segmentation": {"kind": "time_window", "across_sites": True, "across_lots": True},
    }


def _audit_hash(previous: str | None, payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256((previous or "").encode("ascii") + encoded).hexdigest()


def creation_audit_details(mode: str, evaluation_override_used: bool) -> dict[str, object]:
    return {"mode": mode, "evaluation_override_used": evaluation_override_used, "simulated": True}


def provision_simulation_run(
    engine: Engine,
    *,
    mode: Literal["normal", "blinded_fault"],
    seed: int,
    speed_multiplier: float,
    devices_per_lot: int,
    lot_count: int,
    blinding_secret: str,
    blinding_secret_version_id: str,
    actor_user_id: str,
    actor_role: str,
    request_id: str,
    evaluation_mode: bool = False,
    exact_scenario_override: ExactScenario | None = None,
) -> ProvisionedRun:
    """Create public run, device identities and private truth in one truth-role transaction."""

    if mode not in ("normal", "blinded_fault"):
        raise ValueError("unsupported mode")
    if not 0 <= seed <= 4_294_967_295:
        raise ValueError("seed out of range")
    if not 0.1 <= speed_multiplier <= 100:
        raise ValueError("speed multiplier out of range")
    if not 1 <= devices_per_lot <= 200 or not 1 <= lot_count <= 20:
        raise ValueError("lot scale out of range")
    if exact_scenario_override is not None and not evaluation_mode:
        raise ValueError("private scenario override requires evaluation mode")
    if exact_scenario_override is not None and exact_scenario_override not in ("normal", *SCENARIOS):
        raise ValueError("unsupported exact scenario override")

    exact_scenario: ExactScenario = (
        exact_scenario_override
        if exact_scenario_override is not None
        else ("normal" if mode == "normal" else select_blinded_scenario(seed, blinding_secret))
    )
    if mode == "normal" and exact_scenario != "normal":
        raise ValueError("normal public mode requires normal private truth")
    if mode == "blinded_fault" and exact_scenario == "normal":
        raise ValueError("blinded fault mode requires a fault scenario")

    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('SIM-FAB-01-active-run'))"))
        active = connection.execute(
            text("SELECT id FROM simulation_runs WHERE factory_id='SIM-FAB-01' AND state IN ('provisioning','running','paused') LIMIT 1")
        ).scalar_one_or_none()
        if active is not None:
            raise ProvisioningError(409, "run_active", "A simulated run is already active")

        run_token = ""
        for _ in range(32):
            candidate = "".join(secrets.choice(CROCKFORD) for _ in range(8))
            exists = connection.execute(
                text("SELECT 1 FROM simulation_runs WHERE run_token=:token"), {"token": candidate}
            ).scalar_one_or_none()
            if exists is None:
                run_token = candidate
                break
        if not run_token:
            raise ProvisioningError(503, "provisioning_failed", "Unable to allocate a run identifier")
        run_id = f"run_{run_token}"
        connection.execute(
            text("""
                INSERT INTO simulation_runs
                  (id,run_token,factory_id,seed,mode,state,desired_state,health,speed_multiplier,
                   devices_per_lot,lot_count,version,last_issued_command_version,
                   last_applied_command_version,blinded_fault_active)
                VALUES (:id,:token,'SIM-FAB-01',:seed,:mode,'provisioning',NULL,'healthy',:speed,
                        :devices,:lots,1,0,0,false)
            """),
            {"id": run_id, "token": run_token, "seed": seed, "mode": mode,
             "speed": speed_multiplier, "devices": devices_per_lot, "lots": lot_count},
        )

        for lot_ordinal in range(1, lot_count + 1):
            lot_id = f"LOT-{run_token}-{lot_ordinal:04d}"
            connection.execute(
                text("""
                    INSERT INTO lots(id,run_id,product_id,ordinal,status,planned_device_count)
                    VALUES (:id,:run,'PROD-SIM-POWER-01',:ordinal,'created',:count)
                """),
                {"id": lot_id, "run": run_id, "ordinal": lot_ordinal, "count": devices_per_lot},
            )
            connection.execute(
                text("""
                    INSERT INTO devices(id,run_id,lot_id,ordinal,status)
                    SELECT 'DEV-' || :token || '-' || lpad(CAST(:lot AS text),4,'0') || '-' || lpad(n::text,4,'0'),
                           :run,:lot_id,n,'created'
                    FROM generate_series(1,:count) AS n
                """),
                {"token": run_token, "lot": lot_ordinal, "run": run_id,
                 "lot_id": lot_id, "count": devices_per_lot},
            )

        private_config = {
            "run_id": run_id,
            "seed": seed,
            "exact_scenario": exact_scenario,
            "formula_id": "causal-model-v1",
            "station_baselines_version": "station-baselines-v1",
            "devices_per_lot": devices_per_lot,
            "lot_count": lot_count,
            "speed_multiplier": speed_multiplier,
            "fault": _fault_for(exact_scenario),
        }
        provenance = _truth_provenance(exact_scenario, devices_per_lot * lot_count)
        connection.execute(
            text("""
                INSERT INTO private.simulation_ground_truth
                  (run_id,truth_version,exact_scenario,true_hypothesis,formula_id,private_config_json,
                   blinding_secret_version,fault_start_ordinal,fault_end_ordinal,affected_station_id,
                   affected_site_id,expected_measurements_json,segmentation_parameters_json)
                VALUES (:run,'truth-v1',:scenario,:hypothesis,'causal-model-v1',CAST(:config AS jsonb),
                        :secret_version,:start,:end,:station,:site,CAST(:measurements AS jsonb),
                        CAST(:segmentation AS jsonb))
            """),
            {"run": run_id, "scenario": exact_scenario,
             "config": json.dumps(private_config, separators=(",", ":")),
             "secret_version": blinding_secret_version_id if mode == "blinded_fault" else None,
             "hypothesis": provenance["true_hypothesis"], "start": provenance["fault_start_ordinal"],
             "end": provenance["fault_end_ordinal"], "station": provenance["affected_station_id"],
             "site": provenance["affected_site_id"],
             "measurements": json.dumps(provenance["expected_measurements"], separators=(",", ":")),
             "segmentation": json.dumps(provenance["segmentation"], separators=(",", ":"))},
        )

        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('yieldbridge-audit-chain'))"))
        previous_hash = connection.execute(
            text("SELECT entry_hash FROM audit_logs ORDER BY occurred_at DESC,id DESC LIMIT 1")
        ).scalar_one_or_none()
        audit_id = f"aud_{uuid.uuid4().hex}"
        audit_details = creation_audit_details(mode, exact_scenario_override is not None)
        audit_payload: dict[str, object] = {
            "id": audit_id, "actor_user_id": actor_user_id, "actor_role": actor_role,
            "action": "simulation.created", "resource_type": "simulation_run",
            "resource_id": run_id, "request_id": request_id, "before_version": None,
            "after_version": 1, "details": audit_details,
        }
        connection.execute(
            text("""
                INSERT INTO audit_logs
                  (id,actor_user_id,actor_role,action,resource_type,resource_id,request_id,
                   before_version,after_version,details_json,previous_hash,entry_hash)
                VALUES (:id,:actor,:role,'simulation.created','simulation_run',:run,:request,
                        NULL,1,CAST(:details AS jsonb),:previous,:hash)
            """),
            {"id": audit_id, "actor": actor_user_id, "role": actor_role, "run": run_id,
             "request": request_id, "details": json.dumps(audit_details),
             "previous": previous_hash, "hash": _audit_hash(previous_hash, audit_payload)},
        )
        return ProvisionedRun(run_id=run_id, run_token=run_token)


def provision_stage2_demo(engine: Engine) -> bool:
    """Atomically provision the one normal Stage 2 run and its private truth."""

    private_config = """{
      "run_id":"run_STG2DEM0","seed":20260805,"exact_scenario":"normal",
      "formula_id":"causal-model-v1","station_baselines_version":"station-baselines-v1",
      "devices_per_lot":1,"lot_count":1,"speed_multiplier":100,"fault":{"type":"normal"}
    }"""
    with engine.begin() as connection:
        existing = connection.execute(
            text("SELECT id FROM simulation_runs WHERE id=:run_id"), {"run_id": DEMO_RUN_ID}
        ).scalar_one_or_none()
        if existing:
            return False
        connection.execute(
            text("""
                INSERT INTO simulation_runs
                  (id,run_token,factory_id,seed,mode,state,health,speed_multiplier,
                   devices_per_lot,lot_count,version)
                VALUES (:id,:token,'SIM-FAB-01',20260805,'normal','provisioning','healthy',100,1,1,1)
            """),
            {"id": DEMO_RUN_ID, "token": DEMO_RUN_TOKEN},
        )
        connection.execute(
            text("""
                INSERT INTO lots(id,run_id,product_id,ordinal,status,planned_device_count)
                VALUES (:id,:run_id,'PROD-SIM-POWER-01',1,'created',1)
            """),
            {"id": DEMO_LOT_ID, "run_id": DEMO_RUN_ID},
        )
        connection.execute(
            text("""
                INSERT INTO devices(id,run_id,lot_id,ordinal,status)
                VALUES (:id,:run_id,:lot_id,1,'created')
            """),
            {"id": DEMO_DEVICE_ID, "run_id": DEMO_RUN_ID, "lot_id": DEMO_LOT_ID},
        )
        connection.execute(
            text("""
                INSERT INTO private.simulation_ground_truth
                  (run_id,truth_version,exact_scenario,formula_id,private_config_json)
                VALUES (:run_id,'truth-v1','normal','causal-model-v1',CAST(:config AS jsonb))
            """),
            {"run_id": DEMO_RUN_ID, "config": private_config},
        )
    return True
