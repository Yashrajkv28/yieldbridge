from __future__ import annotations

from sqlalchemy import JSON, BigInteger, Boolean, Column, DateTime, Float, Integer, MetaData, String, Table

metadata = MetaData()
private_metadata = MetaData(schema="private")

simulation_runs = Table(
    "simulation_runs", metadata,
    Column("id", String, primary_key=True),
    Column("run_token", String, nullable=False, unique=True),
    Column("factory_id", String, nullable=False),
    Column("seed", BigInteger, nullable=False),
    Column("mode", String, nullable=False),
    Column("state", String, nullable=False),
    Column("desired_state", String),
    Column("health", String, nullable=False),
    Column("speed_multiplier", Float, nullable=False),
    Column("devices_per_lot", Integer, nullable=False),
    Column("lot_count", Integer, nullable=False),
    Column("simulator_version", String),
    Column("version", BigInteger, nullable=False),
    Column("last_issued_command_version", BigInteger, nullable=False),
    Column("last_applied_command_version", BigInteger, nullable=False),
    Column("pending_command_id", String),
    Column("failure_code", String),
    Column("blinded_fault_active", Boolean, nullable=False),
    Column("source_run_id", String),
    Column("started_at", DateTime(timezone=True)),
    Column("completed_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
lots = Table(
    "lots", metadata,
    Column("id", String, primary_key=True), Column("run_id", String), Column("product_id", String),
    Column("ordinal", Integer), Column("status", String), Column("planned_device_count", Integer),
    Column("started_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
)
devices = Table(
    "devices", metadata,
    Column("id", String, primary_key=True), Column("run_id", String), Column("lot_id", String),
    Column("ordinal", Integer), Column("status", String), Column("assigned_site_id", Integer),
    Column("created_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
)
accepted_events = Table(
    "accepted_events", metadata,
    Column("event_id", String, primary_key=True), Column("run_id", String), Column("event_type", String),
    Column("station_id", String), Column("lot_id", String), Column("device_id", String), Column("stream_id", String),
    Column("sequence_number", BigInteger), Column("event_timestamp", DateTime(timezone=True)),
    Column("received_at", DateTime(timezone=True)), Column("canonical_sha256", String),
    Column("schema_version", String), Column("key_id", String),
)
process_events = Table(
    "process_events", metadata,
    Column("id", String, primary_key=True), Column("source_event_id", String), Column("run_id", String),
    Column("lot_id", String), Column("device_id", String), Column("station_id", String),
    Column("route_step", Integer), Column("transition", String), Column("outcome", String),
    Column("site_id", Integer), Column("cycle_index", BigInteger), Column("event_timestamp", DateTime(timezone=True)),
)
telemetry = Table(
    "telemetry", metadata,
    Column("id", String, primary_key=True), Column("source_event_id", String), Column("run_id", String),
    Column("station_id", String), Column("lot_id", String), Column("device_id", String), Column("site_id", Integer),
    Column("measurement_name", String), Column("value", Float), Column("unit", String),
    Column("sample_kind", String), Column("event_timestamp", DateTime(timezone=True)), Column("quality", String),
)
test_results = Table(
    "test_results", metadata,
    Column("id", String, primary_key=True), Column("source_event_id", String), Column("run_id", String),
    Column("lot_id", String), Column("device_id", String), Column("site_id", Integer),
    Column("breakdown_voltage_v", Float), Column("leakage_current_ua", Float),
    Column("on_resistance_mohm", Float), Column("forward_voltage_v", Float),
    Column("thermal_resistance_c_per_w", Float), Column("test_duration_ms", Float),
    Column("test_program_version", String), Column("result", String), Column("failure_codes", JSON),
    Column("event_timestamp", DateTime(timezone=True)),
)
quarantined_events = Table(
    "quarantined_events", metadata,
    Column("id", String, primary_key=True), Column("received_at", DateTime(timezone=True)),
    Column("topic", String), Column("raw_sha256", String), Column("event_id_if_parseable", String),
    Column("run_id_if_parseable", String), Column("reason_code", String), Column("redacted_excerpt", String),
    Column("resolution_status", String),
)
simulation_ground_truth = Table(
    "simulation_ground_truth", private_metadata,
    Column("run_id", String, primary_key=True), Column("truth_version", String), Column("exact_scenario", String),
    Column("true_hypothesis", String), Column("formula_id", String), Column("private_config_json", JSON),
    Column("blinding_secret_version", String), Column("fault_start_ordinal", Integer),
    Column("fault_end_ordinal", Integer), Column("affected_station_id", String),
    Column("affected_site_id", Integer), Column("expected_measurements_json", JSON),
    Column("segmentation_parameters_json", JSON), Column("revealed_at", DateTime(timezone=True)),
    Column("revealed_by", String), Column("fault_activated_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True)),
)
simulator_leases = Table(
    "simulator_leases", private_metadata,
    Column("run_id", String, primary_key=True), Column("lease_id", String), Column("lease_generation", Integer),
    Column("simulator_instance_id", String), Column("request_id", String),
    Column("leased_at", DateTime(timezone=True)), Column("lease_expires_at", DateTime(timezone=True)),
    Column("acknowledged_at", DateTime(timezone=True)), Column("revoked_at", DateTime(timezone=True)),
    Column("holder_last_seen_at", DateTime(timezone=True)),
)

simulation_commands = Table(
    "simulation_commands", metadata,
    Column("id", String, primary_key=True), Column("run_id", String),
    Column("command_version", BigInteger), Column("command_type", String),
    Column("desired_state", String), Column("status", String),
    Column("created_at", DateTime(timezone=True)), Column("first_delivered_at", DateTime(timezone=True)),
    Column("delivery_attempts", Integer), Column("ack_deadline", DateTime(timezone=True)),
    Column("acknowledged_at", DateTime(timezone=True)), Column("safe_failure_code", String),
    Column("job_id", String), Column("ack_instance_id", String), Column("ack_lease_id", String),
    Column("ack_lease_generation", Integer), Column("ack_outcome", String),
    Column("observed_state", String), Column("ack_public_run_version", BigInteger),
)
jobs = Table(
    "jobs", metadata,
    Column("id", String, primary_key=True), Column("job_type", String), Column("resource_id", String),
    Column("requester_user_id", String), Column("status", String), Column("command_version", BigInteger),
    Column("created_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
    Column("result_resource_id", String), Column("safe_failure_code", String),
)
analysis_attempts = Table(
    "analysis_attempts", metadata,
    Column("id", String, primary_key=True), Column("incident_id", String),
    Column("incident_version", BigInteger), Column("analysis_mode", String),
    Column("provider", String), Column("provider_model", String),
    Column("prompt_template_version", String), Column("evidence_set_hash", String),
    Column("started_at", DateTime(timezone=True)), Column("completed_at", DateTime(timezone=True)),
    Column("latency_ms", Integer), Column("outbound_attempt_count", Integer),
    Column("token_usage_json", JSON), Column("outcome", String),
    Column("fallback_reason", String), Column("response_hash", String),
)
incident_analyses = Table(
    "incident_analyses", metadata,
    Column("id", String, primary_key=True), Column("attempt_id", String),
    Column("incident_id", String), Column("incident_version", BigInteger),
    Column("evidence_set_hash", String),
    Column("schema_version", String), Column("analysis_mode", String), Column("provider", String),
    Column("provider_model", String), Column("leading_hypothesis", String),
    Column("leading_score", Float), Column("confidence_label", String), Column("claims_json", JSON),
    Column("alternatives_json", JSON), Column("recommended_actions_json", JSON),
    Column("limitation_codes", JSON), Column("verification_status", String),
    Column("verifier_version", String), Column("render_template_version", String),
    Column("rendered_json", JSON), Column("verified_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True)),
)
verification_results = Table(
    "verification_results", metadata,
    Column("id", String, primary_key=True), Column("attempt_id", String), Column("status", String),
    Column("reason_codes", JSON), Column("claim_results_json", JSON),
    Column("verifier_version", String), Column("created_at", DateTime(timezone=True)),
)
recommendations = Table(
    "recommendations", metadata,
    Column("id", String, primary_key=True), Column("analysis_id", String),
    Column("hypothesis", String), Column("action_code", String), Column("label", String),
    Column("evidence_ids", JSON),
    Column("status", String), Column("created_at", DateTime(timezone=True)),
    Column("completed_at", DateTime(timezone=True)),
)
analysis_job_requests = Table(
    "analysis_job_requests", metadata,
    Column("job_id", String, primary_key=True), Column("incident_id", String),
    Column("requested_incident_version", BigInteger), Column("evidence_set_hash", String),
    Column("outbound_call_cycles", Integer), Column("created_at", DateTime(timezone=True)),
)
audit_logs = Table(
    "audit_logs", metadata,
    Column("id", String, primary_key=True), Column("actor_user_id", String), Column("actor_role", String),
    Column("action", String), Column("resource_type", String), Column("resource_id", String),
    Column("request_id", String), Column("before_version", BigInteger), Column("after_version", BigInteger),
    Column("details_json", JSON), Column("occurred_at", DateTime(timezone=True)),
    Column("previous_hash", String), Column("entry_hash", String),
)
outbox_events = Table(
    "outbox_events", metadata,
    Column("id", String, primary_key=True), Column("event_type", String),
    Column("resource_type", String), Column("resource_id", String), Column("resource_version", BigInteger),
    Column("payload_json", JSON), Column("created_at", DateTime(timezone=True)),
    Column("published_at", DateTime(timezone=True)),
)

users = Table(
    "users", metadata,
    Column("id", String, primary_key=True),
    Column("username", String, nullable=False, unique=True),
    Column("role", String, nullable=False),
    Column("password_hash", String, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
auth_events = Table(
    "auth_events", metadata,
    Column("id", String, primary_key=True),
    Column("event_type", String, nullable=False),
    Column("actor_user_id", String),
    Column("username_hash", String),
    Column("fingerprint_hash", String),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
ws_auth_tickets = Table(
    "ws_auth_tickets", metadata,
    Column("id", String, primary_key=True),
    Column("ticket_hash", String, nullable=False, unique=True),
    Column("user_id", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("consumed_at", DateTime(timezone=True)),
)
