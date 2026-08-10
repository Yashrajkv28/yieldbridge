# Stage 0 scope freeze and acceptance checklist

## Objective

Freeze an implementation-ready, vendor-neutral MVP contract for a fully local and fully simulated packaging-to-test traceability, anomaly, root-cause, and incident-management prototype. No production implementation may redefine these contracts silently.

## Frozen product scope

**Pitch:** YieldBridge is a simulated semiconductor digital thread that connects packaging telemetry with downstream test results to identify yield loss, equipment anomalies, and likely causes in real time.

**Four fictional stations:** `PKG-01` die bonder, `PKG-02` wire bonder, `TST-01` test handler, and `TST-02` electrical tester, in that order.

**Exactly three injected scenarios:**

1. `pkg_alignment_drift` -> expected leading hypothesis `PKG_ALIGNMENT_DRIFT`.
2. `handler_site3_contact_degradation` -> expected leading hypothesis `HANDLER_CONTACT_DEGRADATION`.
3. `handler_thermal_instability` -> expected leading hypothesis `HANDLER_THERMAL_INSTABILITY`.

`normal` is a no-fault control, not a fourth fault scenario. Test-program mismatch is not implemented in the MVP.

Before reveal, ordinary runs expose only `mode=normal|blinded_fault`. Exact scenario, cause, affected station/site, formula, and schedule live only in a separately authorized private truth schema and are delivered to the simulator through an authenticated short lease on the Docker-private API route. The scenario contracts above are not ordinary run metadata.

**Runtime:** local Docker Compose where practical; React/Vite web, FastAPI modular monolith, Python simulator, PostgreSQL, and Mosquitto. No GPU, external dataset, real machine, cloud deployment, or Gemini key is required. Gemini remains an optional server-side reasoning adapter and deterministic analytics remain authoritative.

**Views:** Factory Overview, Trace Explorer, Station Detail, Yield Analytics, Incident Workbench, Simulation Control, and Audit/About coverage, with persistent simulated-data labeling and reviewed static English/Japanese core labels.

**Excluded:** real equipment/protocol/network integrations; proprietary behavior/specifications/data; automatic equipment control; production accuracy/readiness claims; LLM training or hosting; Kaggle data; Kubernetes/microservice expansion; external deployment; additional fault scenarios.

No major feature may enter the MVP unless an existing major feature is explicitly removed and the decision is recorded.

## Contract documents

| Document | Frozen responsibility |
|---|---|
| `architecture.md` | Modular-monolith boundaries, runtime/data flow, trust boundaries, invariants, simulated/real boundary. |
| `api-contracts.md` | Signed event envelope/payloads, MQTT topics, HMAC/JCS, idempotency/quarantine, REST/WebSocket, RBAC, candidate and reasoning contracts. |
| `data-dictionary.md` | IDs/enums, units, nominal and broad bounds, database entities/constraints/indexes, KPI definitions. |
| `simulation-assumptions.md` | Addressable seeded noise, exact fictional causal formulas, fault schedules, label derivation, detection assumptions, hidden truth isolation. |
| `wireframes.md` | Three essential screen layouts, states, permissions, simulation disclaimer, core EN/JA labels. |

## Stage 0 measurable acceptance criteria

Each item must be independently inspected. A check means evidence has been recorded in `docs/validation-log.md`; document existence alone is insufficient.

- [ ] The complete authoritative source plan was read without modifying it.
- [ ] A text search of project docs finds the four station IDs and no implemented fifth station.
- [ ] A text search finds exactly the three injected scenario identifiers; `normal` is clearly labeled a control and test-program mismatch clearly out of scope.
- [ ] All operational docs state that equipment/data/thresholds are simulated/fictional and make no affiliation/integration claim.
- [ ] Event contract has strict envelope fields, event/payload types, units, broad bounds, topic mapping, conditional identity rules, and `simulated=true`.
- [ ] HMAC contract specifies the excluded field, RFC 8785 canonical bytes, encoding, algorithm, output encoding, key selection, constant-time comparison, and secret handling.
- [ ] Idempotent duplicate, conflicting event ID, sequence gap, sequence regression, invalid HMAC, unknown schema, topic mismatch, and broad-bound outcomes are unambiguous.
- [ ] Database dictionary covers production identity, raw/derived facts, quarantine, incidents/evidence/scores, reasoning attempts, users, and append-only audit with primary/foreign/unique/index constraints.
- [ ] Device trace invariant links one device/run/lot through four ordered route steps and one final result.
- [ ] Lot/device IDs embed a collision-checked run token and are globally unique; resources/routes retain run ID and enforce token/run consistency.
- [ ] Each required scenario has an explicit fault schedule, direct measurement effect, causal downstream formula, population signature, and intended hypothesis.
- [ ] Final pass/fail codes derive from documented measurement formulas/limits, not arbitrary labels.
- [ ] Pre-reveal MQTT/REST/WebSocket/log/evidence/reasoning/UI schemas expose only `normal|blinded_fault`; exact truth keys/values and `CONTACT_FALSE_REJECT` are rejected by positive allowlists.
- [ ] Public run/private truth are created atomically with no per-run raw token; ordinary roles are denied private access; env-only service credential, internal-only route, constant-time auth, short lease, idempotent retry, concurrency, ACK, expiry/reclaim, timeout, and log redaction are exact and tested.
- [ ] Selector is identical everywhere: HMAC-SHA256 with `BLINDING_SECRET_VERSIONED`, exact UTF-8 prefix plus canonical unsigned seed decimal, big-endian uint256 mod 3 mapping 0=A/1=B/2=C; all golden fixtures pass.
- [ ] Seeded-noise algorithm is draw-order independent and hidden truth is excluded from analytics/reasoning until audited reveal.
- [ ] Candidate score weights total 1.0, every component is defined in `[0,1]`, missing evidence behavior is explicit, and confirmation cannot come from score alone.
- [ ] Gemini and deterministic adapters share a strict no-prose structured-claim schema; verifier checks candidate/component equality, evidence ownership/version/type/value/unit, and hypothesis-action allowlists before local rendering.
- [ ] REST defines closed request/response schemas, enums/nullability/units/empty/error behavior for all screen resources, including simulations current/list/detail, WebSocket ticket, alarms, maintenance, jobs, and mutations.
- [ ] Incident transition graph, roles, route, optimistic locking, atomic audit, and invalid/stale behavior are executable and unambiguous.
- [ ] Authenticated API-authored maintenance is the sole source of truth; no MQTT maintenance event exists.
- [ ] Correlation and incident before/after routes have closed schemas, units, windows, sample sizes, evidence, null/insufficient behavior, and deterministic method versions.
- [ ] Replay creates a new run/token/global IDs, copies seed/exact config only under truth role, remains blinded, uses the normal lease path, is RBAC/concurrency/idempotency audited, and defines all failure semantics.
- [ ] Public pause/resume/reset/blinded-inject atomically issue one monotonic pending simulation command/job/audit and return 202 without changing applied state; only current acknowledged holder receives exact next version and ACK transaction applies state/version/job/audit/outbox.
- [ ] Initial simulator publishes nothing before lease ACK 200; identical already-ACK retry is checked first; non-200/expiry zeroizes config and abandons; split-brain, stale/out-of-order/wrong-instance, retry/timeout/health behavior is fail-closed.
- [ ] Available standalone correlations persist versioned analytical evidence with pair-indexed input/outcome `accepted_events` foreign keys; response evidence ID/version references it, while insufficient results have null evidence.
- [ ] WebSocket delivery/reconnect/deduplication behavior is documented and REST remains the system of record.
- [ ] Factory Overview, Trace Explorer, and Incident Workbench wireframes include loading/empty/error considerations, role-aware actions, data units, and persistent simulation labeling.
- [ ] Simulated-versus-real boundary and concrete real-factory prerequisites are documented.
- [ ] An independent reviewer reports no unresolved high- or medium-severity contradiction across the six contract documents.

## Validation test inventory derived from contracts

These tests are mandatory downstream; names are suggestions, not claims that they already exist.

### Events and ingestion

- `test_valid_signed_event_round_trip`
- `test_signature_changes_when_any_signed_field_changes`
- `test_duplicate_same_body_is_idempotent`
- `test_duplicate_id_different_body_is_quarantined`
- `test_sequence_gap_is_accepted_with_warning`
- `test_sequence_regression_new_id_is_quarantined`
- `test_topic_envelope_mismatch_is_quarantined`
- `test_unknown_schema_and_false_simulated_flag_are_quarantined`
- `test_each_station_measurement_accepts_bounds_and_rejects_outside`
- `test_jcs_golden_fixture_lifecycle_and_nested_telemetry`
- `test_jcs_accepts_2pow53_minus_1_and_rejects_2pow53`
- `test_pre_reveal_mqtt_allowlist_contains_no_exact_truth_or_attribution_code`

### Trace and simulation

- `test_same_seed_config_produces_same_domain_values`
- `test_added_telemetry_channel_does_not_change_existing_draws`
- `test_device_completes_four_station_route_in_order`
- `test_site_assignment_stable_between_handler_and_tester`
- `test_failure_codes_recompute_from_measurements`
- `test_alignment_drift_increases_alignment_and_later_leakage`
- `test_contact_degradation_is_site3_specific_across_lots`
- `test_site3_exposure_boundaries_g39_g40_to_g43_g47_g199`
- `test_thermal_instability_increases_temperature_and_result_variability_across_sites`
- `test_truth_unavailable_to_pre_reveal_service_role`
- `test_public_run_and_private_truth_commit_or_rollback_together_without_run_token_secret`
- `test_selector_golden_seeds_0_2_3_map_to_a_b_c`
- `test_simulator_service_auth_denies_missing_wrong_and_browser_tokens`
- `test_two_simulators_have_one_lease_winner`
- `test_same_instance_request_retries_same_unexpired_lease_config`
- `test_expiry_reclaims_new_generation_and_rejects_old_ack`
- `test_ack_retry_is_idempotent_and_three_expiries_fail_generically`
- `test_internal_lease_header_and_config_are_redacted_and_not_reverse_proxied`
- `test_no_lifecycle_or_telemetry_before_lease_ack_200`
- `test_lease_ack_idempotency_checked_before_unacknowledged_and_expiry_rules`
- `test_non_200_or_expired_lease_ack_zeroizes_config_and_abandons`
- `test_two_instances_cannot_publish_same_run_and_late_events_quarantine`
- `test_global_lot_and_device_ids_are_unambiguous_across_runs`
- `test_public_controls_return_202_pending_without_applied_state_change`
- `test_command_versions_monotonic_and_only_one_pending`
- `test_only_current_acknowledged_holder_gets_last_applied_plus_one`
- `test_command_redelivery_and_identical_ack_are_idempotent`
- `test_command_ack_applies_state_job_audit_outbox_atomically`
- `test_command_stale_out_of_order_wrong_instance_and_conflicting_ack_rejected`
- `test_command_timeout_retry_health_failure_and_blinded_activation_payload`

### Analytics and reasoning

- `test_candidate_score_known_components`
- `test_missing_component_yields_insufficient_evidence`
- `test_score_cannot_confirm_cause`
- `test_each_fixed_scenario_leads_with_expected_hypothesis`
- `test_normal_controls_record_false_alarms_without_truth_leakage`
- `test_reasoning_rejects_invented_or_cross_incident_evidence_id`
- `test_reasoning_rejects_confidence_above_deterministic_label`
- `test_reasoning_rejects_candidate_or_component_value_mismatch`
- `test_reasoning_rejects_wrong_evidence_owner_version_type_value_or_unit`
- `test_reasoning_rejects_hypothesis_action_mismatch_and_free_prose`
- `test_reasoning_requires_leading_score_component_and_evidence_claims`
- `test_every_alternative_has_nonempty_candidate_owned_evidence_subset`
- `test_local_renderer_uses_verified_stored_values_only`
- `test_gemini_disabled_returns_valid_deterministic_contract`
- `test_mocked_invalid_gemini_response_falls_back_and_is_audited`
- `test_pre_reveal_rest_ws_logs_evidence_prompts_and_ui_have_no_truth_leakage`
- `test_operational_results_never_contain_contact_false_reject`

### Security, UI, and API

- Parameterized role matrix tests for every protected endpoint.
- JWT expiration/invalid issuer, login rate limiting, note length/escaping, idempotency-key conflict, and stale incident version tests.
- Ground-truth reveal requires a stored analysis, an authorized role, explicit confirmation, and an audit record.
- Incident transition parameter tests cover every allowed edge/role and every forbidden/skipped/self edge, stale version, exact version increment, rollback, audit, and outbox-after-commit behavior.
- Maintenance can be created only through the authenticated API, is allowlisted/versioned/audited, and cannot be ingested from MQTT.
- Correlation and before/after fixtures validate coefficient/delta/evidence plus zero-variance, zero-baseline, insufficient-sample, invalid-window, and unit behavior.
- Available correlation fixtures verify one input and one outcome accepted-event FK at every pair index and composite evidence ID/version; failed transactions leave neither result nor partial source rows.
- Replay tests cover new global IDs, same private values, independent reveal, admin-only access, source/stale/active conflicts, concurrent requests, rollback, idempotency, and safe audit fields.
- WebSocket ticket is one-use/short-lived; unauthorized channel subscription is denied; duplicate messages are safely ignored.
- UI automated checks find the simulation badge/disclaimer in every operational route and distinguish color-independent statuses.
- EN/JA static label tests cover navigation, KPI, state, incident, and action keys with no runtime machine translation.

## Downstream stage gates

Metrics below are acceptance targets until executed. Logs must record exact commands, exit codes, and observed results; never convert a target into a claimed result.

### Stage 1 — Local foundation

- One documented local command starts `web`, `api`, `simulator`, `postgres`, and `mosquitto` with health checks.
- Startup requires no Gemini key and `.env.example` contains empty/non-secret placeholders only.
- API readiness checks PostgreSQL and performs an MQTT protocol handshake; simulator health reflects API and MQTT dependencies; logs are structured and contain no secrets.
- Compose keeps `/internal/v1/simulator/*` off the public web proxy. The Stage 1 lease placeholder rejects missing/invalid service credentials and fails closed without publishing MQTT events; full transactional lease/ACK is a Stage 2 prerequisite.
- Fresh configuration and restart are tested; any host prerequisites/limitations are recorded.
- Independent review finds no high/medium foundation or secret-handling issue.

### Stage 2 — First vertical slice

- Before any event publication, service-authenticated lease/ACK works between separate API and simulator containers, including concurrency, retry, expiry, split-brain prevention, redaction, and zero MQTT messages before ACK.
- One fixed fictional device publishes valid events through MQTT, ingestion persists them, and `GET /api/v1/devices/{globally_unique_id}/trace` returns four ordered completed route steps and one result with consistent run token/run/lot/device identity.
- Automated unit and integration tests cover schema/signature/idempotency and the complete trace.
- Minimal Trace Explorer displays stored API data with units and simulation label.
- A second identical delivery does not duplicate trace rows.
- Independent validation reconstructs the trace directly from stored facts and matches the API.

### Stage 3 — Simulation and deterministic analytics

- Post-start command poll/ACK works only for the current acknowledged holder; public controls stay pending until ACK and health/watchdog failures are observable without truth leakage.
- All four stations emit required measurements within broad bounds in normal fixed-seed runs.
- Same seed/private configuration is reproducible; each scenario equation is tested against expected trends, exact schedule boundary examples, and segmentation through the private evaluation harness.
- Each exact scenario runs across at least ten recorded fixed seeds through the non-routed private evaluation harness plus normal controls. Ordinary surfaces remain blinded through prediction capture; results include measured detection, leading hypothesis, delay, false alarm, and evidence-reference denominators.
- Official KPI values match hand-computed fixture results; scores expose all five components and version.
- Correlation and incident before/after comparison fixtures match hand calculations, including units and null/insufficient cases; replay preserves private values while issuing new run/global trace IDs and remaining blinded.
- Hidden truth remains inaccessible until prediction capture/reveal; DB permission-denial and event/REST/WebSocket/log/evidence/prompt/UI leakage suites pass.
- Independent reviewer recomputes sampled formulas/scores and finds no arbitrary-label or truth-leak path.

### Stage 4 — Optional Gemini adapter

- `GEMINI_ENABLED=false` is default and disabled mode completes the same reasoning-output contract.
- Mocked valid, malformed, timeout, quota, unsupported-model, invented-evidence, candidate/component mismatch, wrong evidence owner/version/type/value/unit, forbidden action, free-prose, and contradiction cases are tested; invalid cases fall back automatically.
- Backend-only key handling, strict timeout/retries/call limits, cache key, aggregate-only input, schema validation, and attempt audit are verified.
- No real key is required and no raw telemetry history or secret appears in prompts/logs/fixtures/API/UI.
- Independent review rejects any path allowing Gemini to calculate official KPIs, query DB/web, execute code, create evidence, or control simulation.

### Stage 5 — Dashboard, security, and Japanese alignment

- Seven views are usable at laptop width; required wireframe information/actions and empty/loading/error states are present.
- Simulation controls offer only normal/blinded mode before reveal and do not expose exact scenario, causal station/site, formula, or schedule.
- Simulation control displays applied state separately from pending desired command/job and never reports pause/resume/reset/injection complete before ACK.
- Auth, Argon2id, backend RBAC, signed-event validation, duplicate handling, quarantine, optimistic versions, and append-only audit pass automated tests.
- Operator/auditor/admin/engineer UI differences mirror—not replace—the API matrix.
- Every operational screen labels data/equipment simulated; no company logo or endorsement claim exists.
- Static EN/JA core strings pass key-completeness review, and accessibility checks cover keyboard focus, names, contrast, non-color status, and responsive layout.
- Independent security/UX review has no unresolved high/medium finding.

### Stage 6 — Final validation and presentation

- Unit, integration, and end-to-end suites run successfully with exact summaries recorded.
- All three scenarios and normal controls run at fixed seeds via the private evaluator; predictions are captured from blinded operational data before ground-truth comparison and only measured results are reported.
- A completely fresh local startup and Gemini-disabled fallback are demonstrated from written instructions.
- Malformed mocked Gemini, quarantine/replay, RBAC, secrets scan, accessibility, responsive layout, and simulation disclaimers are rechecked.
- README, architecture, data dictionary, security model, demo script, build status, validation log, decisions, and model-neutral handoff are complete.
- A timed three-minute demonstration completes reliably without external services.
- Independent final review has no unresolved high/medium defect; known low issues and limitations are recorded.

## Contract change control

A contract change must state reason, affected documents/code/tests, migration/backward-compatibility impact, and validation evidence in `docs/decisions.md`. Changes to the four stations, three scenarios, HMAC canonicalization, causal formulas, score weights, reasoning schema, hidden-truth isolation, or role matrix require lead-engineer approval and re-run of affected gates.

## Known contract risks for implementation review

- RFC 8785 number canonicalization must use a conforming library or cross-language golden fixtures; ad-hoc `sort_keys` serialization is not equivalent.
- PostgreSQL cannot express every route-order or cross-table evidence-ownership rule as a simple check constraint; transactional services plus integration tests are required.
- Positive allowlists and forbidden-value scans are required at every operational serialization boundary; field-name-only redaction is insufficient.
- The private truth connection and service-credential lease path add credential/transaction complexity; local clear HTTP is acceptable only inside the isolated Compose network and production would require TLS/mTLS and workload identity.
- Formula coefficients intentionally make demo faults visible and require seed-batch validation for adequate but nontrivial signal; changing them invalidates evaluation baselines.
- Japanese strings are a draft core set and need fluent review before claiming reviewed localization.
- Docker/MQTT availability and local resource limits remain unverified until Stage 1 commands run.

## Validation notes for the runtime boundary

- Stage 1 validation log must record separate API/simulator container IDs, proof the internal route is absent from the public proxy, missing/invalid service-auth status, simulator dependency health, MQTT protocol readiness, and MQTT publication count from the placeholder (required zero).
- Stage 2 lease validation must record concurrent lease winner count, initial ACK response-loss retry, expiry/zeroization behavior, and MQTT message count before ACK (required zero).
- Stage 3 command validation must record public 202 response/job, pre-ACK applied state, issued/applied command versions, delivery attempts, ACK outcome, post-ACK state/version, audit/outbox IDs, and MQTT behavior for pause/resume/reset/blinded activation.
- Timeout/split-brain validation must record DB-time deadlines, holder health changes, config-zeroization assertion, rejected old ACK/status, late-event quarantine count, and confirmation that no second instance published the run.
- Correlation validation must record evidence ID/version, coefficient/p/sample size, pair count, and exact count of input/outcome accepted-event references; insufficient fixtures must record null evidence and zero source rows.
