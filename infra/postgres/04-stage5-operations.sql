BEGIN;

CREATE TABLE maintenance_events (
  id text PRIMARY KEY CHECK (id ~ '^mnt_[0-9a-f]{32}$'),
  run_id text NOT NULL REFERENCES simulation_runs(id),
  incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL CHECK
    (incident_version BETWEEN 1 AND 9007199254740991),
  station_id text NOT NULL REFERENCES stations(id),
  action_code text NOT NULL CHECK (action_code IN
    ('SIM_INSPECT_ALIGNMENT_TREND','SIM_RECALIBRATE_AND_REPLAY',
     'SIM_ISOLATE_SITE_AND_RETEST','SIM_RECORD_CONTACT_INSPECTION',
     'SIM_VERIFY_CHAMBER_CONTROL','SIM_VERIFY_SOAK_DURATION',
     'SIM_COLLECT_MORE_EVIDENCE')),
  notes text CHECK (notes IS NULL OR char_length(notes) BETWEEN 1 AND 1000),
  outcome_code text CHECK
    (outcome_code IS NULL OR char_length(outcome_code) BETWEEN 1 AND 80),
  recorded_by text NOT NULL REFERENCES users(id),
  recorded_by_role text NOT NULL CHECK
    (recorded_by_role IN ('operator','engineer','admin','auditor')),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  audit_id text NOT NULL UNIQUE REFERENCES audit_logs(id),
  UNIQUE(incident_id, incident_version, station_id, action_code)
);

CREATE INDEX maintenance_events_run_recorded_idx
  ON maintenance_events(run_id, recorded_at DESC, id DESC);
CREATE INDEX maintenance_events_incident_recorded_idx
  ON maintenance_events(incident_id, recorded_at DESC, id DESC);
CREATE INDEX maintenance_events_station_recorded_idx
  ON maintenance_events(station_id, recorded_at DESC, id DESC);
CREATE INDEX telemetry_station_measurement_time_idx
  ON telemetry(station_id, measurement_name, event_timestamp DESC, id DESC);
CREATE INDEX accepted_events_station_time_idx
  ON accepted_events(station_id, event_timestamp DESC, event_id DESC);
CREATE INDEX quarantined_events_received_idx
  ON quarantined_events(received_at DESC, id DESC);
CREATE INDEX quarantined_events_reason_received_idx
  ON quarantined_events(reason_code, received_at DESC, id DESC);
CREATE INDEX quarantined_events_parseable_event_idx
  ON quarantined_events(event_id_if_parseable)
  WHERE event_id_if_parseable IS NOT NULL;
CREATE INDEX audit_logs_resource_time_idx
  ON audit_logs(resource_type, resource_id, occurred_at DESC, id DESC);

GRANT SELECT, INSERT ON maintenance_events TO yb_app, yb_truth;
REVOKE UPDATE, DELETE ON maintenance_events FROM yb_app, yb_truth;
REVOKE DELETE ON quarantined_events FROM yb_app, yb_truth;

COMMIT;
