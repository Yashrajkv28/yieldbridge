# YieldBridge data dictionary

Every factory, station, lot, device, event, measurement, result, fault, analysis, and maintenance record described here is fictional and simulated. Names, limits, ranges, and formulas are prototype contracts, not equipment specifications or production guidance.

The executable sources of truth are the closed Pydantic models in `packages/contracts` and `apps/api`, plus the ordered PostgreSQL initialization files in `infra/postgres`. This document explains those contracts without replacing them.

## Core identities and enums

| Field | Values or format | Meaning |
|---|---|---|
| `factory_id` | `SIM-FAB-01` | The single fictional factory. |
| `station_id` | `PKG-01`, `PKG-02`, `TST-01`, `TST-02` | Frozen route order: die bond, wire bond, handler, electrical test. |
| `simulation_run_id` | `run_` plus 8 Crockford-Base32 characters | Public isolation boundary for one seeded run. The bootstrap identity is `run_STG2DEM0`. |
| `run_token` | 8 Crockford-Base32 characters | Database-unique token embedded in lot and device IDs. |
| `lot_id` | `LOT-{run_token}-{lot ordinal:04d}` | Globally unique simulated lot identity. |
| `device_id` | `DEV-{run_token}-{lot ordinal:04d}-{device ordinal:04d}` | Globally unique simulated device trace identity. |
| `mode` | `normal`, `blinded_fault` | Public run mode; it never identifies the exact hidden fault. |
| `run.state` | `provisioning`, `running`, `paused`, `completed`, `reset`, `failed` | Applied simulator lifecycle state. |
| `run.health` | `healthy`, `degraded`, `failed` | Watchdog assessment of the simulated runtime. |
| `incident.status` | `open`, `acknowledged`, `monitoring`, `resolved`, `closed` | Audited incident workflow state. |
| `role` | `operator`, `engineer`, `admin`, `auditor` | Backend-enforced local demo role. |
| `site_id` | integer `1..4` | Fictional handler/test site; absent for packaging telemetry. |

All resource versions and event sequence numbers stay within the JavaScript safe-integer maximum, `9,007,199,254,740,991`. Timestamps on the event wire are RFC 3339 UTC with exactly millisecond precision and a trailing `Z`; PostgreSQL stores timezone-aware timestamps.

## Event envelope

Accepted MQTT messages use schema version `1.0` and a closed envelope.

| Field | Type | Contract |
|---|---|---|
| `event_id` | string | Global immutable event identity. |
| `event_type` | enum | `telemetry.measurement`, `station.state_changed`, `station.alarm`, `device.transition`, `test.result`, or `simulation.lifecycle`. Current production runs emit and project telemetry, transitions, results, and lifecycle events; station-state/alarm values are reserved contract members and have no implemented domain projection. |
| `schema_version` | literal | `1.0`. |
| `timestamp` | UTC timestamp | Exact millisecond RFC 3339 form. |
| `factory_id` | literal | `SIM-FAB-01`. |
| `station_id` | station or null | Required for device-scoped events; null for run lifecycle events. |
| `simulation_run_id` | run ID | Must agree with topic, lot, device, and persisted ownership. |
| `lot_id`, `device_id` | strings or null | Supplied together for device-scoped events; both null for lifecycle events. |
| `sequence_number` | non-negative integer | Monotonic within the run/stream identity and safe for JSON/JavaScript. |
| `payload` | object | Validated by the event-type-specific closed model. |
| `simulated` | literal boolean | Must be `true`. |
| `key_id` | string | Identifies the configured local HMAC key. |
| `signature` | base64url string | HMAC-SHA256 over the RFC 8785 canonical JSON form with `signature` omitted. |

MQTT topics follow `yieldbridge/v1/{factory_id}/{station_or_simulator}/{event_type}`. Topic identity must match the envelope. An identical event ID and canonical body is an idempotent duplicate; the same event ID with different content is quarantined as a conflict.

### Payloads

- `telemetry.measurement`: `sample_kind`, exact registered `measurements`, `station_state`, optional `site_id`, and `config_version`.
- `device.transition`: `enter|exit`, route step, exit outcome, optional test-site ID, and positive cycle index. An enter has no outcome; an exit requires one.
- `test.result`: site, six final measurements, test-program version, `pass|fail`, and derived failure-code list. It can originate only from `TST-02`.
- `simulation.lifecycle`: applied lifecycle state, public mode, seed, speed multiplier, and simulator version. It has no station/lot/device identity.

## Telemetry registry

The broad bounds below reject malformed synthetic values; they are not operating limits.

### `PKG-01` — fictional die bonder

| Measurement | Unit | Broad accepted range |
|---|---:|---:|
| `alignment_error_um` | `um` | 0–100 |
| `bond_force_n` | `N` | 0–50 |
| `stage_temperature_c` | `degC` | -20–250 |
| `placement_time_ms` | `ms` | 10–10,000 |
| `vision_confidence` | `1` | 0–1 |
| `vacuum_pressure_kpa` | `kPa_gauge` | -101–0 |
| `cycle_time_ms` | `ms` | 50–60,000 |
| `die_visual_score` | `score_0_100` | 0–100 |

### `PKG-02` — fictional wire bonder

| Measurement | Unit | Broad accepted range |
|---|---:|---:|
| `bond_force_n` | `N` | 0–5 |
| `ultrasonic_energy_au` | `arbitrary_unit` | 0–100 |
| `bond_time_ms` | `ms` | 1–1,000 |
| `loop_height_um` | `um` | 20–1,000 |
| `pull_strength_estimate_n` | `N` | 0–5 |
| `inspection_score` | `score_0_100` | 0–100 |
| `cycle_time_ms` | `ms` | 50–60,000 |

### `TST-01` — fictional test handler

| Measurement | Unit | Broad accepted range |
|---|---:|---:|
| `chamber_temperature_c` | `degC` | -55–200 |
| `socket_contact_resistance_mohm` | `mohm` | 0–1,000 |
| `index_time_ms` | `ms` | 10–30,000 |
| `device_position_error_um` | `um` | 0–500 |
| `jam_count` | `count` | 0–1,000,000 |
| `temperature_soak_time_s` | `s` | 0–3,600 |
| `cycle_time_ms` | `ms` | 50–60,000 |

### `TST-02` — fictional electrical tester

| Measurement | Unit | Broad accepted range |
|---|---:|---:|
| `breakdown_voltage_v` | `V` | 0–2,000 |
| `leakage_current_ua` | `uA` | 0–10,000 |
| `on_resistance_mohm` | `mohm` | 0–5,000 |
| `forward_voltage_v` | `V` | 0–20 |
| `thermal_resistance_c_per_w` | `degC/W` | 0–100 |
| `test_duration_ms` | `ms` | 10–60,000 |

Device-cycle telemetry includes the complete registered set for its station. Packaging telemetry has no `site_id`; test-station telemetry requires one.

## Synthetic final-test rules

The simulator derives public failure codes from full-precision generated values, then publishes measurements rounded to six decimals. Equality at a published rounding boundary is therefore permitted but not forced to fail.

| Failure code | Fictional rule |
|---|---|
| `LEAKAGE_HIGH` | leakage current above 65 `uA`. |
| `ON_RESISTANCE_HIGH` | on-resistance above 65 `mohm`. |
| `BREAKDOWN_LOW` | breakdown voltage below 560 `V`. |
| `FORWARD_VOLTAGE_OUT_OF_RANGE` | forward voltage outside 1.00–1.36 `V`. |
| `THERMAL_RESISTANCE_HIGH` | thermal resistance above 1.25 `degC/W`. |
| `PKG_VISUAL_LOW` | synthetic upstream package-visual rule; when present it is last in stable code order. |

A passing result has no failure codes; a failing result has at least one. The exact hidden scenario is never encoded as an operational failure code.

## Database entities

### Public production and traceability

| Entity | Key fields | Purpose and important constraints |
|---|---|---|
| `factories` | `id`, `name`, `simulated`, `timezone` | Single `SIM-FAB-01` row; `simulated=true`. |
| `stations` | `id`, `factory_id`, `route_step`, `station_type`, `state`, `config_version`, `simulated` | Four fixed route steps; unique factory/step. |
| `products` | `id`, `name`, `version`, `config_json`, `simulated` | Fictional product definition; MVP row is `PROD-SIM-POWER-01`. |
| `simulation_runs` | `id`, `run_token`, `source_run_id`, seed/mode/state/health, scale/speed, version, command versions, timestamps | One active run per factory; replay points to a source but has new identities. Public rows never contain exact hidden fault truth. |
| `lots` | `id`, `run_id`, `product_id`, `ordinal`, status, planned count | Unique run/ordinal; 1–200 devices per lot. |
| `devices` | `id`, `run_id`, `lot_id`, `ordinal`, status, `assigned_site_id` | Unique device within a run/lot and one final route state. |
| `accepted_events` | `event_id`, owner identities, stream/sequence, timestamps, canonical hash, schema/key versions | Immutable accepted receipt; unique run/stream/sequence. |
| `stream_offsets` | `run_id`, `stream_id`, high-water sequence | Transactional sequence diagnostic state. |
| `process_events` | source event, route step, enter/exit, outcome/site/cycle/time | Projection of accepted transitions; one enter and one exit per device/route step. |
| `telemetry` | source event, owner identities, measurement/value/unit/kind/time/quality | One row per accepted measurement; unique source event/name. |
| `test_results` | source event, owner identities/site, six measurements, program, result/codes/time | Exactly one final result per run/device. |
| `simulation_lifecycle_events` | source event, run, state, event time | Accepted pause/reset lifecycle confirmations. |
| `quarantined_events` | receipt time/topic/hash, parseable IDs, reason, redacted excerpt, status | Append-only invalid/conflicting input evidence; raw signatures and full payloads are not returned by public routes. |
| `data_quality_warnings` | run/station/event, warning code/details/time | Accepted-event quality diagnostics such as sequence gaps. |

### Commands, analytics, incidents, and audit

| Entity | Purpose |
|---|---|
| `simulation_commands` | Monotonic pause/resume/reset/blinded-activation request, delivery, holder ACK, and safe failure state. |
| `jobs` | Durable user-visible status for simulation commands and incident analysis. |
| `idempotency_keys` | User/route/key plus request hash and cached response, expiring after the configured operation window. |
| `audit_logs` | Hash-chained decision/security records with actor, resource, request ID, before/after versions, safe details, and prior/current hashes. |
| `outbox_events` | Durable resource-change facts projected into allowlisted public WebSocket hints. |
| `kpi_snapshots` | Versioned `kpi-v1` numerators, denominators, values, grouping, and windows. |
| `anomaly_signals` | Deterministic detector observation, threshold, sample size, query/config, status, and method version. |
| `incidents` | Run-scoped mutable summary with optimistic `version`, status, affected population, and current analysis pointer. |
| `incident_signals` | Version-specific ownership link from an incident to anomaly signals. |
| `incident_evidence` | Immutable narrative-compatible evidence snapshot retained for incident history. |
| `analytical_evidence` | Canonical versioned evidence with owner, metric/value/unit/window/sample/query hash/method. |
| `analytical_evidence_sources` | Accepted-event provenance for each evidence version and pair role. |
| `candidate_scores` | One deterministic hypothesis score and five normalized components per incident version. |
| `correlation_results` | Cached Pearson/Spearman result with explicit window, filters, p-value, sample size, and evidence identity. |
| `incident_comparisons` | Versioned before/after aggregate comparison and evidence references. |
| `maintenance_events` | Append-only simulated decision: post-mutation incident version, station, allowlisted action, notes/outcome, actor, and audit ID. It never commands equipment. |

### Reasoning and authentication

| Entity | Purpose |
|---|---|
| `analysis_attempts` | Provider/mode/model, evidence hash, bounded call count, safe outcome/fallback reason, latency, and optional token-usage counts. No prompt text or credential is stored. |
| `incident_analyses` | Locally verified immutable structured analysis, rendered local explanation, current incident version, and evidence-set hash. |
| `verification_results` | Verifier pass/rejection and structured reason/claim results. |
| `recommendations` | Evidence-cited safe simulated action code linked to a verified analysis. |
| `analysis_job_requests` | Durable one-per-evidence-set analysis request and outbound call-cycle count. |
| `users` | Four local demo identities with Argon2id hashes and backend roles. Plaintext passwords are not stored. |
| `auth_events` | Append-only login/ticket events. Failed identifiers and fingerprints are keyed hashes, not raw values. |
| `ws_auth_tickets` | Hash of a 60-second ticket, user, expiry, and first consumption; trigger-enforced one use. |

### Private schema

Only the `yb_truth` database role may use the `private` schema. The ordinary `yb_app` role has explicit `REVOKE` statements.

| Entity | Purpose |
|---|---|
| `private.simulation_ground_truth` | Exact scenario, true hypothesis, formula/config, schedule, affected station/site, expected measurements, reveal metadata, and blinding-secret version. |
| `private.simulator_leases` | Short-lived claim identity, generation, holder, ACK/revocation, and last-seen state for fail-closed single ownership. |

## Evidence identity and incident versioning

- Canonical evidence identity is the pair `(evidence_id, evidence_version)` and includes one `incident_version` owner when incident-scoped.
- Candidate scores may cite only evidence owned by the same incident/version.
- A note, incident transition, or maintenance decision increments the incident version and clears `latest_analysis_id`.
- In that same transaction, immutable signals, evidence, evidence-source links, and candidate scores are copied to deterministic new identities for the new version. Historical rows are not updated.
- A subsequent analysis must use the current incident version and its evidence-set hash. A stale `expected_version` is rejected.
- A ground-truth reveal requires the run to be complete and the requested analysis to be the current, locally verified analysis for that incident version.

## Authoritative KPI definitions

| KPI | `kpi-v1` definition | No-data behavior |
|---|---|---|
| `overall_yield` | passing final results / all final results | null with `insufficient_data` |
| `first_pass_yield` | passing first/only MVP final results / all final results | null with `insufficient_data` |
| `throughput` | completed results / simulated hours in window | null for zero-duration window |
| `station_utilization` | simulated running seconds / observed simulated seconds | null for zero observed duration |
| `active_incidents` | count in `open`, `acknowledged`, or `monitoring` | zero is available data |
| `site_yield` | passing results at site / all results at site | null with `insufficient_data` |
| `electrical_reject_rate` | results containing any electrical/thermal limit code / all results | null with `insufficient_data` |

Correlations require at least three non-constant paired observations. Pearson and Spearman coefficients are bounded to `[-1,1]`; the two-sided p-value uses a t-test form, with the conventional t approximation for Spearman. Null coefficient/p-value and `insufficient_data` are preserved rather than replaced by invented values.
