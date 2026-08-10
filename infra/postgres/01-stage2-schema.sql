BEGIN;

CREATE TABLE factories (
  id text PRIMARY KEY CHECK (id = 'SIM-FAB-01'),
  name text NOT NULL,
  simulated boolean NOT NULL DEFAULT true CHECK (simulated),
  timezone text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE stations (
  id text PRIMARY KEY CHECK (id IN ('PKG-01','PKG-02','TST-01','TST-02')),
  factory_id text NOT NULL REFERENCES factories(id),
  route_step smallint NOT NULL CHECK (route_step BETWEEN 1 AND 4),
  station_type text NOT NULL,
  display_name text NOT NULL,
  state text NOT NULL DEFAULT 'idle',
  config_version text NOT NULL,
  simulated boolean NOT NULL DEFAULT true CHECK (simulated),
  UNIQUE (factory_id, route_step)
);

CREATE TABLE products (
  id text PRIMARY KEY,
  name text NOT NULL,
  version text NOT NULL,
  simulated boolean NOT NULL DEFAULT true CHECK (simulated),
  config_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  UNIQUE(name, version)
);

CREATE TABLE simulation_runs (
  id text PRIMARY KEY CHECK (id ~ '^run_[0-9A-HJKMNP-TV-Z]{8}$'),
  run_token text NOT NULL UNIQUE CHECK (run_token ~ '^[0-9A-HJKMNP-TV-Z]{8}$'),
  factory_id text NOT NULL REFERENCES factories(id),
  seed bigint NOT NULL CHECK (seed BETWEEN 0 AND 4294967295),
  mode text NOT NULL CHECK (mode IN ('normal','blinded_fault')),
  state text NOT NULL CHECK (state IN ('provisioning','running','paused','completed','reset','failed')),
  desired_state text,
  health text NOT NULL DEFAULT 'healthy',
  speed_multiplier double precision NOT NULL CHECK (speed_multiplier BETWEEN 0.1 AND 100),
  devices_per_lot integer NOT NULL CHECK (devices_per_lot BETWEEN 1 AND 200),
  lot_count integer NOT NULL CHECK (lot_count BETWEEN 1 AND 20),
  simulator_version text,
  version bigint NOT NULL DEFAULT 1,
  started_at timestamptz,
  completed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (mode = 'normal')
);
CREATE UNIQUE INDEX one_active_stage2_run ON simulation_runs(factory_id)
  WHERE state IN ('provisioning','running','paused');

CREATE TABLE lots (
  id text PRIMARY KEY CHECK (id ~ '^LOT-[0-9A-HJKMNP-TV-Z]{8}-[0-9]{4}$'),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  product_id text NOT NULL REFERENCES products(id),
  ordinal integer NOT NULL,
  status text NOT NULL CHECK (status IN ('created','in_progress','completed','aborted')),
  planned_device_count integer NOT NULL CHECK (planned_device_count BETWEEN 1 AND 200),
  started_at timestamptz,
  completed_at timestamptz,
  UNIQUE(run_id, ordinal)
);

CREATE TABLE devices (
  id text PRIMARY KEY CHECK (id ~ '^DEV-[0-9A-HJKMNP-TV-Z]{8}-[0-9]{4}-[0-9]{4}$'),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  lot_id text NOT NULL REFERENCES lots(id),
  ordinal integer NOT NULL,
  status text NOT NULL CHECK (status IN ('created','in_process','completed','failed_route')),
  assigned_site_id smallint CHECK (assigned_site_id BETWEEN 1 AND 4),
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  UNIQUE(run_id, lot_id, ordinal)
);

CREATE TABLE accepted_events (
  event_id text PRIMARY KEY,
  run_id text NOT NULL REFERENCES simulation_runs(id),
  event_type text NOT NULL,
  station_id text NOT NULL REFERENCES stations(id),
  lot_id text NOT NULL REFERENCES lots(id),
  device_id text NOT NULL REFERENCES devices(id),
  stream_id text NOT NULL,
  sequence_number bigint NOT NULL CHECK (sequence_number BETWEEN 0 AND 9007199254740991),
  event_timestamp timestamptz NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  canonical_sha256 text NOT NULL CHECK (length(canonical_sha256) = 64),
  schema_version text NOT NULL CHECK (schema_version = '1.0'),
  key_id text NOT NULL,
  UNIQUE(run_id, stream_id, sequence_number)
);
CREATE INDEX accepted_events_device_time ON accepted_events(device_id, event_timestamp, sequence_number);

CREATE TABLE stream_offsets (
  run_id text NOT NULL REFERENCES simulation_runs(id),
  stream_id text NOT NULL,
  high_water_sequence bigint NOT NULL CHECK (high_water_sequence >= 0),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(run_id, stream_id)
);

CREATE TABLE process_events (
  id text PRIMARY KEY,
  source_event_id text NOT NULL UNIQUE REFERENCES accepted_events(event_id),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  lot_id text NOT NULL REFERENCES lots(id),
  device_id text NOT NULL REFERENCES devices(id),
  station_id text NOT NULL REFERENCES stations(id),
  route_step smallint NOT NULL CHECK (route_step BETWEEN 1 AND 4),
  transition text NOT NULL CHECK (transition IN ('enter','exit')),
  outcome text,
  site_id smallint CHECK (site_id BETWEEN 1 AND 4),
  cycle_index bigint NOT NULL,
  event_timestamp timestamptz NOT NULL,
  UNIQUE(run_id, device_id, route_step, transition)
);

CREATE TABLE telemetry (
  id text PRIMARY KEY,
  source_event_id text NOT NULL REFERENCES accepted_events(event_id),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  station_id text NOT NULL REFERENCES stations(id),
  lot_id text NOT NULL REFERENCES lots(id),
  device_id text NOT NULL REFERENCES devices(id),
  site_id smallint CHECK (site_id BETWEEN 1 AND 4),
  measurement_name text NOT NULL,
  value double precision NOT NULL,
  unit text NOT NULL,
  sample_kind text NOT NULL,
  event_timestamp timestamptz NOT NULL,
  quality text NOT NULL DEFAULT 'valid',
  UNIQUE(source_event_id, measurement_name)
);
CREATE INDEX telemetry_device_time ON telemetry(device_id, event_timestamp);

CREATE TABLE test_results (
  id text PRIMARY KEY,
  source_event_id text NOT NULL UNIQUE REFERENCES accepted_events(event_id),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  lot_id text NOT NULL REFERENCES lots(id),
  device_id text NOT NULL REFERENCES devices(id),
  site_id smallint NOT NULL CHECK (site_id BETWEEN 1 AND 4),
  breakdown_voltage_v double precision NOT NULL,
  leakage_current_ua double precision NOT NULL,
  on_resistance_mohm double precision NOT NULL,
  forward_voltage_v double precision NOT NULL,
  thermal_resistance_c_per_w double precision NOT NULL,
  test_duration_ms double precision NOT NULL,
  test_program_version text NOT NULL,
  result text NOT NULL CHECK (result IN ('pass','fail')),
  failure_codes jsonb NOT NULL,
  event_timestamp timestamptz NOT NULL,
  UNIQUE(run_id, device_id)
);

CREATE TABLE quarantined_events (
  id text PRIMARY KEY,
  received_at timestamptz NOT NULL DEFAULT now(),
  topic text NOT NULL,
  raw_sha256 text NOT NULL,
  event_id_if_parseable text,
  run_id_if_parseable text,
  reason_code text NOT NULL,
  redacted_excerpt text,
  resolution_status text NOT NULL DEFAULT 'open'
);

CREATE TABLE data_quality_warnings (
  id text PRIMARY KEY,
  run_id text NOT NULL REFERENCES simulation_runs(id),
  station_id text NOT NULL REFERENCES stations(id),
  event_id text NOT NULL REFERENCES accepted_events(event_id),
  warning_code text NOT NULL,
  details_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE private.simulation_ground_truth (
  run_id text PRIMARY KEY REFERENCES simulation_runs(id),
  truth_version text NOT NULL,
  exact_scenario text NOT NULL CHECK (exact_scenario = 'normal'),
  formula_id text NOT NULL,
  private_config_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE private.simulator_leases (
  run_id text PRIMARY KEY REFERENCES simulation_runs(id),
  lease_id text NOT NULL UNIQUE,
  lease_generation integer NOT NULL CHECK (lease_generation BETWEEN 1 AND 3),
  simulator_instance_id text NOT NULL,
  request_id text NOT NULL,
  leased_at timestamptz NOT NULL DEFAULT now(),
  lease_expires_at timestamptz NOT NULL,
  acknowledged_at timestamptz,
  revoked_at timestamptz,
  UNIQUE(simulator_instance_id, request_id)
);

INSERT INTO factories(id,name,timezone) VALUES ('SIM-FAB-01','YieldBridge Fictional Factory','Asia/Kolkata');
INSERT INTO stations(id,factory_id,route_step,station_type,display_name,config_version) VALUES
 ('PKG-01','SIM-FAB-01',1,'die_bonder','Simulated Die Bonder','station-baselines-v1'),
 ('PKG-02','SIM-FAB-01',2,'wire_bonder','Simulated Wire Bonder','station-baselines-v1'),
 ('TST-01','SIM-FAB-01',3,'test_handler','Simulated Test Handler','station-baselines-v1'),
 ('TST-02','SIM-FAB-01',4,'electrical_tester','Simulated Electrical Tester','station-baselines-v1');
INSERT INTO products(id,name,version,config_json) VALUES ('PROD-SIM-POWER-01','Fictional Power Device','1.0','{"simulated":true}');

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO yb_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO yb_truth;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO yb_app, yb_truth;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA private TO yb_truth;
REVOKE ALL ON SCHEMA private FROM yb_app;
REVOKE ALL ON ALL TABLES IN SCHEMA private FROM yb_app;

COMMIT;
