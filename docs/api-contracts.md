# API and event contracts

**Contract version:** `v1`  
**JSON:** UTF-8 `application/json`, duplicate keys and unknown fields rejected on closed schemas  
**Time:** UTC RFC 3339 with milliseconds, for example `2026-08-05T10:30:00.000Z`  
**Boundary:** All resources describe fictional simulated equipment and data.

## Shared conventions

- JSON properties are `snake_case`. Finite numbers only; integer values are limited to JavaScript's exact range `[-9007199254740991, 9007199254740991]` (`±(2^53-1)`) on all signed/event/API schemas.
- Opaque technical IDs are prefixed ULID-like strings: `run_`, `evt_`, `inc_`, `evi_`, `ana_`, `job_`, `mnt_`, `alm_`, `aud_`, `req_`.
- Each run has a database-unique immutable eight-character Crockford-Base32 `run_token` derived from its run ULID and checked for collision. Business IDs are globally unique:
  - lot: `LOT-{run_token}-{lot_ordinal:04d}`, e.g. `LOT-01K1ABCD-0001`
  - device: `DEV-{run_token}-{lot_ordinal:04d}-{device_ordinal:04d}`, e.g. `DEV-01K1ABCD-0001-0042`
  Routes can therefore use a lot/device ID without a run path segment. Responses still include `simulation_run_id`, and database relationships validate that the embedded token matches the run.
- `Page[T]` is the closed object `{items: T[], next_cursor: string|null}`. Collections return `200` with `items=[]` and `next_cursor=null` when empty. Cursor limit defaults to 50, maximum 200.
- All strict resource objects below include `simulated: true` unless explicitly stated. Nullability is explicit: a field without `|null` cannot be null or omitted.
- Mutation requests accept `Idempotency-Key` (8-128 printable ASCII). Reuse by the same user/route/body returns the stored response; changed body returns `409 idempotency_conflict`.

### Error schema

Every non-2xx JSON response is:

```text
Problem = closed {
  error: closed {
    code: ErrorCode,
    message: string[1..300],
    request_id: string,
    details: closed {field:string|null, reason:string}[]
  }
}
```

No traceback, SQL, credential, private truth, exact fault field, or raw provider response is returned. `401` uses `invalid_credentials|invalid_token`; `403 forbidden`; `404 not_found`; `409` uses endpoint-specific conflict code; `422 validation_error`; `429 rate_limited`; `503 not_ready`.

## Blinding and forbidden pre-reveal data

Ordinary MQTT, REST, WebSocket, logs, analytics, evidence, reasoning briefs, caches, and UI expose only:

```text
RunMode = normal | blinded_fault
```

Before an audited reveal, all ordinary serializers use positive allowlists and MUST reject/redact fields or values containing:

- exact scenario identifiers, exact causal hypothesis-as-truth, affected private station/site, private schedule/ordinal, formula identifier, or private config;
- keys `scenario`, `true_cause`, `fault_start_ordinal`, `fault_end_ordinal`, `private_config`, `formula_id`;
- attribution code `CONTACT_FALSE_REJECT` (forbidden everywhere in operational event/result/API schemas, not merely hidden in UI).

Exact hypotheses may appear only as analytical candidates, clearly labeled hypotheses; they are never exposed as run configuration or truth. The reveal response is a separate post-analysis schema and is the only ordinary user-facing exception.

## Signed MQTT event contract

### Envelope

```text
EventEnvelope = closed {
  event_id: string[8..80],
  event_type: EventType,
  schema_version: "1.0",
  timestamp: Rfc3339Utc,
  factory_id: "SIM-FAB-01",
  station_id: StationId|null,
  simulation_run_id: string,
  lot_id: GlobalLotId|null,
  device_id: GlobalDeviceId|null,
  sequence_number: integer[0..9007199254740991],
  payload: payload selected by event_type,
  simulated: true,
  key_id: string[1..40],
  signature: Base64UrlNoPadding
}

StationId = PKG-01 | PKG-02 | TST-01 | TST-02
EventType = telemetry.measurement | station.state_changed | station.alarm |
            device.transition | test.result | simulation.lifecycle
```

`event_id` is globally unique. `lot_id` and `device_id` are both required for device-scoped events, both null for station/run-only events, and their embedded run token must match `simulation_run_id`.

### HMAC-SHA256 with RFC 8785 JCS

1. Parse UTF-8 JSON while rejecting duplicate properties, invalid Unicode, NaN/infinity, and integers outside `±(2^53-1)`.
2. Remove only top-level `signature`.
3. Serialize the remaining object with conforming RFC 8785 JSON Canonicalization Scheme (JCS), including ECMAScript number formatting and recursively sorted keys. Generic `sort_keys` JSON is not accepted as a substitute.
4. HMAC-SHA256 the canonical UTF-8 bytes using the environment secret selected by signed `key_id`.
5. Encode the digest as URL-safe Base64 without `=` padding and compare in constant time.

Topic is not signed, so ingestion separately requires its factory/station segments to equal the envelope. The HMAC secret is environment-only and is never stored, logged, returned, placed in fixtures, or sent to the browser.

### Golden signing fixtures

The following test-only secret is public and MUST NOT be used outside unit tests:

```text
yieldbridge-fixture-secret-v1
```

Fixture 1 canonical unsigned JCS bytes (lifecycle):

```json
{"device_id":null,"event_id":"evt_01K1FIXTURE1","event_type":"simulation.lifecycle","factory_id":"SIM-FAB-01","key_id":"fixture-v1","lot_id":null,"payload":{"mode":"normal","simulator_version":"1.0.0","speed_multiplier":1,"state":"running"},"schema_version":"1.0","sequence_number":1,"simulated":true,"simulation_run_id":"run_01K1ABCD","station_id":null,"timestamp":"2026-08-05T10:30:00.000Z"}
```

Expected signature: `LpmYXEawnVEGPqkvNQJ20sIlJMbjOpcsMEZYciINt7g`

Fixture 2 canonical unsigned JCS bytes (nested telemetry):

```json
{"device_id":"DEV-01K1ABCD-0001-0001","event_id":"evt_01K1FIXTURE2","event_type":"telemetry.measurement","factory_id":"SIM-FAB-01","key_id":"fixture-v1","lot_id":"LOT-01K1ABCD-0001","payload":{"config_version":"pkg01-config-1","measurements":{"alignment_error_um":4.25},"sample_kind":"device_cycle","site_id":null,"station_state":"running"},"schema_version":"1.0","sequence_number":2,"simulated":true,"simulation_run_id":"run_01K1ABCD","station_id":"PKG-01","timestamp":"2026-08-05T10:30:01.000Z"}
```

Expected signature: `QlzH9KJHPBQZkJRnLwzQRxv-w_9mIR_jymAP0kfP8oc`

Publisher and consumer tests MUST reproduce both signatures and show that changing any signed byte-relevant value fails verification. Boundary tests accept `9007199254740991` and reject `9007199254740992`.

### Topics and payloads

| Event type | Topic | Identity |
|---|---|---|
| `telemetry.measurement` | `yieldbridge/v1/{factory_id}/{station_id}/telemetry` | station required; lot/device required together for `device_cycle`, null for heartbeat |
| `station.state_changed` | `yieldbridge/v1/{factory_id}/{station_id}/state` | station required; lot/device null |
| `station.alarm` | `yieldbridge/v1/{factory_id}/{station_id}/alarm` | station required; lot/device optional together |
| `device.transition` | `yieldbridge/v1/{factory_id}/device/transition` | station, lot, device required |
| `test.result` | `yieldbridge/v1/{factory_id}/test/result` | `station_id=TST-02`; lot/device required |
| `simulation.lifecycle` | `yieldbridge/v1/{factory_id}/simulation/lifecycle` | station/lot/device null |

There is no MQTT maintenance event. Audited API-authored `maintenance_events` are the sole maintenance source of truth.

```text
TelemetryPayload = closed {
  sample_kind: heartbeat | device_cycle,
  measurements: closed station-specific finite-number map,
  station_state: idle | running | warning | stopped | maintenance,
  site_id: integer[1..4]|null,
  config_version: string[1..80]
}

StationStatePayload = closed {
  previous_state: StationState|null,
  new_state: StationState,
  reason_code: string[1..80],
  config_version: string[1..80]
}

AlarmPayload = closed {
  alarm_code: string[1..80], severity: info|warning|critical,
  status: raised|cleared, message_key: string[1..120],
  related_measurements: unique string[0..20]
}

DeviceTransitionPayload = closed {
  transition: enter|exit, route_step: integer[1..4],
  outcome: completed|failed|skipped|null,
  site_id: integer[1..4]|null, cycle_index: integer[1..9007199254740991]
}

TestResultPayload = closed {
  site_id: integer[1..4],
  measurements: closed {
    breakdown_voltage_v: number, leakage_current_ua: number,
    on_resistance_mohm: number, forward_voltage_v: number,
    thermal_resistance_c_per_w: number, test_duration_ms: number
  },
  test_program_version: string[1..80],
  result: pass|fail,
  failure_codes: unique FailureCode[0..6]
}

FailureCode = LEAKAGE_HIGH | ON_RESISTANCE_HIGH | BREAKDOWN_LOW |
              FORWARD_VOLTAGE_OUT_OF_RANGE | THERMAL_RESISTANCE_HIGH |
              PKG_VISUAL_LOW

SimulationLifecyclePayload = closed {
  state: running|paused|completed|reset|failed,
  mode: normal|blinded_fault,
  seed: integer[0..4294967295],
  speed_multiplier: number[0.1..100],
  simulator_version: string[1..40]
}
```

Telemetry measurement names, units, required station sets, and broad bounds are frozen in `data-dictionary.md`. A heartbeat may contain a subset. A device cycle contains every required station measurement. TST site is required at route steps 3/4 and stable. A passing result has no failure code; a failing result has at least one code recomputable from published measurements/process result. No code names a cause.

Allowed state transitions: initial `null->idle`; `idle->running`; `running->warning|stopped|maintenance|idle`; `warning->running|stopped|maintenance`; `stopped->idle|maintenance`; `maintenance->idle`. Previous/new must differ.

### Idempotency, sequence, quarantine

- Accepted row stores global-unique `event_id` and `canonical_sha256` of the complete valid canonical object including signature.
- Same ID/same hash: `duplicate_accepted`, no domain duplicate. Same ID/different hash: quarantine `event_id_content_conflict`, never overwrite.
- Sequence stream is `(run_id, station_id-or-SIM)`. `last+1`: accept. `>last+1`: accept plus `sequence_gap`. `<=last` with new ID: quarantine `sequence_regression`. A replay uses a new run ID.
- Ingestion persists receipt/domain facts/high-water update in one transaction. Invalid messages never enter trace/KPI/analysis tables.
- Stable quarantine codes: `invalid_json`, `duplicate_json_key`, `integer_not_jcs_safe`, `payload_too_large`, `unknown_schema_version`, `topic_envelope_mismatch`, `unknown_identity`, `missing_required_identity`, `invalid_hmac`, `unknown_key_id`, `simulated_flag_required`, `broad_bound_violation`, `forbidden_pre_reveal_field`, `event_id_content_conflict`, `sequence_regression`, `invalid_state_transition`, `result_contract_violation`, `run_not_accepting_events`.

## REST type schemas

The following is normative closed-schema notation. `Measurement` is the only way operational numeric measurements are returned, so unit/null/quality behavior is consistent.

```text
Measurement = closed {
  name: registered measurement name,
  value: number|null,
  unit: registered unit string,
  quality: valid|anomalous|missing,
  event_timestamp: Rfc3339Utc|null
}

User = closed {id:string, username:string, role:operator|engineer|admin|auditor}
AuthToken = closed {access_token:string, token_type:"bearer", expires_in:integer, user:User}
WsTicket = closed {ticket:string, expires_in:integer[1..60]}

FactorySummary = closed {
  factory_id:"SIM-FAB-01", name:string, current_run_id:string|null,
  station_count:4, simulated:true
}

StationSummary = closed {
  station_id:StationId, factory_id:"SIM-FAB-01", route_step:integer[1..4],
  display_name:string, station_type:die_bonder|wire_bonder|test_handler|electrical_tester,
  state:StationState, config_version:string, latest_measurements:Measurement[],
  last_event_at:Rfc3339Utc|null, simulated:true
}

TelemetryPoint = closed {
  event_id:string, station_id:StationId, device_id:GlobalDeviceId|null,
  lot_id:GlobalLotId|null, site_id:integer[1..4]|null,
  sequence_number:integer, measurement:Measurement, simulated:true
}

LotSummary = closed {
  lot_id:GlobalLotId, simulation_run_id:string, ordinal:integer,
  status:created|in_progress|completed|aborted, planned_devices:integer,
  completed_devices:integer, pass_count:integer, fail_count:integer,
  yield_value:number|null, data_status:available|insufficient_data,
  started_at:Rfc3339Utc|null, completed_at:Rfc3339Utc|null, simulated:true
}

LotDetail = closed {lot:LotSummary, devices:Page[DeviceSummary], failure_code_counts:closed map<FailureCode,integer>}
DeviceSummary = closed {
  device_id:GlobalDeviceId, lot_id:GlobalLotId, simulation_run_id:string,
  ordinal:integer, status:created|in_process|completed|failed_route,
  site_id:integer[1..4]|null, result:pass|fail|null, simulated:true
}

TraceEvent = closed {
  event_id:string, timestamp:Rfc3339Utc, sequence_number:integer,
  station_id:StationId, route_step:integer[1..4],
  kind:process_enter|process_exit|telemetry|test_result,
  state:string, site_id:integer[1..4]|null,
  measurements:Measurement[], data_quality_warning_codes:string[]
}
DeviceTrace = closed {
  device:DeviceSummary, route_complete:boolean, events:TraceEvent[],
  final_result:closed {result:pass|fail, failure_codes:FailureCode[], test_result_id:string}|null,
  related_incident_ids:string[], simulated:true
}

KpiValue = closed {
  metric:overall_yield|first_pass_yield|throughput|station_utilization|active_incidents|site_yield|electrical_reject_rate,
  value:number|null, unit:ratio|devices_per_sim_hour|count,
  numerator:number|null, denominator:number|null,
  data_status:available|insufficient_data, definition_version:"kpi-v1"
}
KpiOverview = closed {run_id:string|null, window_start:Rfc3339Utc|null, window_end:Rfc3339Utc|null, values:KpiValue[], simulated:true}
KpiSeries = closed {metric:string, group_by:time_bucket|lot|site|failure_code, points:closed {key:string,value:KpiValue}[], simulated:true}

CorrelationResult = closed {
  run_id:string, input:closed {station_id:StationId,measurement_name:string,unit:string},
  outcome:closed {metric:failure_indicator|leakage_current_ua|on_resistance_mohm|thermal_resistance_c_per_w,unit:string},
  method:pearson|spearman, coefficient:number[-1..1]|null,
  p_value:number[0..1]|null, sample_size:integer,
  window_start:Rfc3339Utc, window_end:Rfc3339Utc,
  filters:closed {lot_ids:GlobalLotId[],site_ids:integer[1..4][]},
  data_status:available|insufficient_data, method_version:"correlation-v1",
  evidence_id:string|null, evidence_version:integer|null, simulated:true
}

ComparisonValue = closed {value:number|null,unit:string,numerator:number|null,denominator:number|null,sample_size:integer,data_status:available|insufficient_data}
ComparisonMetric = closed {
  metric:overall_yield|electrical_reject_rate|mean_leakage_current|mean_on_resistance|mean_thermal_resistance,
  before:ComparisonValue, after:ComparisonValue,
  absolute_delta:number|null, relative_delta:number|null, unit:string,
  evidence_ids:string[]
}
IncidentBeforeAfter = closed {
  incident_id:string, incident_version:integer, group_by:all|lot|site,
  before_window:closed {start:Rfc3339Utc,end:Rfc3339Utc},
  after_window:closed {start:Rfc3339Utc,end:Rfc3339Utc},
  groups:closed {key:string,metrics:ComparisonMetric[]}[],
  method_version:"incident-comparison-v1", simulated:true
}

Alarm = closed {
  alarm_id:string, run_id:string, station_id:StationId, alarm_code:string,
  severity:info|warning|critical, status:raised|cleared,
  raised_at:Rfc3339Utc, cleared_at:Rfc3339Utc|null,
  related_measurements:string[], simulated:true
}

Evidence = closed {
  evidence_id:string, incident_id:string, incident_version:integer,
  evidence_type:temporal|population|association|signature|data_quality,
  metric_key:string, value:number|string|boolean,
  unit:string|null, window_start:Rfc3339Utc, window_end:Rfc3339Utc,
  sample_size:integer, method_version:string, simulated:true
}
Candidate = closed {
  hypothesis:Hypothesis, score:number[0..1], score_version:"candidate-score-v1",
  confidence_label:strongly_supported|possible|insufficient_evidence,
  components:closed {temporal_precedence:number,affected_population_match:number,
    statistical_association:number,fault_signature_match:number,data_quality_score:number},
  evidence_ids:string[]
}
IncidentSummary = closed {
  incident_id:string, run_id:string, version:integer[1..9007199254740991],
  title_key:string, severity:info|warning|critical,
  status:open|acknowledged|monitoring|resolved|closed,
  window_start:Rfc3339Utc, window_end:Rfc3339Utc,
  affected_count:integer, affected_lot_ids:GlobalLotId[],
  affected_site_ids:integer[1..4][], latest_analysis_id:string|null, simulated:true
}
IncidentDetail = closed {
  incident:IncidentSummary, evidence:Evidence[], candidates:Candidate[],
  analysis:VerifiedAnalysis|null, allowed_transitions:IncidentStatus[], simulated:true
}

MaintenanceEvent = closed {
  maintenance_id:string, run_id:string, incident_id:string, station_id:StationId,
  incident_version:integer,
  action_code:SafeActionCode, notes:string|null, outcome_code:string|null,
  recorded_by:User, recorded_at:Rfc3339Utc, audit_id:string, simulated:true
}

SimulationRun = closed {
  run_id:string, run_token:string[8], factory_id:"SIM-FAB-01",
  source_run_id:string|null,
  mode:normal|blinded_fault,
  state:provisioning|running|paused|completed|reset|failed,
  desired_state:running|paused|reset|null,
  health:healthy|degraded|failed,
  seed:integer[0..4294967295], speed_multiplier:number,
  devices_per_lot:integer, lot_count:integer, version:integer,
  last_issued_command_version:integer, last_applied_command_version:integer,
  pending_command_id:string|null,
  simulator_version:string|null, created_at:Rfc3339Utc,
  started_at:Rfc3339Utc|null, completed_at:Rfc3339Utc|null,
  failure_code:provisioning_failed|simulator_lease_failed|simulation_command_failed|simulation_command_timeout|runtime_failed|null,
  simulated:true
}
CurrentSimulation = closed {run:SimulationRun|null}

Job = closed {
  job_id:string, job_type:incident_analysis|simulation_pause|simulation_resume|simulation_reset|blinded_fault_activation,
  resource_id:string, status:queued|running|succeeded|failed|fallback_succeeded,
  command_version:integer|null,
  created_at:Rfc3339Utc, completed_at:Rfc3339Utc|null,
  result_resource_id:string|null, safe_failure_code:string|null
}

AuditEntry = closed {
  audit_id:string, actor_user_id:string|null, actor_role:string|null,
  action:string, resource_type:string, resource_id:string,
  request_id:string, before_version:integer|null, after_version:integer|null,
  occurred_at:Rfc3339Utc, details:closed allowlisted map, entry_hash:string
}
QuarantineEntry = closed {
  quarantine_id:string, received_at:Rfc3339Utc, topic:string,
  raw_sha256:string, event_id_if_parseable:string|null,
  reason_code:string, redacted_excerpt:string|null, resolution_status:open|reviewed
}
```

## REST endpoints and exact behavior

All paths are under `/api/v1`; all except health/login require bearer JWT. Query timestamps are required as a pair and limited to 24 simulated hours for raw telemetry. Filters are enums/opaque IDs, never arbitrary SQL-like expressions.

| Method/path | Request | Success response | Roles | Empty/errors |
|---|---|---|---|---|
| `GET /health/live` | — | `200 {status:"ok"}` | public | always process-only |
| `GET /health/ready` | — | `200|503 {status:ok|not_ready,components:{postgres,mqtt}}` | public | no secrets |
| `POST /auth/login` | closed `{username:string,password:string}` | `200 AuthToken` | public | `401`, `429` |
| `POST /auth/ws-ticket` | closed `{}` | `201 WsTicket` | all | `401`; one use/60s max |
| `GET /factories` | page | `200 Page[FactorySummary]` | all | empty page |
| `GET /stations` | `factory_id?,state?,page` | `200 Page[StationSummary]` | all | empty page |
| `GET /stations/{id}` | — | `200 StationSummary` | all | `404` |
| `GET /stations/{id}/telemetry` | `from,to,measurement?,site_id?,page` | `200 Page[TelemetryPoint]` | all | empty page; `422 window_too_large` |
| `GET /alarms` | `run_id?,station_id?,status?,severity?,page` | `200 Page[Alarm]` | all | empty page |
| `GET /lots` | `run_id?,status?,result?,page` | `200 Page[LotSummary]` | all | empty page |
| `GET /lots/{lot_id}` | `device_cursor?,device_limit?` | `200 LotDetail` | all | `404` globally unambiguous |
| `GET /devices/{device_id}/trace` | — | `200 DeviceTrace` | all | `404`; incomplete trace is 200 with false/null fields |
| `GET /kpis/overview` | `run_id?,from?,to?` | `200 KpiOverview` | all | no run: values empty/null with insufficient status |
| `GET /kpis/yield` | `run_id,from,to,group_by` | `200 KpiSeries` | all | empty points |
| `GET /kpis/throughput` | `run_id,from,to,group_by=time_bucket|lot` | `200 KpiSeries` | all | empty points |
| `GET /analytics/correlations` | `run_id,station_id,measurement_name,outcome,method,from,to,lot_id repeated?,site_id repeated?` | `200 CorrelationResult` | all | fewer than 3 paired observations -> null coefficient/p/data_status insufficient; `422` bad unit/name/window |
| `GET /incidents` | `run_id?,status?,severity?,page` | `200 Page[IncidentSummary]` | all | no exact-scenario filter; empty page |
| `GET /incidents/{id}` | — | `200 IncidentDetail` | all | `404` |
| `GET /incidents/{id}/comparisons/before-after` | `before_from,before_to,after_from,after_to,group_by=all|lot|site` | `200 IncidentBeforeAfter` | all | windows nonoverlap, each <=24 simulated hours; per-metric null insufficient behavior; `404|422` |
| `POST /incidents/{id}/analyze` | closed `{expected_version:integer}` | `202 Job` or cached `200 VerifiedAnalysis` | engineer, admin | `409 stale_version`; `429 call_limit` |
| `POST /incidents/{id}/transitions` | `IncidentTransitionRequest` | `200 IncidentSummary` | matrix below | `409 stale_version|invalid_transition` |
| `POST /incidents/{id}/notes` | closed `{expected_version, note:string[1..1000]}` | `201 closed {incident:IncidentSummary,audit_id:string}` | operator, engineer, admin | `409`, `422` |
| `GET /maintenance` | `run_id?,incident_id?,station_id?,page` | `200 Page[MaintenanceEvent]` | all | empty page |
| `GET /maintenance/{id}` | — | `200 MaintenanceEvent` | all | `404` |
| `POST /incidents/{id}/maintenance` | `MaintenanceCreate` | `201 MaintenanceEvent` | engineer, admin | `409 stale_version`; `422 action_not_allowed` |
| `GET /simulations/current` | — | `200 CurrentSimulation` | all | `{run:null}` |
| `GET /simulations` | `state?,mode?,page` | `200 Page[SimulationRun]` | all | empty page |
| `GET /simulations/{run_id}` | — | `200 SimulationRun` | all | `404`; never exact truth pre-reveal |
| `POST /simulations` | `SimulationCreate` | `201 SimulationRun` | admin | `409 run_active`; atomic truth rules below |
| `POST /simulations/{id}/pause` | closed `{expected_version}` | `202 Job(status=queued,job_type=simulation_pause)` | admin | applied state remains running until simulator ACK; `409 stale_version|command_pending` |
| `POST /simulations/{id}/resume` | closed `{expected_version}` | `202 Job(status=queued,job_type=simulation_resume)` | admin | applied state remains paused until ACK; `409 stale_version|command_pending` |
| `POST /simulations/{id}/reset` | closed `{expected_version,confirmation:true}` | `202 Job(status=queued,job_type=simulation_reset)` | admin | data retained; state not reset until ACK; `409|422` |
| `POST /simulations/{id}/inject-blinded-fault` | closed `{expected_version,confirmation:true}` | `202 Job(status=queued,job_type=blinded_fault_activation)` | admin | blinded activation only; not reported active before ACK; `409` |
| `POST /simulations/{id}/replay` | `ReplayCreate` | `201 SimulationRun` | admin | `409 stale_version|run_active|source_not_replayable`; `404` |
| `POST /simulations/{id}/reveal-ground-truth` | `RevealRequest` | `200 GroundTruthReveal` | engineer, admin, auditor | `409 analysis_required|already_revealed`; `422` |
| `GET /audit` | filters/page | `200 Page[AuditEntry]` | admin, auditor | empty page |
| `GET /quarantine` | filters/page | `200 Page[QuarantineEntry]` | admin, auditor | empty page |
| `GET /jobs/{job_id}` | — | `200 Job` | requester, admin, auditor | `404` |

```text
SimulationCreate = closed {
  mode: normal|blinded_fault,
  seed: integer[0..4294967295],
  speed_multiplier: number[0.1..100],
  devices_per_lot: integer[1..200],
  lot_count: integer[1..20]
}

ReplayCreate = closed {
  expected_version:integer[1..9007199254740991],
  speed_multiplier:number[0.1..100]|null,
  confirmation:true
}

IncidentTransitionRequest = closed {
  expected_version: integer[1..9007199254740991],
  target_status: acknowledged|monitoring|resolved|closed|open,
  note: string[1..1000]|null
}

MaintenanceCreate = closed {
  expected_version: integer,
  station_id: StationId,
  action_code: SafeActionCode,
  notes: string[1..1000]|null,
  outcome_code: string[1..80]|null
}

RevealRequest = closed {incident_id:string, analysis_id:string, confirmation:true}
GroundTruthReveal = closed {
  run_id:string, incident_id:string, analysis_id:string,
  exact_scenario: pkg_alignment_drift|handler_site3_contact_degradation|handler_thermal_instability|normal,
  true_hypothesis: Hypothesis|null,
  affected_station_id:StationId|null, affected_site_id:integer[1..4]|null,
  fault_start_ordinal:integer|null, fault_end_ordinal:integer|null,
  prediction_matched:boolean|null, revealed_at:Rfc3339Utc, audit_id:string,
  disclaimer:"Confirmed simulated ground truth only", simulated:true
}
```

Correlation `v1` joins one accepted upstream measurement and one selected outcome by globally unique device ID within the same run, requires measurement timestamp no later than the device's test result, and drops missing/nonfinite pairs. An available result atomically persists immutable versioned `analytical_evidence` and one `analytical_evidence_sources` input accepted-event FK plus one outcome accepted-event FK for every `pair_index`; `CorrelationResult.evidence_id/evidence_version` is the composite reference. Pearson or Spearman is explicit; backend computes coefficient and two-sided p-value. Fewer than three pairs or zero variance yields null coefficient/p/evidence ID/evidence version and `insufficient_data`. Units come from registry/outcome enum, never client text.

Incident comparison `v1` validates ordered, nonoverlapping caller-supplied windows in the incident run. Every group/metric uses accepted results only. `absolute_delta=after.value-before.value`; `relative_delta` is null when either value is unavailable or before is zero, otherwise `absolute_delta/abs(before.value)`. Each available metric cites immutable comparison evidence owned by the current incident version; insufficient metrics have null deltas and an empty evidence set. These resources use operational data only and cannot query private truth.

### Authentication and role matrix

JWT contains only `sub,role,iat,exp,jti,iss`; access lifetime defaults to 15 minutes. Passwords use Argon2id. Backend authorization applies to every route.

| Capability | operator | engineer | admin | auditor |
|---|:---:|:---:|:---:|:---:|
| Read operational resources | yes | yes | yes | yes |
| Add note / acknowledge open incident | yes | yes | yes | no |
| Other incident transitions | no | yes | yes | no |
| Run analysis / create API maintenance | no | yes | yes | no |
| Create/control/inject/replay blinded simulation | no | no | yes | no |
| Reveal after stored analysis | no | yes | yes | yes |
| Read audit/quarantine | no | no | yes | yes |

### Executable incident state machine

The only allowed edges are:

```text
open -> acknowledged              operator | engineer | admin
acknowledged -> monitoring        engineer | admin
monitoring -> resolved            engineer | admin
resolved -> closed                engineer | admin
acknowledged -> open              engineer | admin  (reopen)
monitoring -> open                engineer | admin  (reopen)
resolved -> open                  engineer | admin  (reopen)
```

No self-transition or skipped edge is allowed. `POST /transitions` locks the incident, requires `expected_version == current version`, changes status and increments version by exactly one, and writes the audit row in the same transaction. Mismatch changes nothing and returns `409 stale_version` with `details.current_version`. WebSocket update is emitted through an outbox after commit. Analysis requires the current version and never silently reuses a prior-version result.

API maintenance creation follows the same optimistic-lock rule: it locks the incident, requires the exact expected version, inserts the maintenance and audit rows, increments incident version by exactly one, and writes the outbox item in one transaction. Failure rolls back all four effects. Notes are untrusted display text and never provider instructions or equipment commands.

### Atomic private run provisioning

1. Public API validates `SimulationCreate` and acquires the one-active-run factory lock.
2. The truth provisioner opens one PostgreSQL connection as the dedicated truth-service role and performs all public run, private truth/config, and audit inserts in one transaction. The ordinary app role does not insert a separate public row and has no private privilege. Any insert failure rolls back the entire transaction. Exact configuration is stored **only** in the private truth row.
3. A normal run receives private normal truth. A blinded run uses the exact frozen selector below. A private evaluator override exists only as a non-routed in-process test API when `EVALUATION_MODE=true` and is audited.
4. Committed public state is `provisioning`. No raw per-run token, token hash, in-memory token delivery, config outbox, or public config is created.

#### Exact blinded selector

```text
message = UTF8("yb-scenario-v1|" + unsigned_decimal_seed)
digest = HMAC-SHA256(BLINDING_SECRET_VERSIONED, message)
selector = uint256_big_endian(digest) mod 3
0 -> pkg_alignment_drift
1 -> handler_site3_contact_degradation
2 -> handler_thermal_instability
```

`unsigned_decimal_seed` is canonical ASCII decimal for the integer `0..4294967295`, with no sign, whitespace, or leading zero except literal `0`. `BLINDING_SECRET_VERSIONED` is an environment-only versioned secret shared by truth-provisioning/replay code, never the simulator, browser, logs, or DB. Secret-version ID is stored privately so replay/evaluation remains reproducible; secret value is not stored.

Golden selector fixtures use test-only `BLINDING_SECRET_VERSIONED=yieldbridge-selector-fixture-secret-v1`:

| Seed | Message | HMAC-SHA256 hex | mod 3 | Exact private scenario |
|---:|---|---|---:|---|
| 0 | `yb-scenario-v1|0` | `599c0ace1b38501fdb457de58b6e588ebbf7a286345849d6931b615054163330` | 0 | `pkg_alignment_drift` |
| 2 | `yb-scenario-v1|2` | `6bfa5c1726a9e46b02e37edcca46124c1ba6fbfd4efdb03651cedaf7e472aff1` | 1 | `handler_site3_contact_degradation` |
| 3 | `yb-scenario-v1|3` | `71f2bc3e9a2ea06255941db2e51e1be82e7d654941024bd80a71effda6f42e95` | 2 | `handler_thermal_instability` |

#### Authenticated inter-process simulator lease

The simulator is a separate Compose container. Both API and simulator receive the same strong env-only `SIMULATOR_SERVICE_TOKEN`; no other service receives it. The simulator polls:

```text
POST http://api:8000/internal/v1/simulator/claims/next
Authorization: Bearer {SIMULATOR_SERVICE_TOKEN}

SimulatorLeaseRequest = closed {
  simulator_instance_id:string[8..80],
  request_id:string[8..80]
}
```

The internal route is bound on the API container's Docker-private network and is not forwarded by the web/reverse-proxy public route table. The API decodes a bounded bearer value and authenticates it using constant-time comparison before any DB query. Missing/wrong credentials receive generic `401`; browser JWTs and app roles receive `401`. Rate limiting applies by container source/instance.

On success, one private-role transaction:

1. Returns the existing unexpired lease/config when `(simulator_instance_id,request_id)` matches an active lease (idempotent retry).
2. Otherwise selects the oldest eligible `provisioning` run with `FOR UPDATE SKIP LOCKED`, including an unacknowledged expired lease, and creates a random `lease_id`, increments `lease_generation`, assigns `leased_to_instance_id`, stores request ID, and sets expiry to database `now()+30 seconds`.
3. Returns exact private config only in the private-network HTTP response body below. Concurrent transactions cannot lease the same generation. No eligible run returns `204` with no body.

```text
SimulatorLease = closed {
  lease_id:string, lease_generation:integer,
  simulator_instance_id:string, request_id:string,
  lease_expires_at:Rfc3339Utc,
  config:PrivateSimulationConfig
}

PrivateSimulationConfig = closed {
  run_id:string, seed:integer[0..4294967295],
  exact_scenario:normal|pkg_alignment_drift|handler_site3_contact_degradation|handler_thermal_instability,
  formula_id:"causal-model-v1", station_baselines_version:"station-baselines-v1",
  devices_per_lot:integer[1..200], lot_count:integer[1..20],
  speed_multiplier:number[0.1..100], fault:PrivateFaultConfig
}
PrivateFaultConfig =
  closed {type:"normal"} |
  closed {type:"pkg_alignment_drift",start_global_ordinal:40,ramp_devices:60,max_addition_um:32} |
  closed {type:"handler_site3_contact_degradation",site_id:3,first_site_exposure_index:11,ramp_site_exposures:40,max_addition_mohm:220} |
  closed {type:"handler_thermal_instability",start_global_ordinal:40,amplitude_c:14,period_devices:8}
```

After loading configuration, the same instance calls:

```text
POST http://api:8000/internal/v1/simulator/claims/{lease_id}/ack
Authorization: Bearer {SIMULATOR_SERVICE_TOKEN}
SimulatorLeaseAck = closed {simulator_instance_id:string,lease_generation:integer}
SimulatorLeaseAckResponse = closed {run_id:string,lease_id:string,lease_generation:integer,state:"running",acknowledged_at:Rfc3339Utc}
```

Lease ACK ordering is strict: first check whether the exact lease/instance/generation was already acknowledged; an identical retry returns the stored `200 SimulatorLeaseAckResponse` before any unacknowledged/expiry requirement, while a conflicting retry is `409 ack_conflict`. Only for a first ACK does the handler require matching current instance/generation plus an unexpired unacknowledged lease, then atomically set `acknowledged_at` and public run `provisioning->running`. Wrong instance/generation is `403 lease_owner_mismatch`; expired/stale generation is `409 lease_expired`; reclaimed old leases never return config.

An unacknowledged expired lease is reclaimable with a new lease ID/generation. After three expired generations, the watchdog atomically marks the run `failed` with public generic `simulator_lease_failed`; exact config remains private. Acknowledged leases are final and never leased again. Tests use two concurrent connections to prove one winner, same-request retry equality, reclaim/old-ACK rejection, ACK idempotency, and timeout behavior.

Authorization headers, request IDs if sensitive, and the entire `SimulatorLease` config body are redacted from access/application/error traces; only run ID, lease generation, safe outcome, and duration may be logged. This laptop MVP uses clear HTTP on an isolated local Docker network. The service token does not defend against a compromised host/container; nonlocal or production use requires TLS/mTLS, scoped rotating workload identities, and enforced network policy.

Ordinary application/analytics/reasoning DB roles have private-schema `USAGE/SELECT` revoked. There is no truth/config debug route.

### Post-start simulation command protocol

Public pause/resume/reset/blinded-inject endpoints do not mutate applied simulator state. Each locks the run, requires `expected_version`, validates the applied-state edge, requires no command in `pending|delivered`, allocates `command_version=last_issued_command_version+1`, and atomically inserts `simulation_commands(status=pending)`, a queued `Job`, an audit row, and an outbox item. It sets public `desired_state`/`pending_command_id` and increments resource `version`, but leaves applied `state` and `last_applied_command_version` unchanged. The response is `202 Job`; only later simulator ACK can report success.

```text
SimulationCommandType = pause | resume | reset | activate_blinded_fault
SimulationCommand = closed {
  command_id:string, run_id:string, command_version:integer,
  command_type:SimulationCommandType,
  desired_state:paused|running|reset|null,
  status:pending|delivered|applied|failed|timed_out,
  created_at:Rfc3339Utc, first_delivered_at:Rfc3339Utc|null,
  delivery_attempts:integer, acknowledged_at:Rfc3339Utc|null,
  safe_failure_code:string|null, job_id:string
}
```

Valid issuance edges are applied `running -> pause`, `paused -> resume`, `running|paused -> reset`, and `running + mode=blinded_fault -> activate_blinded_fault` (desired state null/state remains running). Injection means only “activate the already leased private blinded-fault configuration”; no exact type, station/site, formula, or schedule appears in the command. Same public idempotency key returns the same command/job. A different command while one is pending/delivered returns `409 command_pending`.

The acknowledged lease holder polls every two seconds on the private Compose network:

```text
POST http://api:8000/internal/v1/simulator/runs/{run_id}/commands/next
Authorization: Bearer {SIMULATOR_SERVICE_TOKEN}
CommandPollRequest = closed {
  simulator_instance_id:string, lease_id:string, lease_generation:integer,
  last_applied_command_version:integer
}
CommandDelivery = closed {
  command_id:string, run_id:string, command_version:integer,
  command_type:SimulationCommandType,
  desired_state:paused|running|reset|null,
  delivery_attempt:integer, ack_deadline:Rfc3339Utc
}
```

Service auth occurs before DB access. A transaction verifies the currently acknowledged, non-revoked lease holder/instance/generation and that the request cursor equals the run's `last_applied_command_version`. It returns only version `last_applied+1`. `FOR UPDATE` prevents concurrent delivery mutation. No next command returns `204`. Same holder retry returns the identical command/version; after a five-second delivery deadline it may redeliver that same command and increment attempt, never skip or issue a later version. Wrong instance/lease is `403 lease_owner_mismatch`; stale/ahead cursor or out-of-order version is `409 command_cursor_mismatch`.

The simulator applies only `local_last_applied+1`, keyed durably in its run state by `(run_id,command_version)`, then ACKs:

```text
POST http://api:8000/internal/v1/simulator/runs/{run_id}/commands/{command_version}/ack
Authorization: Bearer {SIMULATOR_SERVICE_TOKEN}
CommandAck = closed {
  simulator_instance_id:string, lease_id:string, lease_generation:integer,
  command_id:string, outcome:applied|failed,
  observed_state:running|paused|reset|failed,
  safe_failure_code:string|null
}
CommandAckResponse = closed {
  run_id:string, command_id:string, command_version:integer,
  status:applied|failed, public_run_version:integer,
  applied_state:running|paused|reset|failed,
  acknowledged_at:Rfc3339Utc
}
```

ACK ordering is normative: **first**, look up an already terminal command/version and, when command ID, instance, generation, outcome, and observed state match the stored ACK, return the stored `200 CommandAckResponse` even though the command is no longer unacknowledged. A conflicting repeat returns `409 ack_conflict`. **Only then** require current acknowledged lease ownership, nonterminal status, and exact next version.

For `applied`, one transaction marks command/job successful, advances `last_applied_command_version`, updates applied run state (unchanged for injection), clears desired/pending fields, increments public run version, stores ACK/audit, and emits outbox after commit. For `failed`, it marks command/job failed, public run `state=failed,health=failed,failure_code=simulation_command_failed`, clears pending fields, increments run version, audits, and stops the command stream. Pause, reset, and injection are never displayed as applied before this ACK transaction. Resume restarts telemetry only after its ACK returns 200; pause/reset stop generation before ACK; injection activates internally but emits affected telemetry only after ACK 200.

Delivery retries occur at 5 seconds, maximum three attempts and 30 seconds from first delivery. If no terminal ACK, the watchdog atomically marks command/job timed out, run failed with `simulation_command_timeout`, revokes the simulator holder, increments run version, and audits/outboxes; no later ACK is accepted. Command polling refreshes `holder_last_seen_at`; silence over 10 seconds sets health `degraded`, over 30 seconds revokes holder and fails the run. Ingestion quarantines lifecycle/telemetry for a run that is not in applied `running` state (except the single allowed paused/reset lifecycle transition) as `run_not_accepting_events`.

Before the initial lease ACK returns HTTP 200, the simulator MUST publish zero lifecycle, state, telemetry, alarm, transition, or test-result messages. A network timeout/no response may retry the identical lease ACK before expiry; the already-ACK check runs first and returns the same 200. Any received non-200, or local/remote lease expiry, requires immediate in-memory private-config zeroization, run abandonment, and zero publication. This plus single-winner leasing and holder-only commands prevents two simulator instances from operating one run. Tests exercise response-loss retry, non-200/expiry zeroization, two-instance contention, no pre-ACK MQTT, post-revocation quarantine, and no resume telemetry before command ACK.

### Replay contract

`POST /api/v1/simulations/{source_run_id}/replay` is admin-only and requires source `expected_version`, confirmation, and normal idempotency key. Source must be `completed|reset`; a currently active factory run causes `409 run_active`. The truth-service transaction locks source/public truth and factory, copies the same seed, secret-version reference, exact private scenario/formula/schedule/station parameters to a **new private truth row**, creates a new public run with `source_run_id`, new run ID/token, version 1, new globally unique lot/device IDs, optional speed override, and an audit entry. Source is unchanged.

The replay response is the new blinded `SimulationRun`; exact config remains stored only in private truth and is later acquired through the normal lease protocol. A previously revealed source does not reveal the replay. Replay has its own analysis/reveal record. Concurrent replay requests are serialized by the factory lock; idempotency-key retry returns the same new run, while another key receives `409 run_active`. Errors are `404 source_not_found`, `409 stale_version|source_not_replayable|run_active`, or `503 provisioning_failed`; partial copies roll back.

## WebSocket contract

Connect `/api/v1/ws?ticket=<one-use-ticket>`. Client sends closed `{type:"subscribe",channels:string[],last_event_cursor:string|null}`. Authorized channels: `factory.SIM-FAB-01.stations`, `factory.SIM-FAB-01.kpis`, `run.{id}.incidents`, `run.{id}.simulation`, `analysis.{id}`.

```text
WsMessage = closed {
  message_id:string, cursor:string, type:station.updated|kpi.updated|alarm.updated|
    incident.created|incident.updated|simulation.updated|analysis.updated|heartbeat|resync_required,
  occurred_at:Rfc3339Utc,
  resource:closed {kind:string,id:string,version:integer|null}|null,
  summary:closed allowlisted non-truth map,
  simulated:true
}
```

Delivery is at-least-once. Clients deduplicate `message_id`. Gap/`resync_required` means REST refetch. Before reveal, WebSocket serializers enforce the same forbidden-field/value scan and expose run `mode` only.

## Candidate score contract

```text
score = round(0.30*temporal_precedence
            + 0.25*affected_population_match
            + 0.20*statistical_association
            + 0.15*fault_signature_match
            + 0.10*data_quality_score, 4)
```

All components are finite `[0,1]`; weights/version `candidate-score-v1` are immutable and sum to 1. Missing required input produces `INSUFFICIENT_EVIDENCE`, not a partial score. Stable sort is score descending then hypothesis enum.

- `temporal_precedence`: 1.0 when candidate signal precedes outcome within maximum line lag; 0.7 overlapping/plausible; 0.3 indeterminate; 0 when after.
- `affected_population_match`: Jaccard similarity between observed affected population and a public analytical hypothesis signature. It does not read the selected private scenario.
- `statistical_association`: `min(1,abs(Spearman rho)/0.60)*min(1,n/30)`; site hypotheses instead use absolute site-yield gap scaled by 0.25.
- `fault_signature_match`: mean of public hypothesis signature checks, with missing checks as zero.
- `data_quality_score`: `0.40*completeness + 0.30*integrity + 0.20*min(1,n/30) + 0.10*sequence_continuity`.

Score `>=0.75`: `strongly_supported`; `0.50..0.7499`: `possible`; below: `insufficient_evidence`. Only post-reveal comparison can add `confirmed_simulated_ground_truth` outside this candidate object.

```text
Hypothesis = PKG_ALIGNMENT_DRIFT | HANDLER_CONTACT_DEGRADATION |
             HANDLER_THERMAL_INSTABILITY | TESTER_CALIBRATION_OFFSET |
             UPSTREAM_LOT_QUALITY | INSUFFICIENT_EVIDENCE
ComponentName = temporal_precedence | affected_population_match |
                statistical_association | fault_signature_match | data_quality_score
```

## Structured reasoning and local rendering

Providers MUST NOT return free prose. Both adapters return the same closed object:

```text
ReasoningOutput = closed {
  schema_version:"reasoning-output-v2",
  incident_id:string, incident_version:integer,
  analysis_mode:gemini_assisted|deterministic|deterministic_fallback,
  provider:gemini|deterministic, provider_model:string|null,
  leading_hypothesis:Hypothesis,
  leading_score:number[0..1],
  confidence_label:strongly_supported|possible|insufficient_evidence,
  claims:Claim[1..20],
  alternatives:closed {hypothesis:Hypothesis,score:number,evidence_ids:unique string array[1..20]}[],
  recommended_actions:closed {action_code:SafeActionCode,hypothesis:Hypothesis,evidence_ids:string[]}[],
  limitation_codes:(SIMULATED_ONLY|DATA_QUALITY_LIMITED|SAMPLE_SIZE_LIMITED)[],
  verification_status:"pending",
  simulated:true
}

Claim = CandidateScoreClaim | ComponentValueClaim | EvidenceObservationClaim |
        PopulationComparisonClaim | TemporalOrderClaim

CandidateScoreClaim = closed {
  claim_type:"candidate_score", hypothesis:Hypothesis,
  asserted_score:number[0..1], score_version:"candidate-score-v1",
  evidence_ids:unique string array[1..20]
}
ComponentValueClaim = closed {
  claim_type:"component_value", hypothesis:Hypothesis,
  component:ComponentName, asserted_value:number[0..1],
  evidence_ids:unique string array[1..20]
}
EvidenceObservationClaim = closed {
  claim_type:"evidence_observation", hypothesis:Hypothesis,
  evidence_id:string, evidence_value_path:string[1..120],
  asserted_value:number|string|boolean, unit:string|null
}
PopulationComparisonClaim = closed {
  claim_type:"population_comparison", hypothesis:Hypothesis,
  evidence_id:string, evidence_value_path:string[1..120],
  asserted_value:number|string|boolean, unit:string|null
}
TemporalOrderClaim = closed {
  claim_type:"temporal_order", hypothesis:Hypothesis,
  evidence_id:string, evidence_value_path:string[1..120],
  asserted_value:number|string|boolean, unit:string|null
}

SafeActionCode = SIM_INSPECT_ALIGNMENT_TREND | SIM_RECALIBRATE_AND_REPLAY |
                 SIM_ISOLATE_SITE_AND_RETEST | SIM_RECORD_CONTACT_INSPECTION |
                 SIM_VERIFY_CHAMBER_CONTROL | SIM_VERIFY_SOAK_DURATION |
                 SIM_COLLECT_MORE_EVIDENCE
```

Evidence-type compatibility:

| Claim type | Required stored evidence type |
|---|---|
| `candidate_score` | all cited evidence must be owned by that candidate; asserted score/version must equal candidate record |
| `component_value` | cited evidence must include the type matching component (`temporal`, `population`, `association`, `signature`, `data_quality`); value must equal component record |
| `evidence_observation` | any; path/value/unit must exactly match stored allowlisted `value_json` scalar |
| `population_comparison` | `population` |
| `temporal_order` | `temporal` |

The local verifier performs all checks before persistence/display:

1. Strict schema/extra-field rejection; incident ID/version equal requested current version; `simulated=true`.
2. Leading/alternative hypotheses exist in the stored candidate set; leading score/confidence and alternative scores equal stored values; alternatives score no higher than leading. Every alternative has a nonempty evidence-ID set that is a subset of that alternative candidate's stored evidence IDs.
3. Claims contain exactly one `CandidateScoreClaim` for the leading hypothesis, at least one supporting `ComponentValueClaim` for it, and at least one leading-hypothesis `EvidenceObservationClaim|PopulationComparisonClaim|TemporalOrderClaim`. Missing leading coverage is rejection code `missing_leading_claim_coverage`.
4. Each claim's hypothesis exists. Candidate-score claim score/version and component claim name/value exactly equal the stored candidate record; their cited evidence set is a non-empty subset of that candidate's evidence IDs.
5. Every evidence ID is in the brief allowlist, belongs to the same incident/version, and is owned by the referenced candidate when candidate ownership is required.
6. For evidence/population/temporal claims, claim type is compatible with stored evidence type and `evidence_value_path`, asserted scalar, and unit exactly equal the immutable evidence value. Numbers compare at stored six-decimal quantization—no tolerance or provider arithmetic. For component claims, at least one cited evidence record has the component-compatible type.
7. Actions obey hypothesis allowlists: alignment -> alignment/recalibrate; contact -> isolate/contact inspection; thermal -> chamber/soak; insufficient -> collect only. Each action cites compatible evidence from that hypothesis.
8. No exact truth, schedule, forbidden attribution code, unsupported confirmation, raw prose, or unknown identifier appears.

Failure returns `revise|rejected` with machine codes and triggers deterministic fallback for invalid Gemini output. Only `passed` becomes `VerifiedAnalysis`:

```text
VerifiedAnalysis = closed {
  analysis_id:string, incident_id:string, incident_version:integer,
  analysis_mode:string, provider:string, provider_model:string|null,
  leading_hypothesis:Hypothesis, leading_score:number, confidence_label:string,
  claims:Claim[], alternatives:closed structured alternatives[],
  recommended_actions:closed structured actions[], limitation_codes:string[],
  verification_status:"passed", verifier_version:string,
  render:closed {template_version:string, headline:string, claim_sentences:string[], action_labels:string[]},
  created_at:Rfc3339Utc, simulated:true
}
```

`render` is produced only after verification by local versioned templates. The renderer independently rechecks required leading candidate-score, component, and evidence coverage plus alternative evidence subsets; missing coverage fails closed and no prose is stored. It reads stored candidate/evidence values, never provider text. Provider attempts store safe metadata (model, template/schema version, evidence-set hash, latency, token usage if available, fallback reason, response hash), not keys, raw prompt, raw response, private truth, or raw telemetry.
