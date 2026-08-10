BEGIN;

-- Stage 2 deliberately admitted normal runs only. Stage 3 keeps the public
-- mode blinded while allowing the truth role to store one of the three frozen
-- fictional scenarios.
ALTER TABLE simulation_runs DROP CONSTRAINT simulation_runs_mode_check;
ALTER TABLE simulation_runs
  ADD CONSTRAINT simulation_runs_mode_check CHECK (mode IN ('normal','blinded_fault'));
ALTER TABLE simulation_runs DROP CONSTRAINT simulation_runs_mode_check1;
ALTER TABLE simulation_runs
  ADD COLUMN IF NOT EXISTS source_run_id text REFERENCES simulation_runs(id),
  ADD COLUMN IF NOT EXISTS last_issued_command_version bigint NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS last_applied_command_version bigint NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS pending_command_id text,
  ADD COLUMN IF NOT EXISTS failure_code text,
  ADD COLUMN IF NOT EXISTS blinded_fault_active boolean NOT NULL DEFAULT false;
ALTER TABLE simulation_runs
  ADD CONSTRAINT simulation_runs_desired_state_check
    CHECK (desired_state IS NULL OR desired_state IN ('running','paused','reset')),
  ADD CONSTRAINT simulation_runs_health_check
    CHECK (health IN ('healthy','degraded','failed')),
  ADD CONSTRAINT simulation_runs_command_versions_check
    CHECK (last_applied_command_version >= 0 AND
           last_issued_command_version >= last_applied_command_version),
  ADD CONSTRAINT simulation_runs_failure_code_check
    CHECK (failure_code IS NULL OR failure_code IN
      ('provisioning_failed','simulator_lease_failed','simulation_command_failed',
       'simulation_command_timeout','runtime_failed'));

ALTER TABLE private.simulation_ground_truth
  DROP CONSTRAINT simulation_ground_truth_exact_scenario_check;
ALTER TABLE private.simulation_ground_truth
  ADD CONSTRAINT simulation_ground_truth_exact_scenario_check CHECK
    (exact_scenario IN ('normal','pkg_alignment_drift',
      'handler_site3_contact_degradation','handler_thermal_instability')),
  ADD COLUMN IF NOT EXISTS blinding_secret_version text,
  ADD COLUMN IF NOT EXISTS true_hypothesis text CHECK (true_hypothesis IS NULL OR true_hypothesis IN
    ('PKG_ALIGNMENT_DRIFT','HANDLER_CONTACT_DEGRADATION','HANDLER_THERMAL_INSTABILITY')),
  ADD COLUMN IF NOT EXISTS fault_start_ordinal integer,
  ADD COLUMN IF NOT EXISTS fault_end_ordinal integer,
  ADD COLUMN IF NOT EXISTS affected_station_id text REFERENCES stations(id),
  ADD COLUMN IF NOT EXISTS affected_site_id smallint CHECK (affected_site_id BETWEEN 1 AND 4),
  ADD COLUMN IF NOT EXISTS expected_measurements_json jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS segmentation_parameters_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS revealed_at timestamptz,
  ADD COLUMN IF NOT EXISTS revealed_by text,
  ADD COLUMN IF NOT EXISTS fault_activated_at timestamptz;

ALTER TABLE private.simulator_leases
  ADD COLUMN IF NOT EXISTS holder_last_seen_at timestamptz;

-- Lifecycle and station heartbeat events are run/station scoped, so Stage 3
-- relaxes the Stage 2 device-only receipt table without weakening domain FKs.
ALTER TABLE accepted_events ALTER COLUMN station_id DROP NOT NULL;
ALTER TABLE accepted_events ALTER COLUMN lot_id DROP NOT NULL;
ALTER TABLE accepted_events ALTER COLUMN device_id DROP NOT NULL;
ALTER TABLE telemetry ALTER COLUMN lot_id DROP NOT NULL;
ALTER TABLE telemetry ALTER COLUMN device_id DROP NOT NULL;
ALTER TABLE data_quality_warnings ALTER COLUMN station_id DROP NOT NULL;

CREATE TABLE simulation_commands (
  id text PRIMARY KEY CHECK (id ~ '^cmd_[0-9a-f]{32}$'),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  command_version bigint NOT NULL CHECK (command_version BETWEEN 1 AND 9007199254740991),
  command_type text NOT NULL CHECK
    (command_type IN ('pause','resume','reset','activate_blinded_fault')),
  desired_state text CHECK (desired_state IS NULL OR desired_state IN ('running','paused','reset')),
  status text NOT NULL CHECK (status IN ('pending','delivered','applied','failed','timed_out')),
  created_at timestamptz NOT NULL DEFAULT now(),
  first_delivered_at timestamptz,
  delivery_attempts integer NOT NULL DEFAULT 0 CHECK (delivery_attempts BETWEEN 0 AND 3),
  ack_deadline timestamptz,
  acknowledged_at timestamptz,
  safe_failure_code text CHECK (safe_failure_code IS NULL OR safe_failure_code IN
    ('simulator_apply_failed','simulator_state_mismatch','simulator_runtime_error',
     'simulation_command_timeout','runtime_failed','runtime_completed_before_command')),
  job_id text NOT NULL UNIQUE,
  ack_instance_id text,
  ack_lease_id text,
  ack_lease_generation integer,
  ack_outcome text CHECK (ack_outcome IS NULL OR ack_outcome IN ('applied','failed')),
  observed_state text CHECK (observed_state IS NULL OR observed_state IN ('running','paused','reset','failed')),
  ack_public_run_version bigint,
  UNIQUE(run_id, command_version)
);
ALTER TABLE simulation_runs
  ADD CONSTRAINT simulation_runs_pending_command_fk
  FOREIGN KEY (pending_command_id) REFERENCES simulation_commands(id)
  DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX simulation_commands_delivery_idx
  ON simulation_commands(run_id, command_version)
  WHERE status IN ('pending','delivered');
CREATE UNIQUE INDEX simulation_commands_one_pending_per_run
  ON simulation_commands(run_id) WHERE status IN ('pending','delivered');
CREATE INDEX simulation_commands_watchdog_idx
  ON simulation_commands(ack_deadline, first_delivered_at)
  WHERE status='delivered';

CREATE TABLE jobs (
  id text PRIMARY KEY CHECK (id ~ '^job_[0-9a-f]{32}$'),
  job_type text NOT NULL CHECK (job_type IN
    ('incident_analysis','simulation_pause','simulation_resume','simulation_reset','blinded_fault_activation')),
  resource_id text NOT NULL,
  requester_user_id text NOT NULL,
  status text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','fallback_succeeded')),
  command_version bigint,
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  result_resource_id text,
  safe_failure_code text CHECK (safe_failure_code IS NULL OR safe_failure_code IN
    ('simulator_apply_failed','simulator_state_mismatch','simulator_runtime_error',
     'simulation_command_timeout','runtime_failed','runtime_completed_before_command'))
);
ALTER TABLE simulation_commands
  ADD CONSTRAINT simulation_commands_job_fk FOREIGN KEY (job_id) REFERENCES jobs(id);
CREATE INDEX jobs_requester_created_idx ON jobs(requester_user_id, created_at DESC);

CREATE TABLE idempotency_keys (
  user_id text NOT NULL,
  route text NOT NULL,
  key text NOT NULL,
  request_sha256 text NOT NULL CHECK (length(request_sha256)=64),
  response_status integer NOT NULL,
  response_json jsonb NOT NULL,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY(user_id, route, key)
);

CREATE TABLE audit_logs (
  id text PRIMARY KEY CHECK (id ~ '^aud_[0-9a-f]{32}$'),
  actor_user_id text,
  actor_role text,
  action text NOT NULL,
  resource_type text NOT NULL,
  resource_id text NOT NULL,
  request_id text NOT NULL,
  before_version bigint,
  after_version bigint,
  details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  previous_hash text,
  entry_hash text NOT NULL CHECK (length(entry_hash)=64)
);
CREATE INDEX audit_logs_occurred_action_idx ON audit_logs(occurred_at, action);

CREATE TABLE outbox_events (
  id text PRIMARY KEY CHECK (id ~ '^out_[0-9a-f]{32}$'),
  event_type text NOT NULL,
  resource_type text NOT NULL,
  resource_id text NOT NULL,
  resource_version bigint,
  payload_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz
);
CREATE INDEX outbox_unpublished_idx ON outbox_events(created_at) WHERE published_at IS NULL;

CREATE TABLE simulation_lifecycle_events (
  id text PRIMARY KEY,
  source_event_id text NOT NULL UNIQUE REFERENCES accepted_events(event_id),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  state text NOT NULL CHECK (state IN ('paused','reset')),
  event_timestamp timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(run_id,state)
);

CREATE TABLE kpi_snapshots (
  id text PRIMARY KEY, run_id text NOT NULL REFERENCES simulation_runs(id),
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  group_dimension text NOT NULL, group_value text,
  metric_name text NOT NULL CHECK (metric_name IN
    ('overall_yield','first_pass_yield','throughput','station_utilization',
     'active_incidents','site_yield','electrical_reject_rate')),
  numerator double precision, denominator double precision CHECK (denominator IS NULL OR denominator >= 0),
  value double precision, definition_version text NOT NULL DEFAULT 'kpi-v1',
  computed_at timestamptz NOT NULL DEFAULT now(),
  CHECK (window_end >= window_start),
  CHECK (metric_name NOT IN ('overall_yield','first_pass_yield','station_utilization','site_yield','electrical_reject_rate')
    OR value IS NULL OR value BETWEEN 0 AND 1),
  UNIQUE NULLS NOT DISTINCT
    (run_id,window_start,window_end,group_dimension,group_value,metric_name,definition_version)
);
CREATE INDEX kpi_snapshots_run_window_idx ON kpi_snapshots(run_id, window_end DESC, metric_name);

CREATE TABLE anomaly_signals (
  id text PRIMARY KEY, run_id text NOT NULL REFERENCES simulation_runs(id),
  station_id text REFERENCES stations(id), signal_type text NOT NULL,
  measurement_name text,
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  observed_value double precision NOT NULL, threshold_value double precision NOT NULL,
  sample_size integer NOT NULL CHECK (sample_size >= 0),
  source_query_json jsonb NOT NULL, detector_config_json jsonb NOT NULL,
  method_version text NOT NULL, status text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (window_end >= window_start)
);
CREATE INDEX anomaly_signals_run_status_window_idx ON anomaly_signals(run_id,status,window_start);

CREATE TABLE incidents (
  id text PRIMARY KEY, run_id text NOT NULL REFERENCES simulation_runs(id),
  title_key text NOT NULL,
  severity text NOT NULL CHECK (severity IN ('info','warning','critical')),
  status text NOT NULL CHECK (status IN ('open','acknowledged','monitoring','resolved','closed')),
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  version bigint NOT NULL DEFAULT 1 CHECK (version BETWEEN 1 AND 9007199254740991),
  affected_count integer NOT NULL DEFAULT 0 CHECK (affected_count >= 0),
  affected_lot_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  affected_site_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  latest_analysis_id text, created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  acknowledged_by text, acknowledged_at timestamptz,
  CHECK (window_end >= window_start)
);
CREATE INDEX incidents_run_status_idx ON incidents(run_id,status,created_at);

CREATE TABLE incident_signals (
  incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL,
  signal_id text NOT NULL REFERENCES anomaly_signals(id),
  PRIMARY KEY(incident_id,incident_version,signal_id)
);

CREATE TABLE incident_evidence (
  id text PRIMARY KEY, incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL, evidence_type text NOT NULL,
  title_key text NOT NULL, claim text NOT NULL, value_json jsonb NOT NULL,
  source_query_json jsonb NOT NULL, source_event_ids jsonb NOT NULL,
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  method_version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (window_end >= window_start)
);
CREATE INDEX incident_evidence_owner_idx ON incident_evidence(incident_id,incident_version,evidence_type);

CREATE TABLE candidate_scores (
  id text PRIMARY KEY, incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL, hypothesis text NOT NULL,
  temporal_precedence double precision NOT NULL CHECK (temporal_precedence BETWEEN 0 AND 1),
  affected_population_match double precision NOT NULL CHECK (affected_population_match BETWEEN 0 AND 1),
  statistical_association double precision NOT NULL CHECK (statistical_association BETWEEN 0 AND 1),
  fault_signature_match double precision NOT NULL CHECK (fault_signature_match BETWEEN 0 AND 1),
  data_quality_score double precision NOT NULL CHECK (data_quality_score BETWEEN 0 AND 1),
  score double precision NOT NULL CHECK (score BETWEEN 0 AND 1),
  score_version text NOT NULL DEFAULT 'candidate-score-v1', confidence_label text NOT NULL,
  evidence_ids jsonb NOT NULL, method_metadata jsonb NOT NULL,
  computed_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(incident_id,incident_version,hypothesis,score_version)
);

CREATE TABLE analytical_evidence (
  id text NOT NULL, evidence_version bigint NOT NULL DEFAULT 1,
  run_id text NOT NULL REFERENCES simulation_runs(id),
  owner_type text NOT NULL CHECK (owner_type IN ('standalone','incident')),
  incident_id text REFERENCES incidents(id), incident_version bigint,
  evidence_type text NOT NULL,
  metric_key text NOT NULL, value_json jsonb NOT NULL, unit text,
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  sample_size integer NOT NULL CHECK (sample_size >= 0), method_version text NOT NULL,
  query_hash text NOT NULL CHECK (length(query_hash)=64),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(id,evidence_version),
  CHECK (window_end >= window_start),
  CHECK ((owner_type='standalone' AND incident_id IS NULL AND incident_version IS NULL) OR
         (owner_type='incident' AND incident_id IS NOT NULL AND incident_version IS NOT NULL))
);
CREATE INDEX analytical_evidence_incident_idx ON analytical_evidence(incident_id, incident_version);
CREATE UNIQUE INDEX analytical_evidence_query_idx ON analytical_evidence(run_id,owner_type,query_hash,method_version,evidence_version);

CREATE TABLE analytical_evidence_sources (
  evidence_id text NOT NULL, evidence_version bigint NOT NULL,
  pair_index integer NOT NULL CHECK (pair_index >= 0),
  source_role text NOT NULL CHECK
    (source_role IN ('input_measurement','outcome_measurement','outcome_result','filter_context')),
  accepted_event_id text NOT NULL REFERENCES accepted_events(event_id),
  PRIMARY KEY(evidence_id, evidence_version, pair_index, source_role),
  FOREIGN KEY(evidence_id,evidence_version) REFERENCES analytical_evidence(id,evidence_version)
);

CREATE TABLE correlation_results (
  id text PRIMARY KEY, run_id text NOT NULL REFERENCES simulation_runs(id),
  station_id text NOT NULL REFERENCES stations(id), measurement_name text NOT NULL,
  outcome_metric text NOT NULL, method text NOT NULL CHECK (method IN ('pearson','spearman')),
  coefficient double precision CHECK (coefficient BETWEEN -1 AND 1),
  p_value double precision CHECK (p_value BETWEEN 0 AND 1),
  sample_size integer NOT NULL CHECK (sample_size >= 0),
  window_start timestamptz NOT NULL, window_end timestamptz NOT NULL,
  filters_json jsonb NOT NULL, method_version text NOT NULL,
  query_hash text NOT NULL CHECK (length(query_hash)=64),
  evidence_id text, evidence_version bigint,
  computed_at timestamptz NOT NULL DEFAULT now(),
  CHECK (window_end >= window_start),
  CHECK ((evidence_id IS NULL) = (evidence_version IS NULL)),
  FOREIGN KEY(evidence_id,evidence_version) REFERENCES analytical_evidence(id,evidence_version),
  UNIQUE(run_id,query_hash,method_version)
);

CREATE TABLE incident_comparisons (
  id text PRIMARY KEY, incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL,
  before_start timestamptz NOT NULL, before_end timestamptz NOT NULL,
  after_start timestamptz NOT NULL, after_end timestamptz NOT NULL,
  group_by text NOT NULL CHECK (group_by IN ('all','lot','site')),
  result_json jsonb NOT NULL, method_version text NOT NULL,
  evidence_ids jsonb NOT NULL, query_hash text NOT NULL CHECK (length(query_hash)=64),
  computed_at timestamptz NOT NULL DEFAULT now(),
  CHECK (before_start < before_end AND before_end <= after_start AND after_start < after_end),
  UNIQUE(incident_id,incident_version,query_hash,method_version)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON
  simulation_commands,jobs,idempotency_keys,audit_logs,outbox_events,
  simulation_lifecycle_events,
  kpi_snapshots,anomaly_signals,incidents,incident_signals,incident_evidence,
  candidate_scores,analytical_evidence,analytical_evidence_sources,
  correlation_results,incident_comparisons TO yb_app, yb_truth;
REVOKE ALL ON SCHEMA private FROM yb_app;
REVOKE ALL ON ALL TABLES IN SCHEMA private FROM yb_app;
REVOKE UPDATE, DELETE ON audit_logs,analytical_evidence,analytical_evidence_sources,
  incident_evidence,candidate_scores,correlation_results,incident_comparisons,kpi_snapshots
  FROM yb_app,yb_truth;
REVOKE DELETE ON outbox_events FROM yb_app,yb_truth;

COMMIT;
