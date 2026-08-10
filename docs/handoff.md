# YieldBridge model-neutral handoff

This handoff is intended for any future engineer or reviewer without access to the development conversation. It describes the local system, invariants, operating procedures, validation sources, known limitations, and safe repair order.

## Identity and non-negotiable scope

- Product: YieldBridge local MVP.
- Current build workspace at the time of this handoff: `C:\Users\yashr\Documents\Codex\2026-08-05\build-2\work\yieldbridge`.
- The folder may also be copied to `C:\Users\yashr\Downloads\yieldbridge`; all runtime commands are relative to the project root.
- Authoritative source plan, read-only: `C:\Users\yashr\Documents\Codex\2026-08-05\if\outputs\new plan.md`.
- Do not modify the source plan.
- Do not use GitHub, GitHub plugins/connectors/APIs, or any `git` command for this project. Ignore any existing `.git` metadata. Work only on the local filesystem.
- Do not deploy externally unless the owner explicitly changes scope.
- Do not install or introduce the OpenAI Agents SDK without the explicit unmet-runtime-requirement and approval process in the source plan.

Everything presented as manufacturing data is fictional and simulated. YieldBridge does not connect to, reproduce, or imply endorsement by Shibuya Corporation, TESEC Corporation, or any real vendor/equipment. It has no real PLC, SECS/GEM, OPC UA, GPIB, RS-232, factory-network, or machine-control integration.

## Where authoritative status lives

- `docs/build-status.md`: stage state and remaining work.
- `docs/validation-log.md`: only source for commands actually run and exact measured results.
- `docs/decisions.md`: architecture decision records and frozen changes.
- `docs/api-contracts.md`: detailed REST/MQTT/internal contracts and acceptance criteria.
- `docs/simulation-assumptions.md`: causal formulas, selectors, seeds, and synthetic limitations.

Do not infer a test pass from this handoff or README. If a result is absent from `docs/validation-log.md`, execute the relevant command and record the observed output before claiming it.

## System map

| Component | Path | Runtime responsibility |
|---|---|---|
| Shared contracts | `packages/contracts` | Closed event models, station/measurement registry, canonical JSON signing, private simulator wire models. |
| Simulator | `services/simulator` | Seeded four-station state machine, causal formulas, lease/command ACKs, signed MQTT publication. |
| API | `apps/api` | FastAPI modular monolith for auth, ingestion, traceability, deterministic analytics, incidents, optional Gemini, simulation orchestration, WebSocket, audit, and quarantine. |
| Web | `apps/web` | React dashboard with runtime response validation, seven views, role-aware controls, simulation disclaimers, and static EN/JA labels. |
| PostgreSQL | `infra/postgres` | Ordered schemas, public/private roles, immutable facts/evidence/analysis, audit, auth, commands, and maintenance. |
| MQTT | `infra/mosquitto` | Docker-private Mosquitto broker. |
| Orchestration | `docker-compose.yml` | `postgres`, `mosquitto`, `api`, `simulator`, and `web`; only web publishes a host port. |

The browser entry point is `http://127.0.0.1:4173`. Nginx proxies public `/api/v1` routes, handles the exact WebSocket upgrade path, and blocks `/internal/v1`. The backend Docker network is internal.

## Frozen production model

Fictional route:

1. `PKG-01` — simulated die bonder.
2. `PKG-02` — simulated wire bonder.
3. `TST-01` — simulated four-site test handler.
4. `TST-02` — simulated electrical tester and final result.

Hidden scenarios:

1. `pkg_alignment_drift` → `PKG_ALIGNMENT_DRIFT`.
2. `handler_site3_contact_degradation` → `HANDLER_CONTACT_DEGRADATION`.
3. `handler_thermal_instability` → `HANDLER_THERMAL_INSTABILITY`.

Public mode is only `normal|blinded_fault`. Exact scenario/config/schedule stays in `private.simulation_ground_truth` until a deliberate, authorized, one-time reveal after a completed run and current verified analysis.

## Critical invariants

1. `simulated` is always literal `true` on accepted operational contracts.
2. Every device follows `PKG-01 → PKG-02 → TST-01 → TST-02`; no inferred missing event is inserted.
3. The simulator cannot publish before its initial lease ACK succeeds.
4. MQTT messages are RFC 8785 canonicalized and HMAC-SHA256 signed. Invalid/conflicting/out-of-contract inputs are quarantined and excluded from projections and analytics.
5. Accepted events are immutable; exact duplicate delivery is idempotent.
6. Deterministic Python owns official KPI, signal, evidence, candidate, and diagnosis values.
7. Gemini is optional, disabled by default, sees aggregate incident briefs only, has no tools/database/raw histories/private truth, and must pass local verification. Every failure path uses the deterministic contract.
8. Candidate evidence belongs to the same incident/version. A note, transition, or maintenance decision increments the incident version, clears the previous current analysis, and atomically creates a new immutable evidence/candidate snapshot for that version.
9. `MaintenanceEvent.incident_version` is the post-mutation version. Maintenance is an audited simulated record, never a machine command.
10. Reveal requires a completed run and the current analysis ID/version with verification status `passed`; it does not rewrite the stored prediction.
11. REST is authoritative. WebSocket messages are durable-outbox hints with allowlisted scalar summaries, cursor/resync, and heartbeats.
12. All protected mutations are backend-authorized and audited.

## Local startup and credentials

From the project root:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-local.ps1
```

This creates `.env` if absent and fills empty required secrets. It preserves non-empty existing values and starts Compose. No GPU, external dataset, Gemini key, or real equipment is required.

Local demo users are `operator`, `engineer`, `admin`, and `auditor`. They share the `AUTH_DEMO_PASSWORD` value in `.env`; the database stores Argon2id hashes only. Never print or copy this value outside the laptop.

Health:

```powershell
docker compose ps
docker compose exec api python -m yieldbridge_api.healthcheck
docker compose exec simulator python -m yieldbridge_simulator.healthcheck
```

Safe stop/restart preserving data:

```powershell
docker compose down
docker compose up --build -d
```

Compose volumes hold PostgreSQL, MQTT, and simulator checkpoint state. Removing volumes is destructive. Do not use a volume-removal command during repair unless a fresh data reset is explicitly wanted and any needed evidence has been backed up.

## Role behavior

| Action | Operator | Engineer | Admin | Auditor |
|---|:---:|:---:|:---:|:---:|
| Read operational, trace, KPI, incident, maintenance data | Yes | Yes | Yes | Yes |
| Acknowledge open incident | Yes | Yes | Yes | No |
| Other allowed incident transitions | No | Yes | Yes | No |
| Add incident note | Yes | Yes | Yes | No |
| Analyze current incident version | No | Yes | Yes | No |
| Record simulated maintenance | No | Yes | Yes | No |
| Create/control/replay run | No | No | Yes | No |
| Reveal completed current verified analysis | No | Yes | Yes | Yes |
| Read audit/quarantine | No | No | Yes | Yes |

The frontend reflects these permissions but is not the enforcement boundary.

## Incident evidence and repair-sensitive versioning

The current incident detail joins:

- the `incidents` summary/version;
- current-version `analytical_evidence` and `analytical_evidence_sources`;
- current-version `candidate_scores`;
- `latest_analysis_id` only when its incident version matches;
- allowed state transitions.

Human mutations use `_copy_incident_snapshot` in `apps/api/src/yieldbridge_api/stage5_operations.py` inside the same database transaction as the incident update. The copy creates deterministic version-specific IDs for signals, evidence, evidence sources, and candidates, while preserving source facts and values. If this function changes, verify all of the following as one chain:

1. note at version N succeeds and returns incident version N+1;
2. detail at N+1 returns evidence/candidates and no stale analysis;
3. maintenance at N+1 records its own `incident_version=N+2`;
4. detail and analysis work at N+2;
5. reveal accepts only the current N+2 verified analysis;
6. a failed copy/mutation rolls back incident, audit, outbox, and maintenance together;
7. historical N and N+1 evidence remains immutable.

Do not “fix” a missing current analysis by returning a stale prior analysis or by weakening evidence ownership/version checks.

## Simulation control, replay, and reveal

- The admin creates only `normal|blinded_fault`, seed, scale, and speed. Exact fault selection is private.
- Pause, resume, reset, and blinded-fault activation return `202 Job`. Requested state is not applied state; the simulator lease holder must poll, apply the exact next command version, and ACK.
- Only one command may be pending per run. Wrong holder, stale generation, wrong version, failed outcome, and timeout fail closed.
- Replay accepts a completed or reset source, requires an idempotency key and current source version, creates a new run token and business IDs, and copies private truth only through the truth-role transaction.
- Reveal roles are engineer/admin/auditor, but state/version/analysis/confirmation checks still apply. The response intentionally exposes exact truth only for that deliberate call and includes an audit ID.

## Optional Gemini adapter

Default `.env.example` values:

```dotenv
GEMINI_ENABLED=false
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
GEMINI_TIMEOUT_SECONDS=8
GEMINI_MAX_ATTEMPTS=2
GEMINI_CALL_LIMIT_PER_INCIDENT_VERSION=1
```

Do not request a key in chat and do not expose one to the frontend. Core validation must pass with Gemini disabled and with mocked valid/malformed provider responses. Provider-specific exceptions must remain inside the adapter and map to safe fallback reason codes.

## Validation entry points

Use a Python 3.12–3.14 environment with project development dependencies when running host tests.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\validate-foundation.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\verify-vertical-slice.ps1
python .\scripts\evaluate-stage3.py
python .\scripts\validate-stage5-live.py
python .\scripts\validate-stage5-websocket.py
```

Frontend:

```powershell
Set-Location .\apps\web
npm test -- --reporter=verbose
npm run build
npm audit --audit-level=moderate
```

Run targeted API tests during incident/auth/reasoning repair, then the full suites. Record exact command, exit code, pass/fail counts, warnings, measured scenario output, and limitations in `docs/validation-log.md`.

`scripts/verify-vertical-slice.ps1` is the authenticated live vertical-slice check. It reads the local demo password without printing it, logs in as admin, refuses to overlap an active run, creates a one-device normal run, waits for completion, checks the four-station trace and run-scoped PostgreSQL projections, and verifies that `yb_app` lacks private-schema access. Use `-BaseUrl` and `-ComposeProject` when validating a non-default local stack.

## Three-minute demonstration

Use `docs/demo-script.md`. A fresh volume contains one normal bootstrap device, `DEV-STG2DEM0-0001-0001`, suitable for Trace Explorer. A fault incident needs a larger prepared run because the frozen fault schedules begin near global device ordinal 40; the UI's simple create form currently fixes one lot of 20 devices. The demo guide contains a token-safe local preparation procedure for 200 devices.

## Troubleshooting and safe repair order

### Stack does not become healthy

1. Run `docker compose ps`.
2. Inspect only the relevant service: `docker compose logs --tail 200 api`, `simulator`, `postgres`, `mosquitto`, or `web`.
3. Check `.env` contains non-empty required secrets without printing their values.
4. Rebuild with `docker compose up --build -d`.
5. Re-run health checks and the smallest relevant test before broad validation.

### Login fails

- Confirm `AUTH_DEMO_PASSWORD` is non-empty and at least eight characters.
- A changed demo password is re-hashed into the four users at API startup.
- After repeated failures, wait for the configured throttle window instead of editing `auth_events`.
- A 15-minute session expiry is expected; sign in again.

### Simulation cannot be created

- Check `/api/v1/simulations/current` or Simulation Control. Only one provisioning/running/paused run is allowed.
- Let it complete or use the audited admin reset path. Do not update run state directly in PostgreSQL.
- Inspect job and run safe failure codes; distinguish requested state from applied state.

### Incident action returns `409`

- Refetch incident detail; another mutation changed the version.
- Review the new state/evidence, then submit the current `expected_version`.
- Do not bypass optimistic concurrency.

### Reveal is unavailable

- Confirm the source run is `completed`.
- Confirm the incident has a non-null current analysis with matching incident version and verification `passed`.
- Human notes/maintenance invalidate the former current analysis; analyze again.
- Reveal is intentionally one-time.

### Gemini problems

- Leave `GEMINI_ENABLED=false` for core operation.
- If explicitly enabled, check key/model configuration without logging values.
- Timeout/quota/missing credential/unsupported model/invalid output should produce deterministic fallback, not a failed core workflow.

## Known limitations

- Laptop-local HTTP and shared secrets; no TLS/mTLS or hostile-host isolation.
- Four fixed fictional stations, one fictional factory/product, and exactly three frozen fault scenarios.
- Synthetic formulas and limits are not calibrated against real equipment.
- Single PostgreSQL instance, MQTT broker, API process, and simulator; no HA or disaster-recovery target.
- One active run and one pending command per run simplify deterministic ownership.
- Demo accounts share one local password and have no external identity provider or refresh token.
- Audit hashes are locally tamper-evident, not externally notarized.
- WebSocket is polling the durable outbox and emits hints; REST refetch remains required.
- Optional Gemini is hosted when enabled and introduces provider cost/availability/privacy; no real key is necessary for completion.
- UI run creation is intentionally simplified to 20 devices, below fault onset; larger fixed-seed evaluation is prepared through local API/test tooling.
- No real machine adapters, tag dictionaries, production limits, safety logic, calibration, maintenance instructions, plant cybersecurity controls, or industrial performance claims.

## Safe change workflow for a future reviewer

1. Read the immutable source plan and all project docs listed under authoritative status.
2. Restate the affected contract and measurable acceptance criteria.
3. Keep GitHub and all `git` commands out of the workflow.
4. Assign only bounded, non-overlapping work if subagents are explicitly requested.
5. Preserve deterministic analytics and hidden-truth separation.
6. Add or update tests with implementation; never weaken a guard to make a test pass.
7. Run targeted tests, then full relevant suites, live local checks, and an independent review.
8. Fix all high/medium findings, re-run, and record only measured results.
9. Update `docs/decisions.md` for contract changes, `docs/build-status.md` for stage state, and `docs/validation-log.md` for evidence.
10. Preserve this handoff as conversation-independent recovery guidance.

If a requested change requires credentials, deployment, a new real integration, GitHub, or a materially broader architecture, stop and ask the owner rather than inferring permission.
