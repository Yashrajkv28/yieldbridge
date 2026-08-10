"""Fixed-seed, truth-separated evaluation for the fictional Stage 3 simulator.

The public analysis function receives only accepted-event projections. Scenario
labels stay in the outer evaluation loop and are used only after a prediction
has been returned. Results are prototype replay measurements, not industrial
accuracy claims.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
for source in (
    ROOT / "packages" / "contracts" / "src",
    ROOT / "services" / "simulator" / "src",
    ROOT / "apps" / "api" / "src",
):
    sys.path.insert(0, str(source))

from yieldbridge_api.analytics import Hypothesis  # noqa: E402
from yieldbridge_api.analytics_runtime import (  # noqa: E402
    OperationalSnapshot,
    ProcessFact,
    ResultFact,
    TelemetryFact,
    analyze_operational_snapshot,
)
from yieldbridge_simulator.engine import build_run_events  # noqa: E402


SEEDS = (17, 101, 809, 2026, 4096, 65537, 100003, 999983, 20260805, 4294967295)
SCENARIOS: tuple[tuple[str, Hypothesis | None, dict[str, Any]], ...] = (
    ("normal", None, {"type": "normal"}),
    (
        "pkg_alignment_drift",
        Hypothesis.PKG_ALIGNMENT_DRIFT,
        {
            "type": "pkg_alignment_drift",
            "start_global_ordinal": 40,
            "ramp_devices": 60,
            "max_addition_um": 32,
        },
    ),
    (
        "handler_site3_contact_degradation",
        Hypothesis.HANDLER_CONTACT_DEGRADATION,
        {
            "type": "handler_site3_contact_degradation",
            "site_id": 3,
            "first_site_exposure_index": 11,
            "ramp_site_exposures": 40,
            "max_addition_mohm": 220,
        },
    ),
    (
        "handler_thermal_instability",
        Hypothesis.HANDLER_THERMAL_INSTABILITY,
        {
            "type": "handler_thermal_instability",
            "start_global_ordinal": 40,
            "amplitude_c": 14,
            "period_devices": 8,
        },
    ),
)


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def public_snapshot(event_payloads: tuple[bytes, ...], run_id: str) -> OperationalSnapshot:
    """Project only public accepted-event fields; no scenario argument exists."""

    telemetry: list[TelemetryFact] = []
    results: list[ResultFact] = []
    process: list[ProcessFact] = []
    timestamps: list[datetime] = []
    for encoded in event_payloads:
        event = json.loads(encoded)
        event_time = _timestamp(event["timestamp"])
        timestamps.append(event_time)
        payload = event["payload"]
        if event["event_type"] == "device.transition":
            process.append(
                ProcessFact(
                    event["event_id"],
                    event["device_id"],
                    event["station_id"],
                    payload["transition"],
                    event_time,
                )
            )
        elif event["event_type"] == "telemetry.measurement":
            for name, value in sorted(payload["measurements"].items()):
                units = {
                    "alignment_error_um": "um",
                    "die_visual_score": "score_0_100",
                    "socket_contact_resistance_mohm": "mohm",
                    "chamber_temperature_c": "degC",
                }
                # Analytics consumes its registered subset while persistence
                # retains all other public measurements in the live system.
                if name not in units:
                    continue
                telemetry.append(
                    TelemetryFact(
                        event_id=event["event_id"],
                        device_id=event["device_id"],
                        lot_id=event["lot_id"],
                        site_id=payload["site_id"],
                        station_id=event["station_id"],
                        measurement_name=name,
                        value=float(value),
                        unit=units[name],
                        timestamp=event_time,
                    )
                )
        elif event["event_type"] == "test.result":
            results.append(
                ResultFact(
                    event_id=event["event_id"],
                    device_id=event["device_id"],
                    lot_id=event["lot_id"],
                    site_id=payload["site_id"],
                    timestamp=event_time,
                    result=payload["result"],
                    failure_codes=tuple(payload["failure_codes"]),
                    measurements=tuple(
                        sorted((name, float(value)) for name, value in payload["measurements"].items())
                    ),
                )
            )
    return OperationalSnapshot(
        run_id=run_id,
        expected_device_count=len(results),
        telemetry=tuple(telemetry),
        results=tuple(results),
        process_events=tuple(process),
        accepted_event_count=len(event_payloads),
        sequence_continuity=1.0,
        run_started_at=min(timestamps),
        run_completed_at=max(timestamps),
    )


def public_prediction(
    snapshot: OperationalSnapshot,
) -> tuple[str | None, tuple[str, ...], int, list[tuple[str, float]]]:
    """Return a deterministic public-only prediction and signal/incident counts."""

    analysis = analyze_operational_snapshot(snapshot)
    concrete = [
        candidate
        for incident in analysis.incidents
        for candidate in incident.candidates
        if candidate.hypothesis is not Hypothesis.INSUFFICIENT_EVIDENCE
    ]
    ranked = sorted(
        concrete,
        key=lambda item: (-item.score, item.hypothesis.value),
    )
    prediction = ranked[0].hypothesis.value if ranked else None
    return (
        prediction,
        tuple(
            f"{signal.signal_type}:{signal.observed_value:.6f}:{signal.threshold_value:.6f}:{signal.sample_size}"
            for signal in sorted(analysis.signals, key=lambda item: item.signal_id)
        ),
        len(analysis.incidents),
        [(item.hypothesis.value, item.score) for item in ranked[:5]],
    )


def main() -> None:
    rows: list[dict[str, Any]] = []
    for scenario_index, (scenario, expected, fault) in enumerate(SCENARIOS):
        for seed_index, seed in enumerate(SEEDS):
            token = f"EVA{scenario_index}{seed_index:04d}"
            run_id = f"run_{token}"
            config = {
                "run_id": run_id,
                "seed": seed,
                "exact_scenario": scenario,
                "formula_id": "causal-model-v1",
                "station_baselines_version": "station-baselines-v1",
                "devices_per_lot": 100,
                "lot_count": 2,
                "speed_multiplier": 100,
                "fault": fault,
            }
            planned = build_run_events(config, "evaluation-v1", "local-evaluation-only-secret")
            snapshot = public_snapshot(tuple(item.payload for item in planned), run_id)
            prediction, signal_types, incident_count, candidate_ranking = public_prediction(snapshot)
            expected_value = expected.value if expected is not None else None
            rows.append(
                {
                    "scenario": scenario,
                    "seed": seed,
                    "expected": expected_value,
                    "prediction": prediction,
                    "matched": prediction == expected_value,
                    "signal_count": len(signal_types),
                    "signal_details": signal_types,
                    "incident_count": incident_count,
                    "candidate_ranking": candidate_ranking,
                }
            )

    per_scenario: dict[str, dict[str, Any]] = {}
    for scenario, _, _ in SCENARIOS:
        selected = [row for row in rows if row["scenario"] == scenario]
        per_scenario[scenario] = {
            "cases": len(selected),
            "matched": sum(row["matched"] for row in selected),
            "predictions": dict(sorted(Counter(row["prediction"] or "NONE" for row in selected).items())),
            "signal_count_range": [
                min(row["signal_count"] for row in selected),
                max(row["signal_count"] for row in selected),
            ],
            "incident_count_range": [
                min(row["incident_count"] for row in selected),
                max(row["incident_count"] for row in selected),
            ],
        }
    output = {
        "evaluation_version": "stage3-fixed-seeds-v1",
        "simulated": True,
        "industrial_accuracy_claim": False,
        "devices_per_case": 200,
        "seeds": list(SEEDS),
        "case_count": len(rows),
        "matched_count": sum(row["matched"] for row in rows),
        "normal_false_positive_count": sum(
            row["prediction"] is not None for row in rows if row["scenario"] == "normal"
        ),
        "per_scenario": per_scenario,
        "mismatches": [row for row in rows if not row["matched"]],
    }
    print(json.dumps(output, indent=2, sort_keys=True))
    if output["matched_count"] != output["case_count"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
