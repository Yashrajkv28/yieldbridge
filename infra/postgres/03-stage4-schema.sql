BEGIN;

CREATE TABLE analysis_attempts (
  id text PRIMARY KEY CHECK (id ~ '^att_[0-9a-f]{32}$'),
  incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL CHECK (incident_version BETWEEN 1 AND 9007199254740991),
  analysis_mode text NOT NULL CHECK
    (analysis_mode IN ('gemini_assisted','deterministic','deterministic_fallback')),
  provider text NOT NULL CHECK (provider IN ('gemini','deterministic')),
  provider_model text CHECK (provider_model IS NULL OR length(provider_model) BETWEEN 1 AND 120),
  prompt_template_version text NOT NULL CHECK (prompt_template_version='reasoning-brief-v1'),
  evidence_set_hash text NOT NULL CHECK (evidence_set_hash ~ '^[0-9a-f]{64}$'),
  started_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  latency_ms integer CHECK (latency_ms IS NULL OR latency_ms >= 0),
  outbound_attempt_count integer NOT NULL DEFAULT 0
    CHECK (outbound_attempt_count BETWEEN 0 AND 2),
  token_usage_json jsonb NOT NULL DEFAULT '{}'::jsonb
    CHECK (jsonb_typeof(token_usage_json)='object'),
  outcome text NOT NULL CHECK
    (outcome IN ('started','succeeded','invalid','timeout','quota','unsupported_model','unavailable')),
  fallback_reason text CHECK (fallback_reason IS NULL OR fallback_reason IN
    ('missing_credentials','timeout','quota','unsupported_model','invalid_output',
     'verification_failed','provider_unavailable','call_limit')),
  response_hash text CHECK (response_hash IS NULL OR response_hash ~ '^[0-9a-f]{64}$'),
  CHECK ((outcome='started' AND completed_at IS NULL) OR
         (outcome<>'started' AND completed_at IS NOT NULL)),
  CHECK ((provider='gemini' AND provider_model IS NOT NULL AND analysis_mode='gemini_assisted') OR
         (provider='deterministic' AND provider_model IS NULL AND
          analysis_mode IN ('deterministic','deterministic_fallback')))
);
CREATE INDEX analysis_attempts_incident_idx
  ON analysis_attempts(incident_id,incident_version,started_at DESC);
CREATE UNIQUE INDEX analysis_attempts_success_cache
  ON analysis_attempts(incident_id,incident_version,provider,provider_model,
                       evidence_set_hash,prompt_template_version)
  NULLS NOT DISTINCT WHERE outcome='succeeded';

CREATE TABLE incident_analyses (
  id text PRIMARY KEY CHECK (id ~ '^ana_[0-9a-f]{32}$'),
  attempt_id text NOT NULL UNIQUE REFERENCES analysis_attempts(id),
  incident_id text NOT NULL REFERENCES incidents(id),
  incident_version bigint NOT NULL CHECK (incident_version BETWEEN 1 AND 9007199254740991),
  evidence_set_hash text NOT NULL CHECK (evidence_set_hash ~ '^[0-9a-f]{64}$'),
  schema_version text NOT NULL CHECK (schema_version='reasoning-output-v2'),
  analysis_mode text NOT NULL CHECK
    (analysis_mode IN ('gemini_assisted','deterministic','deterministic_fallback')),
  provider text NOT NULL CHECK (provider IN ('gemini','deterministic')),
  provider_model text CHECK (provider_model IS NULL OR length(provider_model) BETWEEN 1 AND 120),
  leading_hypothesis text NOT NULL CHECK (leading_hypothesis IN
    ('PKG_ALIGNMENT_DRIFT','HANDLER_CONTACT_DEGRADATION','HANDLER_THERMAL_INSTABILITY',
     'TESTER_CALIBRATION_OFFSET','UPSTREAM_LOT_QUALITY','INSUFFICIENT_EVIDENCE')),
  leading_score double precision NOT NULL CHECK (leading_score BETWEEN 0 AND 1),
  confidence_label text NOT NULL CHECK
    (confidence_label IN ('strongly_supported','possible','insufficient_evidence')),
  claims_json jsonb NOT NULL CHECK (jsonb_typeof(claims_json)='array'),
  alternatives_json jsonb NOT NULL CHECK (jsonb_typeof(alternatives_json)='array'),
  recommended_actions_json jsonb NOT NULL CHECK (jsonb_typeof(recommended_actions_json)='array'),
  limitation_codes jsonb NOT NULL CHECK (jsonb_typeof(limitation_codes)='array'),
  verification_status text NOT NULL CHECK (verification_status='passed'),
  verifier_version text NOT NULL CHECK (verifier_version='reasoning-verifier-v1'),
  render_template_version text NOT NULL CHECK (render_template_version='reasoning-render-v1'),
  rendered_json jsonb NOT NULL CHECK (jsonb_typeof(rendered_json)='object'),
  verified_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(incident_id,incident_version,evidence_set_hash),
  CHECK ((provider='gemini' AND provider_model IS NOT NULL AND analysis_mode='gemini_assisted') OR
         (provider='deterministic' AND provider_model IS NULL AND
          analysis_mode IN ('deterministic','deterministic_fallback')))
);

CREATE TABLE verification_results (
  id text PRIMARY KEY CHECK (id ~ '^ver_[0-9a-f]{32}$'),
  attempt_id text NOT NULL UNIQUE REFERENCES analysis_attempts(id),
  status text NOT NULL CHECK (status IN ('passed','rejected')),
  reason_codes jsonb NOT NULL CHECK (jsonb_typeof(reason_codes)='array'),
  claim_results_json jsonb NOT NULL CHECK (jsonb_typeof(claim_results_json)='array'),
  verifier_version text NOT NULL CHECK (verifier_version='reasoning-verifier-v1'),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE recommendations (
  id text PRIMARY KEY CHECK (id ~ '^rec_[0-9a-f]{32}$'),
  analysis_id text NOT NULL REFERENCES incident_analyses(id),
  hypothesis text NOT NULL CHECK (hypothesis IN
    ('PKG_ALIGNMENT_DRIFT','HANDLER_CONTACT_DEGRADATION','HANDLER_THERMAL_INSTABILITY',
     'TESTER_CALIBRATION_OFFSET','UPSTREAM_LOT_QUALITY','INSUFFICIENT_EVIDENCE')),
  action_code text NOT NULL CHECK (action_code IN
    ('SIM_INSPECT_ALIGNMENT_TREND','SIM_RECALIBRATE_AND_REPLAY',
     'SIM_ISOLATE_SITE_AND_RETEST','SIM_RECORD_CONTACT_INSPECTION',
     'SIM_VERIFY_CHAMBER_CONTROL','SIM_VERIFY_SOAK_DURATION',
     'SIM_COLLECT_MORE_EVIDENCE')),
  label text NOT NULL,
  evidence_ids jsonb NOT NULL CHECK
    (jsonb_typeof(evidence_ids)='array' AND jsonb_array_length(evidence_ids) BETWEEN 1 AND 20),
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed')),
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  UNIQUE(analysis_id,action_code,hypothesis),
  CHECK ((status='open' AND completed_at IS NULL) OR
         (status='completed' AND completed_at IS NOT NULL))
);

CREATE TABLE analysis_job_requests (
  job_id text PRIMARY KEY REFERENCES jobs(id),
  incident_id text NOT NULL REFERENCES incidents(id),
  requested_incident_version bigint NOT NULL CHECK
    (requested_incident_version BETWEEN 1 AND 9007199254740991),
  evidence_set_hash text NOT NULL CHECK (evidence_set_hash ~ '^[0-9a-f]{64}$'),
  outbound_call_cycles integer NOT NULL DEFAULT 0 CHECK (outbound_call_cycles BETWEEN 0 AND 1),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(incident_id,requested_incident_version,evidence_set_hash)
);

ALTER TABLE incidents
  ADD CONSTRAINT incidents_latest_analysis_fk
  FOREIGN KEY(latest_analysis_id) REFERENCES incident_analyses(id)
  DEFERRABLE INITIALLY DEFERRED;

GRANT SELECT, INSERT, UPDATE, DELETE ON
  analysis_attempts,incident_analyses,verification_results,recommendations,
  analysis_job_requests TO yb_app,yb_truth;
REVOKE UPDATE, DELETE ON
  analysis_attempts,incident_analyses,verification_results
  FROM yb_app,yb_truth;
REVOKE DELETE ON recommendations FROM yb_app,yb_truth;

COMMIT;
