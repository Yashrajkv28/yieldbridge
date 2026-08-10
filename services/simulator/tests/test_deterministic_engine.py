from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal

import pytest

from yieldbridge_contracts import (
    EventEnvelope,
    MEASUREMENT_REGISTRY,
    StationId,
    topic_matches_event,
    verify_event_signature,
)
from yieldbridge_simulator.deterministic import normal_draw, uniform_draw
from yieldbridge_simulator.engine import (
    FAILURE_CODE_ORDER,
    alignment_fault_addition,
    build_run_events,
    contact_fault_addition,
    derive_failure_codes,
    round_six_half_even,
    simulate_device,
    simulate_run,
    site_for_global_ordinal,
    thermal_fault_addition,
)


SECRET = "yieldbridge-stage3-test-secret"
KEY_ID = "stage3-test-v1"


def private_config(
    scenario: str = "normal",
    *,
    seed: int = 20260805,
    devices_per_lot: int = 8,
    lot_count: int = 1,
    speed_multiplier: float = 1.0,
) -> dict[str, object]:
    faults: dict[str, dict[str, object]] = {
        "normal": {"type": "normal"},
        "pkg_alignment_drift": {
            "type": "pkg_alignment_drift",
            "start_global_ordinal": 40,
            "ramp_devices": 60,
            "max_addition_um": 32,
        },
        "handler_site3_contact_degradation": {
            "type": "handler_site3_contact_degradation",
            "site_id": 3,
            "first_site_exposure_index": 11,
            "ramp_site_exposures": 40,
            "max_addition_mohm": 220,
        },
        "handler_thermal_instability": {
            "type": "handler_thermal_instability",
            "start_global_ordinal": 40,
            "amplitude_c": 14,
            "period_devices": 8,
        },
    }
    return {
        "run_id": "run_STG3TEST",
        "seed": seed,
        "exact_scenario": scenario,
        "formula_id": "causal-model-v1",
        "station_baselines_version": "station-baselines-v1",
        "devices_per_lot": devices_per_lot,
        "lot_count": lot_count,
        "speed_multiplier": speed_multiplier,
        "fault": faults[scenario],
    }


def test_uniform_draw_matches_frozen_sha256_address_formula() -> None:
    address = (7, 2, 201, "leakage_current_ua", 3)
    key = "yb-sim-v1|7|2|201|leakage_current_ua|3"
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    expected = (int.from_bytes(digest[:8], "big") + 0.5) / 2**64

    assert uniform_draw(*address) == expected
    assert 0.0 < expected < 1.0


def test_draws_are_same_address_reproducible_and_address_independent() -> None:
    address = (991, 1, 17, "alignment_error_um", 0)
    assert uniform_draw(*address) == uniform_draw(*address)
    assert normal_draw(*address) == normal_draw(*address)

    variants = {
        normal_draw(992, 1, 17, "alignment_error_um", 0),
        normal_draw(991, 2, 17, "alignment_error_um", 0),
        normal_draw(991, 1, 18, "alignment_error_um", 0),
        normal_draw(991, 1, 17, "die_visual_score", 0),
        normal_draw(991, 1, 17, "alignment_error_um", 1),
    }
    assert len(variants) == 5
    assert normal_draw(*address) not in variants


def test_box_muller_uses_two_nonoverlapping_uniform_indices_per_normal_address() -> None:
    seed, lot, ordinal, channel, normal_index = (42, 3, 401, "formula-check", 2)
    u1 = uniform_draw(seed, lot, ordinal, channel, 4)
    u2 = uniform_draw(seed, lot, ordinal, channel, 5)
    expected = math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)
    assert normal_draw(seed, lot, ordinal, channel, normal_index) == expected


@pytest.mark.parametrize(
    ("ordinal", "expected"),
    [(39, 0.0), (40, 32 / 60), (99, 32.0), (140, 32.0)],
)
def test_alignment_schedule_boundaries(ordinal: int, expected: float) -> None:
    assert alignment_fault_addition(ordinal) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("ordinal", "expected"),
    [(39, 0.0), (40, 0.0), (41, 0.0), (42, 0.0), (43, 5.5), (47, 11.0), (199, 220.0)],
)
def test_site3_contact_schedule_boundaries(ordinal: int, expected: float) -> None:
    assert contact_fault_addition(ordinal, site_for_global_ordinal(ordinal)) == pytest.approx(expected)


def test_contact_schedule_is_zero_for_every_non_site3_device() -> None:
    for ordinal in range(1, 250):
        site = site_for_global_ordinal(ordinal)
        if site != 3:
            assert contact_fault_addition(ordinal, site) == 0.0


@pytest.mark.parametrize(
    ("ordinal", "expected"),
    [(39, 0.0), (40, 14 / math.sqrt(2)), (41, 14.0), (43, 0.0), (45, -14.0), (47, 0.0), (48, 14 / math.sqrt(2))],
)
def test_thermal_schedule_boundaries_and_exact_period(ordinal: int, expected: float) -> None:
    assert thermal_fault_addition(ordinal) == pytest.approx(expected, abs=1e-12)


def test_publication_rounding_is_half_even_at_six_decimal_places() -> None:
    assert round_six_half_even(1.2345665) == 1.234566
    assert round_six_half_even(1.2345675) == 1.234568
    assert round_six_half_even(-1.2345665) == -1.234566


def test_selected_normal_causal_equations_match_the_frozen_formula() -> None:
    config = private_config(seed=1234, devices_per_lot=1)
    device = simulate_device(config, 1, 1)
    z = lambda channel: normal_draw(1234, 1, 1, channel, 0)
    alignment = min(100.0, max(0.0, 3.0 + z("alignment_error_um")))
    pull = min(5.0, max(0.0, 0.62 + 0.04 * z("pull_strength_estimate_n")))
    contact = min(1000.0, max(0.0, 35.0 + 6.0 * z("socket_contact_resistance_mohm")))
    temperature = min(200.0, max(-55.0, 25.0 + 0.8 * z("chamber_temperature_c")))
    a = min(2.0, max(0.0, (alignment - 6.0) / 18.0))
    w = min(2.0, max(0.0, (0.50 - pull) / 0.20))
    c = min(2.0, max(0.0, (contact - 60.0) / 180.0))
    t = min(2.0, max(0.0, abs(temperature - 25.0) / 10.0))
    expected_leakage = min(
        10000.0,
        max(0.0, 8.0 + 48.0 * a + 12.0 * w + 50.0 * c + 28.0 * t + (3.0 + 10.0 * t) * z("leakage_current_ua")),
    )

    assert device.station_measurements[StationId.PKG_01]["alignment_error_um"] == round_six_half_even(alignment)
    assert device.station_measurements[StationId.PKG_02]["pull_strength_estimate_n"] == round_six_half_even(pull)
    assert device.station_measurements[StationId.TST_01]["socket_contact_resistance_mohm"] == round_six_half_even(contact)
    assert device.station_measurements[StationId.TST_01]["chamber_temperature_c"] == round_six_half_even(temperature)
    assert device.station_measurements[StationId.TST_02]["leakage_current_ua"] == round_six_half_even(expected_leakage)


def test_normal_run_values_stay_inside_every_broad_registry_bound() -> None:
    devices = simulate_run(private_config(devices_per_lot=100, lot_count=2))
    for device in devices:
        for station, measurements in device.station_measurements.items():
            registry = MEASUREMENT_REGISTRY[station]
            assert set(measurements) == set(registry)
            for name, value in measurements.items():
                _, minimum, maximum = registry[name]
                assert minimum <= value <= maximum
                assert Decimal(str(value)).as_tuple().exponent >= -6


def test_fault_additions_preserve_noise_and_create_documented_direct_signatures() -> None:
    normal = private_config("normal", devices_per_lot=100, lot_count=2)
    alignment = private_config("pkg_alignment_drift", devices_per_lot=100, lot_count=2)
    contact = private_config("handler_site3_contact_degradation", devices_per_lot=100, lot_count=2)
    thermal = private_config("handler_thermal_instability", devices_per_lot=100, lot_count=2)

    normal_40 = simulate_device(normal, 1, 40)
    alignment_40 = simulate_device(alignment, 1, 40)
    assert (
        alignment_40.station_measurements[StationId.PKG_01]["alignment_error_um"]
        - normal_40.station_measurements[StationId.PKG_01]["alignment_error_um"]
    ) == pytest.approx(round_six_half_even(32 / 60), abs=2e-6)

    normal_43 = simulate_device(normal, 1, 43)
    contact_43 = simulate_device(contact, 1, 43)
    assert contact_43.site_id == 3
    assert (
        contact_43.station_measurements[StationId.TST_01]["socket_contact_resistance_mohm"]
        - normal_43.station_measurements[StationId.TST_01]["socket_contact_resistance_mohm"]
    ) == pytest.approx(5.5, abs=1e-6)

    normal_41 = simulate_device(normal, 1, 41)
    thermal_41 = simulate_device(thermal, 1, 41)
    assert (
        thermal_41.station_measurements[StationId.TST_01]["chamber_temperature_c"]
        - normal_41.station_measurements[StationId.TST_01]["chamber_temperature_c"]
    ) == pytest.approx(14.0, abs=1e-6)


def test_fault_population_trends_match_documented_segmentation() -> None:
    alignment = simulate_run(private_config("pkg_alignment_drift", devices_per_lot=100, lot_count=2))
    early_alignment = [d.station_measurements[StationId.PKG_01]["alignment_error_um"] for d in alignment[:20]]
    late_alignment = [d.station_measurements[StationId.PKG_01]["alignment_error_um"] for d in alignment[-40:]]
    assert sum(late_alignment) / len(late_alignment) > sum(early_alignment) / len(early_alignment) + 20

    contact = simulate_run(private_config("handler_site3_contact_degradation", devices_per_lot=100, lot_count=2))
    late_contact = contact[120:]
    site3 = [d.station_measurements[StationId.TST_01]["socket_contact_resistance_mohm"] for d in late_contact if d.site_id == 3]
    other = [d.station_measurements[StationId.TST_01]["socket_contact_resistance_mohm"] for d in late_contact if d.site_id != 3]
    assert sum(site3) / len(site3) > sum(other) / len(other) + 100

    thermal = simulate_run(private_config("handler_thermal_instability", devices_per_lot=100, lot_count=2))
    early_temp = [d.station_measurements[StationId.TST_01]["chamber_temperature_c"] for d in thermal[:20]]
    late_temp = [d.station_measurements[StationId.TST_01]["chamber_temperature_c"] for d in thermal[-80:]]
    early_mean = sum(early_temp) / len(early_temp)
    late_mean = sum(late_temp) / len(late_temp)
    early_sd = math.sqrt(sum((x - early_mean) ** 2 for x in early_temp) / len(early_temp))
    late_sd = math.sqrt(sum((x - late_mean) ** 2 for x in late_temp) / len(late_temp))
    assert late_sd > early_sd + 7


def test_failure_labels_are_only_measurement_derived_and_in_stable_order() -> None:
    measurements = {
        "breakdown_voltage_v": 559.0,
        "leakage_current_ua": 66.0,
        "on_resistance_mohm": 66.0,
        "forward_voltage_v": 1.37,
        "thermal_resistance_c_per_w": 1.26,
        "test_duration_ms": 760.0,
    }
    assert derive_failure_codes(measurements, 69.0) == FAILURE_CODE_ORDER
    assert "CONTACT_FALSE_REJECT" not in FAILURE_CODE_ORDER

    at_limits = measurements | {
        "breakdown_voltage_v": 560.0,
        "leakage_current_ua": 65.0,
        "on_resistance_mohm": 65.0,
        "forward_voltage_v": 1.36,
        "thermal_resistance_c_per_w": 1.25,
    }
    assert derive_failure_codes(at_limits, 70.0) == ()


def test_two_lots_keep_global_ordinals_and_round_robin_sites_across_boundary() -> None:
    devices = simulate_run(private_config(devices_per_lot=5, lot_count=2))
    assert [(d.lot_ordinal, d.device_ordinal, d.global_device_ordinal, d.site_id) for d in devices] == [
        (1, 1, 1, 1), (1, 2, 2, 2), (1, 3, 3, 3), (1, 4, 4, 4), (1, 5, 5, 1),
        (2, 1, 6, 2), (2, 2, 7, 3), (2, 3, 8, 4), (2, 4, 9, 1), (2, 5, 10, 2),
    ]


def test_event_plan_has_normative_route_order_and_monotonic_station_sequences() -> None:
    plan = build_run_events(private_config(devices_per_lot=5, lot_count=2), KEY_ID, SECRET)
    decoded = [json.loads(event.payload) for event in plan]
    assert len(decoded) == 10 * 12

    by_device: dict[str, list[dict[str, object]]] = defaultdict(list)
    by_station: dict[str, list[int]] = defaultdict(list)
    for planned, event in zip(plan, decoded, strict=True):
        envelope = EventEnvelope.model_validate(event)
        assert topic_matches_event(planned.topic, envelope)
        assert verify_event_signature(event, SECRET)
        by_device[event["device_id"]].append(event)
        by_station[event["station_id"]].append(event["sequence_number"])

    expected_types = [
        "device.transition", "telemetry.measurement", "device.transition",
        "device.transition", "telemetry.measurement", "device.transition",
        "device.transition", "telemetry.measurement", "device.transition",
        "device.transition", "test.result", "device.transition",
    ]
    for events in by_device.values():
        assert [event["event_type"] for event in events] == expected_types
        tst02 = events[-3:]
        assert [event["payload"].get("transition") for event in tst02] == ["enter", None, "exit"]
        timestamps = [event["timestamp"] for event in events]
        assert timestamps == sorted(timestamps)
    for station_sequences in by_station.values():
        assert station_sequences == list(range(1, 31))

    assert decoded[0]["lot_id"] == "LOT-STG3TEST-0001"
    assert decoded[60]["lot_id"] == "LOT-STG3TEST-0002"
    assert decoded[60]["device_id"] == "DEV-STG3TEST-0002-0001"


def test_speed_multiplier_cannot_change_values_order_ids_timestamps_or_signatures() -> None:
    slow = private_config(devices_per_lot=6, lot_count=2, speed_multiplier=0.1)
    fast = deepcopy(slow)
    fast["speed_multiplier"] = 100.0
    assert build_run_events(slow, KEY_ID, SECRET) == build_run_events(fast, KEY_ID, SECRET)


def test_event_stream_never_contains_private_truth_keys_or_attribution_values() -> None:
    config = private_config("pkg_alignment_drift", devices_per_lot=30, lot_count=2)
    plan = build_run_events(config, KEY_ID, SECRET)
    forbidden = (
        "exact_scenario",
        "formula_id",
        "fault",
        "pkg_alignment_drift",
        "PKG_ALIGNMENT_DRIFT",
        "HANDLER_CONTACT_DEGRADATION",
        "HANDLER_THERMAL_INSTABILITY",
        "CONTACT_FALSE_REJECT",
    )
    for planned in plan:
        rendered = planned.payload.decode("utf-8")
        assert all(item not in rendered for item in forbidden)


@pytest.mark.parametrize(
    "scenario",
    [
        "normal",
        "pkg_alignment_drift",
        "handler_site3_contact_degradation",
        "handler_thermal_instability",
    ],
)
def test_every_frozen_scenario_builds_a_valid_derived_result_stream(scenario: str) -> None:
    plan = build_run_events(
        private_config(scenario, devices_per_lot=100, lot_count=2), KEY_ID, SECRET
    )
    assert len(plan) == 200 * 12
    visual_by_device: dict[str, float] = {}
    results: list[dict[str, object]] = []
    for planned in plan:
        event = json.loads(planned.payload)
        if event["station_id"] == "PKG-01" and event["event_type"] == "telemetry.measurement":
            visual_by_device[event["device_id"]] = event["payload"]["measurements"]["die_visual_score"]
        if event["event_type"] == "test.result":
            results.append(event)
    assert len(results) == 200
    for event in results:
        payload = event["payload"]
        expected = derive_failure_codes(
            payload["measurements"], visual_by_device[event["device_id"]]
        )
        assert tuple(payload["failure_codes"]) == expected
        assert payload["result"] == ("fail" if expected else "pass")


def test_different_seed_changes_measurements_but_not_route_structure() -> None:
    first = build_run_events(private_config(seed=1, devices_per_lot=3), KEY_ID, SECRET)
    second = build_run_events(private_config(seed=2, devices_per_lot=3), KEY_ID, SECRET)
    first_decoded = [json.loads(item.payload) for item in first]
    second_decoded = [json.loads(item.payload) for item in second]
    assert [item["event_type"] for item in first_decoded] == [item["event_type"] for item in second_decoded]
    first_telemetry = [item["payload"]["measurements"] for item in first_decoded if item["event_type"] == "telemetry.measurement"]
    second_telemetry = [item["payload"]["measurements"] for item in second_decoded if item["event_type"] == "telemetry.measurement"]
    assert first_telemetry != second_telemetry


@pytest.mark.parametrize(
    "address",
    [
        (-1, 1, 1, "x", 0),
        (0, 0, 1, "x", 0),
        (0, 1, 0, "x", 0),
        (0, 1, 1, "", 0),
        (0, 1, 1, "x", -1),
        (1.5, 1, 1, "x", 0),
        (0, 1.5, 1, "x", 0),
        (0, 1, 1, 7, 0),
        (0, 1, 1, "x", 0.5),
    ],
)
def test_invalid_draw_addresses_fail_closed(address: tuple[object, ...]) -> None:
    with pytest.raises(ValueError):
        uniform_draw(*address)
