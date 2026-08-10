from __future__ import annotations

from pathlib import Path


SCHEMA = (Path(__file__).parents[3] / "infra" / "postgres" / "02-stage3-schema.sql").read_text("utf-8")


def test_stage3_schema_preserves_blinding_and_runtime_command_invariants() -> None:
    assert "simulation_runs_mode_check CHECK (mode IN ('normal','blinded_fault'))" in SCHEMA
    assert "handler_site3_contact_degradation" in SCHEMA
    assert "simulation_commands" in SCHEMA
    assert "simulation_commands_one_pending_per_run" in SCHEMA
    assert "last_applied_command_version" in SCHEMA
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA private FROM yb_app" in SCHEMA


def test_stage3_analytics_schema_has_frozen_provenance_and_version_keys() -> None:
    assert "UNIQUE NULLS NOT DISTINCT" in SCHEMA
    assert "measurement_name text," in SCHEMA
    assert "sample_size integer NOT NULL CHECK (sample_size >= 0)" in SCHEMA
    assert "source_query_json jsonb NOT NULL, detector_config_json jsonb NOT NULL" in SCHEMA
    assert "PRIMARY KEY(incident_id,incident_version,signal_id)" in SCHEMA
    assert "owner_type text NOT NULL CHECK (owner_type IN ('standalone','incident'))" in SCHEMA
    assert "source_role IN ('input_measurement','outcome_measurement','outcome_result','filter_context')" in SCHEMA
    assert "CREATE TABLE correlation_results" in SCHEMA
    assert "CREATE TABLE incident_comparisons" in SCHEMA


def test_private_truth_and_lifecycle_schema_are_structured_and_isolated() -> None:
    for column in (
        "blinding_secret_version", "true_hypothesis", "fault_start_ordinal", "fault_end_ordinal",
        "affected_station_id", "affected_site_id", "expected_measurements_json",
        "segmentation_parameters_json",
    ):
        assert column in SCHEMA
    assert "CREATE TABLE simulation_lifecycle_events" in SCHEMA
    assert "UNIQUE(run_id,state)" in SCHEMA
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA private FROM yb_app" in SCHEMA
