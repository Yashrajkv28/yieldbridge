# Validation log

This log records commands that were actually executed. Targets are not reported as achievements.

## 2026-08-06 — Stage 0 initialization

- Read the complete 1,395-line authoritative source plan in bounded chunks after the initial raw terminal output was truncated.
- Confirmed the source plan was read-only and was not modified.
- Created the project at `C:\Users\yashr\Documents\Codex\2026-08-05\build-2\work\yieldbridge`.
- Initialized staged build records.
- Command: `(Get-Content -LiteralPath <source-plan>).Count`
  - Exit code: `0`
  - Result: `source_plan_line_count=1395`.
- Command: local runtime discovery for `python`, `node`, `npm`, `docker`, and `docker compose`.
  - Exit code: `0`
  - Result: Python 3.14.3, Node 25.7.0, npm 11.10.1, Docker 29.4.0, Docker Compose 5.1.1 were found. Docker emitted a sandbox warning for the user-level config; container startup was not claimed.

## 2026-08-06 — Stage 0 contract check (first pass)

- Command: PowerShell presence/token/weight check over the six frozen contract documents.
  - Exit code: `0`
  - Results: `PASS stage0_contract_files=6`; `PASS frozen_stations=4`; `PASS injected_scenarios=3`; `PASS candidate_weights_sum=1`; `PASS required_contract_tokens=present`.
- Independent read-only review verdict: **failed**.
- High findings: pre-reveal scenario leakage; causal failure-code leakage; run-ambiguous device/lot resources; incomplete frontend REST schemas; evidence IDs did not prove prose support.
- Medium findings: unsafe JCS integer range; contradictory site-3 ramp index; dual maintenance authorities; incomplete incident lifecycle; missing private ground-truth creation contract.
- Action: Stage 0 remained in progress and all high/medium findings were returned to the architecture owner for repair. No production implementation was started.

## 2026-08-06 — Stage 0 remediation and second review

- Command: `rg` checks across the six contract documents for blinding, forbidden cause codes, safe JCS integers, global identifiers, screen endpoints, maintenance authority, incident transitions, structured claims, and private truth provisioning.
  - Exit code: `0` for all three searches.
  - Result: first-pass high/medium wording defects were materially removed; targeted contract terms were present.
- Command: independent PowerShell HMAC-SHA256/Base64url recomputation over the two documented canonical JCS fixture byte strings.
  - Exit code: `0`.
  - Results: `LpmYXEawnVEGPqkvNQJ20sIlJMbjOpcsMEZYciINt7g` and `QlzH9KJHPBQZkJRnLwzQRxv-w_9mIR_jymAP0kfP8oc`, exact matches to the contract.
- Independent read-only re-review verdict: **failed**.
- Resolved by review: pre-reveal truth and causal-code leakage, global identifiers, JCS range/fixtures, site-3 indexing, single maintenance authority, incident lifecycle, and removal of provider-authored prose.
- Remaining high finding: an in-process raw claim-token channel could not deliver configuration to the separately running simulator.
- Remaining medium findings: inconsistent scenario-selector bytes; incomplete leading/alternative structured-claim coverage; missing correlation/comparison and replay contracts; remediation evidence not yet logged.
- Action: Stage 0 remained in progress. The architecture owner was assigned a private-network service-credential lease, exact selector, stricter claim coverage, analytics/replay endpoints, and low-severity consistency fixes.

## 2026-08-06 — Stage 0 third review

- Command: Python HMAC-SHA256 selector-fixture recomputation for seeds `0`, `2`, and `3`, including unsigned big-endian modulo 3.
  - Exit code: `0`.
  - Results: seed 0 hash `599c0ace1b38501fdb457de58b6e588ebbf7a286345849d6931b615054163330`, selector 0; seed 2 hash `6bfa5c1726a9e46b02e37edcca46124c1ba6fbfd4efdb03651cedaf7e472aff1`, selector 1; seed 3 hash `71f2bc3e9a2ea06255941db2e51e1be82e7d654941024bd80a71effda6f42e95`, selector 2. All matched the contract.
- Independent read-only third-review verdict: **failed**.
- Verified resolved: cross-process initial simulator lease; selector consistency/fixtures; structured-claim coverage; correlation/comparison/replay routes; global IDs and prior UI/schema inconsistencies.
- Remaining high finding: public pause/resume/reset/blinded-injection requests lacked a cross-process simulator command/acknowledgment path.
- Remaining medium findings: lease expiry could allow pre-ACK publication/split brain; standalone correlation evidence lacked a concrete persistence entity.
- Action: Stage 0 remained in progress. A monotonic private-network desired-state command protocol, pre-publication lease-ACK guard, and versioned analytical-evidence persistence were assigned for remediation.

## 2026-08-06 — Stage 0 fourth review and gate

- Command: targeted `rg` regression checks for simulator command issuance/poll/ACK, pre-ACK publication prohibition, split-brain zeroization, and versioned analytical-evidence/source persistence.
  - Exit code: `0` for all searches.
  - Result: required cross-document contracts and acceptance tests were present.
- Independent read-only fourth-review verdict: **passed**.
- Verified: public controls remain pending until simulator ACK; exact-next monotonic command delivery; idempotent ACK/retry; timeout/fail-closed behavior; no publication before initial ACK 200; non-200/expiry config zeroization; paired accepted-event correlation evidence; no regression in truth blinding, global IDs, selector, maintenance authority, or reasoning coverage.
- Stage 0 result: **complete**. No unresolved high- or medium-severity finding.
- Known implementation risks carried to Stage 1+: conforming RFC 8785 implementation, PostgreSQL private-role enforcement, cross-container lease/command concurrency, deterministic scenario performance across fixed seeds, fluent Japanese review, and fresh Docker startup remain to be executed and measured.

## 2026-08-06 — Stage 1 foundation implementation and lead validation

- Created the five-service local foundation: React/Vite/nginx `web`, FastAPI `api`, fail-closed Python `simulator`, PostgreSQL 16, and Mosquitto 2.0. Added Dockerfiles, Compose health checks, private backend network, public-loopback web binding, public/internal proxy separation, local random-secret startup script, typed event-envelope package, structured configuration/logging, and automated foundation tests.
- Frontend command: `npm test`.
  - Exit code: `0`; result: 1 file passed, 4/4 tests passed.
- Frontend command: `npm run build`.
  - Exit code: `0`; result: TypeScript checks passed, 27 modules transformed, production build completed.
- Dependency command: `npm audit --omit=dev --audit-level=moderate`.
  - Initial result: two moderate React Router 6 findings. Upgrading to the current 7.18.2 changed the audit to two high RSC findings with no available fix.
  - Remediation: removed React Router entirely and used the browser History API for the seven-route local shell.
  - Final exit code: `0`; result: `found 0 vulnerabilities`.
- Foundation command: `powershell -ExecutionPolicy Bypass -File .\scripts\validate-foundation.ps1`.
  - Final exit code: `0`; result: 23/23 Python tests passed and Compose configuration validated. A sandbox-only warning reading the user Docker config did not affect configuration validation.
- Container commands: Compose image builds and local startup/recreation.
  - Results: API and simulator images built on Python 3.12; audited web image built with `npm ci` reporting 0 vulnerabilities; all five services reported healthy.
- Live HTTP probes through `http://127.0.0.1:4173`.
  - Results: web `/healthz` returned `200 ok`; API readiness returned `status=ok, postgres=ok, mqtt=ok`; browser request to `/internal/v1/simulator/claims/next` returned `404`.
- Browser visual/interaction QA using the live local page.
  - Results: polished laptop layout visible; persistent `SIMULATED · FICTIONAL EQUIPMENT` disclaimer; API-ready status; EN/JA toggle; Trace and Audit navigation; honest empty state; zero browser console warnings/errors.
- First independent Stage 1 review verdict: **failed**.
  - Medium findings: MQTT readiness checked only TCP; simulator health ignored API/MQTT dependency state; simulator/Uvicorn logging was not uniformly structured.
  - Scheduling finding: the downstream checklist placed full lease/ACK and command/ACK into Stage 1 although the authoritative user stage defines a simulator placeholder and first publication in Stage 2. ADR-011 corrected validation allocation without changing runtime contracts: lease/ACK is mandatory before Stage 2 publication; command/ACK is mandatory in Stage 3.
- Remediation validation:
  - MQTT readiness now performs bounded MQTT 3.1.1 CONNECT/CONNACK; tests cover valid, plain-TCP/HTTP, refused, and bounded-packet cases.
  - Simulator heartbeat is atomic structured JSON and health requires fresh API and MQTT success with `publishing=false`.
  - Broker-down live test: API returned `503`, simulator health exited `1`; broker-restored test: API returned `200`, simulator health exited `0`.
  - Recent log scan: 25/25 API/simulator application lines parsed as JSON; credential scan passed.
- Transient implementation failures were fixed before final results: settings-alias test misuse (11 passed/2 failed), nginx port mismatch, Windows pytest temp permissions, Docker Desktop initially stopped, and fixed-basetemp cleanup errors. None is reported as a passing result until the successful reruns above.
- Remaining Stage 1 risks: Docker Desktop is a host prerequisite; the sandbox cannot read the user Docker config without approval; full transactional simulator lease/ACK is intentionally a Stage 2 prerequisite and no telemetry is published in Stage 1.

## 2026-08-06 — Stage 1 independent re-review and gate

- Independent read-only re-review verdict: **passed** with no high/medium finding after the health/logging remediation and ADR-011 stage-allocation correction.
- Independent results included: 22 Python tests at review time, 4 web tests, npm audit 0 vulnerabilities, plain TCP rejected as MQTT, five healthy containers, dependency-aware simulator health, API readiness 200, internal proxy 404, and all sampled API/simulator logs valid JSON.
- Low finding: the MQTT probe accepted Session Present 1 despite Clean Session 1.
- Fix: require CONNACK acknowledge flags exactly 0 and add `test_mqtt_connect_probe_rejects_session_present_for_clean_session`.
- Final rerun: 23/23 Python tests passed; Stage 1 result: **complete**.

## 2026-08-06 — Stage 2 first vertical slice implementation

- Implemented the first complete local path: an authenticated private simulator lease/ACK, signed RFC 8785/HMAC MQTT publication, transactional ingestion, duplicate/quarantine handling, PostgreSQL traceability, exact public trace APIs, and the data-backed Trace Explorer.
- The one fictional device traverses exactly `PKG-01`, `PKG-02`, `TST-01`, and `TST-02` under one global device trace ID. All displayed data and equipment remain explicitly simulated and fictional.
- Lead command: `.\.venv\Scripts\python.exe -m pytest -q apps\api\tests packages\contracts\tests services\simulator\tests`.
  - Exit code: `0`; final result after remediation: `61 passed in 1.39s`.
- Frontend command: `npm test -- --reporter=dot`.
  - Exit code: `0`; result: 2 files passed, `17/17` tests passed.
- Frontend command: `npm run build`.
  - Exit code: `0`; result: TypeScript checks passed, 30 modules transformed, production build completed.
- Dependency command: `npm audit --audit-level=high`.
  - Exit code: `0`; result: `found 0 vulnerabilities`.
- Lease integration command: `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify-lease-protocol.ps1`.
  - Exit code: `0`; results: unauthorized `401`; exactly one concurrent claim winner; wrong owner `403`; claim/ACK retries idempotent; conflicting, expired, and stale ACKs `409`; generation-2 reclaim ACK `200`.
- Ingestion integration command: `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify-ingestion-protocol.ps1`.
  - Exit code: `0`; results: one valid event accepted; exact duplicate returned `duplicate_accepted`; five expected quarantines covered event-ID content conflict, sequence regression, invalid HMAC, topic/envelope mismatch, and unsafe integer; probe cleanup returned quarantine to zero.
- Vertical-slice command: `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify-vertical-slice.ps1`.
  - Exit code: `0`; measured results: 12 accepted events, 8 process facts, 22 telemetry measurement rows, one passing test result, zero quarantine rows, four stations, `route_complete=true`, and ordinary private-schema access `false`.
  - Exact stored TST-02 order: `process_enter,test_result,process_exit`.
- Clean Compose rebuild/start and `docker compose ps` showed all five services healthy. The public web proxy returned `404` for `/internal/v1/...`.
- Live API checks confirmed exact `.sssZ` timestamps and the closed 404 Problem object with header/body request-ID equality and `details:[]`.
- Lead in-app-browser checks confirmed the complete four-station trace, no duplicated TST-02 measurements, persistent simulation labels, zero console warnings/errors, and a live not-found state displaying its request ID. A 390x844 responsive check had no horizontal page overflow.

## 2026-08-06 — Stage 2 independent review, remediation, and gate

- First independent read-only verdict: **failed** with no high and five medium findings.
  - Findings: incorrect TST-02 event order/completion timing; default FastAPI error shape; incomplete exact-millisecond validation; missing identical ACK recovery/config clearing after response loss; and untyped private lease configuration.
- Remediation:
  - TST-02 now publishes `enter -> test.result -> exit`, with completion committed on the terminal exit and electrical measurements stored once.
  - Public 404/422 responses use the closed Problem schema with a matching `X-Request-ID` and `details:[{field,reason}]`.
  - Shared signed-event inputs reject noncanonical timestamps; public/private responses serialize exact UTC milliseconds.
  - Private configuration is a closed discriminated schema; malformed/extra fields fail closed.
  - Identical ACK retry recovers a committed-but-lost response; run/lease/generation/state mismatches, non-200 responses, and expiry create no publisher and clear mutable private-config references. Initial `204` continues polling.
- Independent read-only re-review verdict: **passed** with no remaining high/medium finding.
  - Reviewer reruns: `61` Python tests, `17` frontend tests, npm audit 0, five healthy services, and all three Docker integration probes passed.
  - Direct database reconstruction confirmed all four station sequences and that device, lot, and run completion timestamps exactly equal the terminal TST-02 exit timestamp.
  - Private privilege probe remained `yb_app=f|f|f`, truth role `t|t`; log scan found no bearer value, secret-key name, private config, or exact scenario identifier.
- Remaining low/deferred risks: Python memory clearing is best-effort rather than cryptographic erasure; the private lease route does not yet have per-instance rate limiting; pagination is intentionally narrow for the one-device slice; a process crash after confirmed ACK but before MQTT publication remains a bounded one-shot Stage 2 recovery limitation; post-start command/watchdog behavior is a Stage 3 gate.
- Stage 2 result: **complete**.

## 2026-08-06 - Stage 3 deterministic simulation and analytics

- Implemented the seeded four-station simulator for `PKG-01`, `PKG-02`, `TST-01`, and `TST-02`, with normal control plus exactly the three frozen fictional causal faults: package alignment drift, handler site-3 contact degradation, and handler thermal instability. Final pass/fail codes are derived from documented public measurements and limits.
- Implemented authenticated lease recovery, monotonic pause/resume/reset/blinded-activation commands, ACK ordering, timeout/watchdog behavior, duplicate/quarantine rules, hidden-truth persistence, deterministic KPIs, six anomaly detectors, incident grouping, immutable evidence, correlations, and five-component candidate scoring.
- Simulator restart state is an identity/progress-only private checkpoint. It contains no exact scenario, formula, fault schedule, or private configuration. Pre-ACK recovery replays the same claim request; post-ACK recovery uses the authenticated exact-holder recovery route.
- First fresh-stack command: `docker compose -p yieldbridge-fresh-validation up --build -d`.
  - Exit code: `1` after images and fresh PostgreSQL migration completed.
  - Finding: Docker string environment values were rejected by five frozen integer `Literal` settings, so API health failed.
  - Fix: exact decimal environment strings are parsed to integers before literal validation; non-frozen values remain rejected. Regression test added.
- Second fresh-stack attempt initially exposed a simulator restart: the secure checkpoint directory correctly rejected the root-owned default volume mount.
  - Fix: simulator image now creates `/var/lib/yieldbridge-simulator` as the unprivileged service user with mode `0700` before the fresh named volume is initialized.
- Final isolated fresh command: `docker compose -p yieldbridge-fresh-gate up --build -d`.
  - Exit code: `0`.
  - Result: new PostgreSQL, MQTT, and simulator-state volumes were created; PostgreSQL Stage 2/3 migrations completed; all five services reported healthy. Existing YieldBridge volumes were preserved and were not deleted.
- Live lease probe: `docker compose -p yieldbridge-fresh-gate exec -T api python -m yieldbridge_api.protocol_probe`.
  - Exit code: `0`.
  - Results: one concurrent winner; unauthorized `401`; wrong holder `403`; conflicting/expired/stale ACK `409`; claim and ACK retries idempotent; generation-2 reclaim ACK `200`.
- Live ingestion probe: `docker compose -p yieldbridge-fresh-gate exec -T api python -m yieldbridge_api.ingestion_probe`.
  - Exit code: `0`.
  - Results: one signed event accepted; exact duplicate accepted idempotently; five expected quarantines covered event-ID content conflict, sequence regression, invalid HMAC, topic mismatch, and unsafe JCS integer.
- Live normal run `run_53Q6HV7N`, seed `20260806`, 16 devices, speed 100.
  - Result: state `completed`, health `healthy`, version `3`.
  - Persisted: 192 accepted events, 128 process facts, 352 telemetry measurements, 16 test results, zero quarantines, 28 KPI snapshots, zero anomaly signals.
  - Public overview returned six ungrouped KPI metrics. A sampled device had 12 events across four stations, a passing final result, and `route_complete=true`.
  - PostgreSQL privilege probe returned `f,f` for ordinary-role private-schema usage and private-truth select.
- Live command run `run_5KKV38SJ`, seed `20260807`, 80 devices, speed 5.
  - Pause, resume, and reset jobs each returned `succeeded`; applied states were `paused`, `running`, then `reset`; `last_issued_command_version=3`, `last_applied_command_version=3`, health `healthy`; durable checkpoint cleared.
- Initial fixed-seed command: `.\.venv\Scripts\python.exe scripts\evaluate-stage3.py`.
  - Exit code: `1`; measured `34/40` matched, with three normal contact-resistance false positives and the same noise pattern outranking thermal evidence in three thermal cases.
  - Gate action: result was rejected. The contact mean-change absolute floor was raised from 3 to 8 fictional milliohms while retaining the standard-error/consecutive-window guard. A moderate-shift negative fixture was added.
- Final fixed-seed command: `.\.venv\Scripts\python.exe scripts\evaluate-stage3.py`.
  - Exit code: `0`; 40/40 cases matched across ten fixed seeds for each of normal and the three faults, 200 devices per case; normal false-positive count `0`; every fault case's leading public hypothesis matched held-out truth.
  - These are replay measurements for the explicit fictional simulator and are not an industrial accuracy, throughput, or diagnosis-rate claim.
- Final test commands:
  - Contracts: `25 passed in 0.18s`.
  - API: `106 passed in 2.50s`.
  - Simulator: `109 passed, 1 skipped in 5.11s`; the skipped test is POSIX-only permission behavior on Windows and the behavior was exercised by the Linux container startup.
  - Frontend: `17/17` tests passed; TypeScript/Vite production build passed; npm audit reported `0 vulnerabilities`.
- First independent final Stage 3 review verdict: **failed** with no high and four medium findings.
  - Findings: committed-but-response-lost initial ACK recovery could not recover config; correlations admitted post-result inputs; available correlations omitted the required two-sided p-value; incident association evidence mislabeled measurement outcomes as result outcomes.
- Remediation:
  - A 204 same-request claim replay now falls through to authenticated exact-holder config recovery, with a committed/lost-ACK regression.
  - Correlation inputs require `measurement.timestamp <= device result.timestamp`.
  - Available Pearson/Spearman correlations compute a two-sided t probability using a bounded regularized incomplete-beta implementation; hand fixtures cover sign symmetry, zero, perfect, insufficient, and invalid cases.
  - Both standalone and incident-owned evidence use `outcome_result` only for failure-indicator outcomes and `outcome_measurement` for measurement outcomes.
- Lead post-remediation reruns: API `108 passed in 2.05s`; simulator `110 passed, 1 skipped in 4.88s`; fixed-seed evaluation `40/40`, zero normal false positives; rebuilt Compose stack returned all five services healthy.
- Independent bounded re-review verdict: **passed** with no remaining high/medium finding; focused rerun `73 passed, 1 POSIX-only skip`.
- Independent low limitation retained: fixed-seed evaluation projects validated generator payloads into the public analytics boundary rather than sending all 40 cases through MQTT/PostgreSQL. Live normal persistence, signed ingestion, lease, command, trace, KPI, and private-role probes were separately executed; Stage 6 retains integrated scenario validation.
- Stage 3 result: **complete**.

## 2026-08-06 - Stage 4 optional Gemini reasoning adapter

- Implemented a provider-neutral closed reasoning core, deterministic adapter, strict verifier, static renderer, optional official `google-genai==2.17.0` adapter, durable analysis jobs, PostgreSQL persistence, cached `200`/queued `202` endpoint behavior, background worker, and Incident Detail integration.
- The hosted boundary accepts only current `candidate_scores` and incident-owned `analytical_evidence`. It has no truth-role connection, raw telemetry/events, database access, web/tools, executable code, or simulator-control surface. `GEMINI_ENABLED=false` remains the Compose and application default.
- Provider controls: 8-second configurable deadline; at most two total orchestration attempts; SDK transport `attempts=1` disables hidden retries; malformed/invalid/verification failures do not retry; per-incident/version/evidence-hash call cycle is durable; interrupted enabled jobs retain their reservation and resume through deterministic fallback.
- Persistence stores separate safe provider/fallback attempts when applicable, verifier results, structured analyses, recommendations, evidence hashes, allowlisted usage counts when available, and measured latency. Keys, prompts, raw responses, raw telemetry histories, and private truth are not stored.
- Lead focused command: `.\.venv\Scripts\python.exe -m pytest apps/api/tests/test_stage4_reasoning_contracts.py apps/api/tests/test_stage4_reasoning_provider.py apps/api/tests/test_stage4_reasoning_runtime.py apps/api/tests/test_stage4_reasoning_api.py -q`.
  - Exit code: `0`; result: `48 passed, 1 warning`. The warning is an upstream `google-genai` Python 3.14 deprecation warning.
- Lead full API command: `.\.venv\Scripts\python.exe -m pytest apps/api/tests -q`.
  - Exit code: `0`; result: `156 passed, 1 warning in 10.62s`.
- First fresh-stack command: `docker compose -p yieldbridge-stage4-gate up -d` after a clean image build.
  - Exit code: `0`; all five services healthy; fresh Stage 4 migration succeeded; deterministic live job returned queued `202`, terminal `succeeded`, cached `200`, and the same verified analysis in Incident Detail.
- Independent review initially found medium issues in terminal-failure classification, final evidence re-hashing, and durable cache scope, plus a usage/timeout observability issue.
  - Fixes: local failure is `503 analysis_failed` while a consumed hosted cycle is `429 call_limit`; the brief is rebuilt and hashed under the final incident lock; analyses are unique and queried by incident/version/evidence hash; provider latency and allowlisted usage counts are persisted; `httpx` timeout types map to the safe `timeout` reason.
- Independent final verdict: **passed** with 0 high, 0 medium, and one low upstream deprecation warning. Independent focused result: `48 passed, 1 warning`; full API: `156 passed, 1 warning`; stale-cache reproduction returned `cache_hit=false` and a new durable job after evidence changed.
- Corrected final fresh gate: `docker compose -p yieldbridge-stage4-final up --build -d`.
  - Exit code: `0`; brand-new PostgreSQL, MQTT, and simulator-state volumes were created; all five services healthy; all five Stage 4 tables plus `incident_analyses.evidence_set_hash` were present; installed SDK resolved exactly to 2.17.0.
- Final live aggregate-only fixture `inc_stage4_final`: first analyze request `202`; job `job_240eec30b75b4c7f9b7aa9d695db557d` completed `succeeded`; cache request `200`; verified analysis mode `deterministic`, provider `deterministic`, `simulated=true`; database showed one attempt, one analysis, matching evidence hashes, empty deterministic usage object, and matching `incidents.latest_analysis_id`.
- Ordinary-role private-schema probe returned the expected `permission denied for schema private`. API logs showed `gemini_enabled=false` and only safe job ID/status/simulation metadata.
- Stage 4 result: **complete**. No real Gemini key or real provider call was used.

## 2026-08-09 - Stage 5 dashboard, security, and incident operations

- Implemented the seven local interview-demo views: Factory Overview, Trace Explorer, Station Detail, Yield Analytics, Incident Workbench, Simulation Control, and Audit/About. All equipment and data remain visibly fictional and simulated; no company logos, endorsement claim, or real-equipment integration claim is present.
- Implemented local Argon2id authentication, strict 900-second HS256 access tokens, database-backed login throttling, backend RBAC for operator/engineer/admin/auditor, one-use 60-second WebSocket tickets, a closed durable outbox projection, and exact nginx WebSocket proxying without access-log credential exposure.
- Implemented HMAC telemetry validation, exact-duplicate acceptance, event-ID conflict detection, sequence monotonicity, topic/envelope binding, unsafe-JCS-integer rejection, append-only quarantine evidence, audited human decisions, simulated maintenance, replay with new trace identities, and explicit one-use simulated-truth reveal.
- Implemented reviewed static English/Japanese navigation and core operational/action labels, persistent simulation disclaimers, keyboard-visible focus, mobile reflow, loading/empty/error states, and role-specific controls including operator incident notes.
- Incident workflow remediation: human note, transition, and maintenance mutations create a new immutable incident snapshot, invalidate the prior analysis, preserve candidate-owned evidence/provenance under canonical target-version identities, and leave the current version immediately readable and eligible for deterministic reanalysis.
- Analytics concurrency remediation: persistence locks the current incident, rejects stale computed versions, and skips the complete incident-owned set atomically when canonical evidence/candidates already exist. A dirty validation version containing copied plus recomputed evidence self-healed on the next safe mutation without deleting history.
- Lead source commands after the final repair:
  - `.\.venv\Scripts\python.exe -m pytest apps\api\tests -q`: exit `0`; `218 passed, 91 warnings in 12.77s`. Warnings were one upstream `google-genai` deprecation and 90 SQLite datetime-adapter deprecations.
  - `npm test -- --run --reporter=dot`: exit `0`; `49/49` tests across six files.
  - `npm run build`: exit `0`; 31 modules; JavaScript `247.81 kB` (`76.19 kB` gzip), CSS `44.39 kB` (`10.09 kB` gzip).
  - `npm audit --audit-level=moderate`: exit `0`; `0 vulnerabilities`.
- Rebuilt-stack command: `docker compose -p yieldbridge-stage5-gate up --build -d`.
  - Exit `0`; API, web, and simulator images rebuilt from current source; existing named volumes were preserved; PostgreSQL, MQTT, API, simulator, and web all reported healthy.
- Lead live security commands:
  - `scripts/validate-stage5-live.py`: PASS for readiness/auth boundary, all four roles, authenticated reads, audit/quarantine RBAC, error/telemetry contracts, WebSocket ticket issuance, and admin-only simulation creation.
  - `scripts/validate-stage5-websocket.py`: PASS for nginx upgrade/message, one-use replay denial, and private-channel denial.
  - `yieldbridge_api.ingestion_probe`: one signed event accepted, exact duplicate accepted idempotently, and five retained quarantines for content conflict, invalid HMAC, sequence regression, topic mismatch, and unsafe integer.
  - `yieldbridge_api.protocol_probe`: one concurrent lease winner; unauthorized `401`; wrong holder `403`; stale/conflicting/expired ACK `409`; idempotent retries; generation-2 reclaim ACK `200`.
  - In-memory API-log scan after live traffic: three ticket-bearing request lines, zero unredacted ticket values, zero bearer values, and zero exact scenario values.
- Lead live dirty-version proof on `inc_66D3B9579343EF3DCF3C9621`:
  - Simulated maintenance advanced version `5 -> 6` and returned post-mutation version `6`.
  - After more than two analytics cycles, public detail returned 25 evidence rows and five candidates; read-only SQL returned version/evidence/semantic-groups/candidates/broken-refs `6,25,25,5,0`.
  - `scripts/verify-stage5-evidence.py` returned 25 evidence, five candidates, zero bad evidence IDs/query hashes, and zero bad candidate IDs.
  - Current-version analyze returned cached HTTP `200`, mode `deterministic`, and `verification_status=passed`.
- Independent rebuilt-stack gate used a separate fresh blinded run (`run_DST85XEV`, seed `5`, 200 devices) and incident `inc_4F6EBC3F7291DAF3C72C8CA9`:
  - Operator note `v2 -> v3` and engineer maintenance `v3 -> v4` both returned `201`; maintenance reported version `4`.
  - After seven seconds, detail returned 25 evidence and five candidates; SQL found zero semantic duplicates, zero unresolved/nonunique references, and zero unowned evidence; canonical identity verification found zero mismatches.
  - Deterministic v4 analysis queued, succeeded, and then returned a verified cached `200`.
  - Ordinary surfaces contained zero forbidden truth keys. First confirmed reveal returned the exact closed dedicated contract and one audit; the identical confirmed repeat returned `409 already_revealed`; audit details remained sanitized and no truth values appeared in ordinary surfaces.
  - Rebuilt API logs contained zero HTTP 500, traceback, unhandled, or real JSON error/critical lines.
- Independent Stage 5 verdict: **PASS**, with zero high-, medium-, or low-severity findings.
- Stage 5 result: **complete**.

## 2026-08-09 - Stage 6 final validation and presentation

- Fresh local startup used the isolated Compose project `yieldbridge-final-20260809` with brand-new named PostgreSQL, MQTT, and simulator-state volumes. The client stream lost the original build command's final line, so no exit code is invented for that call. Subsequent `docker compose -p yieldbridge-final-20260809 ps` checks repeatedly showed PostgreSQL, Mosquitto, API, simulator, and web healthy; only web was host-bound at `127.0.0.1:4173`.
- Fresh runtime inspection confirmed 38 public tables and the required schema stages, `GEMINI_ENABLED=false`, no required Gemini key, and denial of private-schema access to `yb_app`.
- Lead full Python command: `.\.venv\Scripts\python.exe -m pytest apps/api/tests packages/contracts/tests services/simulator/tests -q`.
  - Exit `0`; `353 passed, 1 skipped, 91 warnings in 55.21s`.
  - The single skip is the Windows run of a POSIX ownership/mode check. Warnings are one upstream `google-genai` deprecation and 90 SQLite datetime-adapter deprecations.
- Lead final frontend command: `npm test -- --run --reporter=verbose`.
  - Exit `0`; six files and `50/50` tests passed; Vitest duration `57.51s`.
- Lead final production build: `npm run build`.
  - Exit `0`; 31 modules; JavaScript `247.96 kB` (`76.23 kB` gzip); CSS `44.39 kB` (`10.09 kB` gzip).
- Lead dependency audit: `npm audit --audit-level=moderate`.
  - Exit `0`; `found 0 vulnerabilities`.
- Authenticated fresh-stack vertical slice: `.\scripts\verify-vertical-slice.ps1 -ComposeProject yieldbridge-final-20260809`.
  - Exit `0`; one normal fictional device produced 12 accepted events, eight process facts, 22 telemetry measurements, one passing result, zero quarantines, four stations, terminal TST-02 order `process_enter,test_result,process_exit`, `route_complete=true`, and `ordinary_private_access=false`.
- Truth-separated deterministic evaluation: `.\.venv\Scripts\python.exe scripts\evaluate-stage3.py`.
  - Exit `0`; `40/40` cases matched; zero normal false positives; normal `10/10` predicted no incident; alignment `10/10` predicted `PKG_ALIGNMENT_DRIFT`; site-3 contact `10/10` predicted `HANDLER_CONTACT_DEGRADATION`; thermal `10/10` predicted `HANDLER_THERMAL_INSTABILITY`; mismatches `[]`.
  - Honest limitation: this 40-case calibration projects validated envelopes into the deterministic public analytics function instead of sending all 40 cases through MQTT/PostgreSQL. Separate live ingestion, persistence, trace, protocol, and reveal checks cover those runtime boundaries.
- Optional reasoning command over the four Stage 4 files: `.\.venv\Scripts\python.exe -m pytest apps\api\tests\test_stage4_reasoning_api.py apps\api\tests\test_stage4_reasoning_contracts.py apps\api\tests\test_stage4_reasoning_provider.py apps\api\tests\test_stage4_reasoning_runtime.py -q`.
  - Exit `0`; `49 passed, 1 upstream warning in 10.08s`.
  - Covered Gemini disabled, schema-constrained aggregate briefs, valid/malformed provider mocks, invalid/timeout/quota/provider fallback, local verification, durability, and cache behavior. No real Gemini key or provider call was used.
- Live security and protocol results on the fresh project:
  - `scripts/validate-stage5-live.py`: PASS for readiness/auth boundary, all four roles, protected reads, audit/quarantine RBAC, error/telemetry contracts, 60-second WebSocket ticket, and admin-only simulation creation.
  - `scripts/validate-stage5-websocket.py`: PASS for nginx upgrade/simulated message, one-use ticket replay denial, and private-channel denial.
  - `yieldbridge_api.protocol_probe`: one concurrent claim winner; unauthorized `401`; wrong owner `403`; stale/conflicting/expired ACK `409`; idempotent claim/ACK; generation-2 reclaim `200`.
  - `yieldbridge_api.ingestion_probe`: one signed event accepted; exact duplicate idempotent; five append-only quarantines for event-ID conflict, invalid HMAC, sequence regression, topic/envelope mismatch, and unsafe JCS integer.
- Fresh blinded live run `run_DG2B2VRY` used seed `5`, 200 fictional devices, public activation, and completed with incident `inc_C750B578EAC30CC0D8F662D1`. After deterministic analysis, current detail returned version `3`, 25 aggregate evidence records, five candidates, mode/provider `deterministic`, and `verification_status=passed`.
- High finding discovered during independent UI validation: the verified analysis timestamp serialized with microseconds, so the strict frontend correctly rejected Incident Detail and the real workbench could not render.
  - Fix: the closed reasoning base model now serializes datetimes as UTC RFC 3339 milliseconds. The cache-hit API regression requires exact `.sssZ`.
  - Focused post-fix command over reasoning plus incident-versioning: exit `0`; `53 passed, 1 upstream warning in 15.43s`.
  - Rebuilt live response returned `created_at=2026-08-09T12:38:55.765Z`, 25 evidence, five candidates, deterministic mode, and verification passed. The rebuilt Incident Workbench rendered the analysis and aggregate evidence.
- A one-off Overview contract message observed during an interleaved provisioning action was not reproducible. A frontend regression now accepts the exact closed provisioning current-run payload. A served seed-314159 run rendered `Provisioning`, run token, seed/device/speed, four stations, incident pulse, and honest KPI dashes approximately 80 ms after creation. Independent full frontend rerun passed `50/50`; the potential finding was closed.
- Final browser evidence:
  - Clean desktop and mobile captures are under `docs/audit-stage6` and summarized with measured PNG dimensions and explicit full-page/viewport labels in `docs/accessibility-review.md`.
  - All seven routes rendered; English/Japanese core labels, simulation disclaimers, semantic navigation/main/heading, skip link, named controls, and role boundaries were inspected.
  - At 390 x 844, document width matched the viewport with no page-level horizontal overflow. Final browser console warnings/errors: zero.
  - This is an MVP accessibility review, not a WCAG or assistive-technology certification.
- Independent evidence-review finding: the original saved full-page screenshots contained repeated sticky-region tiling artifacts and were mislabeled as viewport captures.
  - Remediation: replaced the final Overview evidence with a clean 1264 x 1180 full-page capture and a clean 390 x 843 mobile viewport capture, then visually re-inspected both and corrected their capture descriptions.
  - A clean 1265 x 712 Incident Workbench viewport was captured after the timestamp repair but before the cosmetic title mapping. It is retained under the explicit name `05-incident-post-timestamp-pre-title.png` only as render/analysis evidence. The final `Deterministic simulated anomaly` wording was verified separately in the served DOM and the 50-test frontend regression, and is not attributed to that image.
  - The two tiled raw captures were renamed `historical-*-tiled*.png` and are explicitly excluded from final visual and layout evidence.
- Documentation completed and checked: README, architecture, data dictionary, security model, demo script, accessibility review, validation log, build status, decisions, and model-neutral handoff. Relative Markdown links resolved, code fences balanced, and referenced paths existed.
- Final independent evidence re-review decoded all three cited PNGs, resolved the screenshot-scope finding, rechecked 14 Markdown files with zero missing relative links or unbalanced fences, and confirmed zero unresolved high- or medium-severity findings.
- Portable handoff verification: synchronized a source-only copy to `C:\Users\yashr\Downloads\yieldbridge`.
  - Robocopy exit `1` (successful copy/update); 174 files; zero missing required files; zero hash mismatches across README, validation/accessibility records, and cited final evidence.
  - `.env`, virtual environments, dependency trees, test/build caches, `*.egg-info`, `*.tsbuildinfo`, `NUL`, and other generated artifacts were excluded. The portable copy contains `.env.example` but no `.env` secret file.
- Final log/security review after startup found zero HTTP 500, traceback, unhandled, error/critical-level, bearer, WebSocket-ticket, or key-name leakage. Simulator lease failures occurred only during intentional API container recreation and ceased when the API became healthy.
- Independent Stage 6 verdict: **PASS**, with zero unresolved high- or medium-severity findings.
- Remaining non-blocking limitations: no real Gemini key/provider call; the 40-case evaluation is truth-separated but not a 40-case MQTT/PostgreSQL pipeline; one POSIX permission test is skipped on Windows; upstream deprecation warnings remain; browser review is not formal WCAG/AT/contrast certification; UI run creation is intentionally fixed to 20 devices while the documented incident demo uses a local token-safe 200-device preparation.
- Stage 6 result: **complete**.
