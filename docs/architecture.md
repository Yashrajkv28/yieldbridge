# YieldBridge MVP architecture

**Status:** Implemented local MVP contract; measured validation evidence is recorded separately in `validation-log.md`.  
**Scope:** Local portfolio prototype; all factories, stations, devices, lots, events, faults, measurements, and results are fictional and simulated.  
**Non-affiliation:** YieldBridge is vendor-neutral and is not affiliated with, integrated with, or an emulator of Shibuya Corporation, TESEC Corporation, or any real equipment.

## Product contract

YieldBridge is a simulated semiconductor digital thread that connects packaging telemetry with downstream test results to identify yield loss, equipment anomalies, and likely causes in real time.

The MVP is a local modular monolith with one independently running simulator. It runs without real equipment, a GPU, an external dataset, or an AI API key. Deterministic analytics are authoritative. Gemini, when explicitly enabled, may explain validated evidence but cannot create evidence, calculate official KPIs, query the database, access the web, execute code, or control even simulated stations.

## Frozen production model

The single fictional factory is `SIM-FAB-01`. Its line contains exactly four stations, in this route order:

| Order | ID | Fictional station | Role |
|---:|---|---|---|
| 1 | `PKG-01` | Die bonder | Places a die and records synthetic alignment, force, temperature, timing, vision, and vacuum measurements. |
| 2 | `PKG-02` | Wire bonder | Records synthetic bond force, ultrasonic energy, geometry, inspection, and timing measurements. |
| 3 | `TST-01` | Test handler | Assigns one of four sites and records synthetic chamber, contact, positioning, soak, jam, and timing measurements. |
| 4 | `TST-02` | Electrical tester | Produces synthetic electrical/thermal measurements and the final pass/fail result. |

The MVP contains exactly three causal fault scenarios:

1. `pkg_alignment_drift`: gradual `PKG-01.alignment_error_um` drift; later devices show increased visual-quality and leakage failures.
2. `handler_site3_contact_degradation`: `TST-01` site 3 contact resistance increases; site-3 electrical rejects rise while other sites remain stable.
3. `handler_thermal_instability`: `TST-01` chamber temperature oscillates; thermal and leakage results become unstable across sites and lots.

Adding another station or fault scenario is out of scope unless an existing one is removed by an explicit scope decision.

The exact scenario, cause, affected station/site, and schedule are **private evaluation truth** until reveal. Every ordinary event, lifecycle message, REST/WebSocket resource, log, dashboard, analytics query, and reasoning brief exposes only `mode=normal|blinded_fault`. An admin can request a blinded fault but cannot select or inspect its exact type before reveal. The exact three scenarios remain documented here as simulator contracts, not as pre-reveal operational fields.

The selector is frozen as `uint256_big_endian(HMAC-SHA256(BLINDING_SECRET_VERSIONED, UTF8("yb-scenario-v1|" + unsigned_decimal_seed))) mod 3`, mapping `0=A`, `1=B`, `2=C`; canonical seed decimal has no sign, whitespace, or leading zero except `0`. Golden selector fixtures are normative in `api-contracts.md` and `simulation-assumptions.md`.

## Runtime topology

```mermaid
flowchart LR
  subgraph Local["One local laptop"]
    SIM["Deterministic simulator\nPython process"]
    MQTT["Mosquitto\nMQTT broker"]
    subgraph API["FastAPI modular monolith"]
      ING["Ingestion + quarantine"]
      TRACE["Digital thread"]
      ANALYTICS["KPI + anomaly analytics"]
      INCIDENT["Incidents + reasoning adapters"]
      AUTH["Auth + RBAC + audit"]
      HTTP["REST + WebSocket"]
    end
    PG[("PostgreSQL")]
    WEB["React/Vite dashboard"]
  end
  GEMINI["Optional hosted Gemini\naggregate brief only"]
  SIM -->|"signed simulated events"| MQTT
  MQTT --> ING
  ING --> PG
  TRACE --> PG
  ANALYTICS --> PG
  INCIDENT --> PG
  AUTH --> PG
  HTTP --> TRACE
  HTTP --> ANALYTICS
  HTTP --> INCIDENT
  HTTP --> AUTH
  WEB <-->|"JSON/JWT + WebSocket"| HTTP
  INCIDENT -.->|"disabled by default"| GEMINI
```

Docker Compose runs `web`, `api`, `simulator`, `postgres`, and `mosquitto`. TimescaleDB is not required. The API modules share one process and one database transaction boundary where appropriate; they are not separately deployed microservices.

## Module ownership and dependency direction

| Module | Owns | May depend on | Must not do |
|---|---|---|---|
| Truth provisioner | Atomic private scenario selection, schedule, service-authenticated simulator lease, reveal/replay comparison | Private DB role/schema, versioned backend blinding secret | Expose truth through ordinary application connection, logs, lifecycle, analytics, or reasoning |
| Simulator | Seeds, station state machines, causal formulas, privately leased configuration, ordered command application, event publication | Shared schemas, MQTT client, Docker-private authenticated lease/command APIs | Publish before lease/command authorization; read DB; publish exact cause/config; make real equipment/network calls; label outcomes independently of formulas |
| Ingestion | Topic/envelope validation, HMAC verification, deduplication, sequence diagnostics, quarantine, persistence | Shared schemas, DB | Repair invalid payloads silently; run analytics in MQTT callback |
| Digital thread | Device/lot trace assembly and route completeness | DB | Infer missing production events |
| Analytics | KPI definitions, anomaly signals, evidence creation, candidate scoring | Read-only trace/query layer, DB writes for derived records | Use Gemini for calculations; overwrite raw events |
| Incidents/reasoning | Incident grouping, deterministic reasoning, optional Gemini adapter, structured-claim verifier, recommendations, version-aware analyses | Stored evidence and candidate scores through ordinary DB role | Query private truth; send raw histories or secrets; invent evidence/prose; control stations |
| API | Versioned transport schemas, pagination, WebSocket fan-out | Application services | Bypass service authorization or expose hidden ground truth by default |
| Auth/audit | Users, JWTs, backend RBAC, append-only decision/security audit | DB | Trust frontend role checks |
| Web | Seven operational views, static EN/JA strings, explicit simulation labels | Public REST/WebSocket contracts | Receive API keys; calculate authoritative KPI or diagnosis values |

Dependency direction is `transport -> application service -> domain -> persistence`. Shared Pydantic models define the server contract; generated or manually mirrored TypeScript types MUST retain enum and nullability semantics.

## Main data flow

1. An admin requests only `mode=normal|blinded_fault`, seed, scale, and speed. In one database transaction the truth provisioner creates the public run and private exact configuration. Exact configuration exists only in private truth storage; no per-run raw token is created or delivered.
2. The separate simulator container uses env-only `SIMULATOR_SERVICE_TOKEN` to call `POST http://api:8000/internal/v1/simulator/claims/next` on the Docker-private network. After constant-time service authentication, a private-role transaction leases the oldest provisioning run to `simulator_instance_id` with request/lease IDs and short expiry, returning exact config only in that response. Same-instance/request retry is idempotent; unacknowledged expiry permits a new generation/reclaim; ACK makes the lease final and run active. Concurrent callers cannot lease the same generation.
3. Each device moves once through `PKG-01 -> PKG-02 -> TST-01 -> TST-02`. Globally unique lot/device IDs include an immutable run token; entry, exit, telemetry, and result events also retain `simulation_run_id`.
4. The simulator serializes an event using the canonical HMAC procedure in `api-contracts.md`, publishes it to MQTT, and never writes application tables directly. Events expose only blinded mode and noncausal measurements/results.
5. Ingestion validates topic, schema, identity relationships, broad bounds, signature, duplicate identity, and sequence order. Accepted events are persisted atomically; invalid events are quarantined with a reason code.
6. Analytics turns accepted facts into KPI snapshots, anomaly signals, and immutable versioned evidence. Standalone correlations persist `analytical_evidence` plus pair-indexed input/outcome accepted-event references; correlation responses reference that evidence ID/version. Candidate scores reference only owned incident evidence and cannot query truth.
7. A reasoning provider returns structured claims/action codes, never final prose. The verifier checks candidate/component values, evidence ownership/version/type/value, and hypothesis-action allowlists; only then does a local renderer create display prose from stored values and static templates.
8. REST returns current snapshots and traces. WebSocket messages are hints to refetch versioned resources, not a second system of record.
9. An operator note, status transition, or simulated maintenance record uses optimistic `expected_version`, increments the incident version, invalidates the earlier current analysis, and atomically carries the immutable evidence/candidate snapshot forward under new deterministic identities. A fresh analysis can therefore cite only the current incident version. Maintenance records store the post-mutation incident version.
10. Ground truth remains inaccessible until an authorized deliberate reveal after a current verified analysis exists on a completed run. A reveal is one-time, deliberate, audited, and does not mutate the earlier diagnosis.
11. Public pause/resume/reset/blinded-inject requests atomically queue one monotonic per-run command and return `202 Job`; applied run state does not change. Only the current acknowledged lease holder polls the Docker-private command route, applies exactly `last_applied+1`, and ACKs outcome. The ACK transaction marks command/job terminal, updates applied run state/version, audits, and publishes outbox. Wrong holder, stale/out-of-order version, or concurrent pending command is rejected.

## Key invariants

- `simulated` is always literal `true`; any false or missing value is quarantined.
- UTC RFC 3339 timestamps are stored as timezone-aware values; event ordering within a station/run is by `sequence_number`, with timestamp as display metadata.
- An accepted event is immutable. Re-delivery of the same event ID and exact canonical body is an idempotent duplicate; the same ID with different content is a security conflict and is quarantined.
- Every final test result belongs to exactly one device, lot, run, handler site, and tester pass through the four-station route.
- Raw telemetry is never rewritten by analytics. Evidence stores its query/window and source event IDs or aggregate definition.
- Lot/device IDs are globally unique because they include the run token; every resource also retains `simulation_run_id` for isolation and filtering.
- Operational test results contain only noncausal measurement-limit codes. `CONTACT_FALSE_REJECT`, exact scenario/cause/schedule fields, and private formula identifiers are forbidden before reveal and removed by response allowlists.
- A diagnosis cannot be `confirmed` from a score or operator note. Confirmation requires an audited revealed simulated ground-truth comparison.
- Incident evidence identity is version-bound. Human decisions never rewrite a prior evidence record; a mutation creates a new incident version and an equivalent, deterministically identified snapshot for that version before the transaction commits.
- Recommendations are observational or simulated actions only. No API contract issues equipment commands.
- Provider outputs do not become incident analyses until strict schema, structured-claim, candidate/component equality, evidence ownership/version/type/value, allowed-hypothesis/action, and contradiction checks pass. Final prose is locally rendered after verification.
- All protected mutations are authorized on the backend and produce an audit record.
- Simulator publishes no lifecycle or production event before its initial lease ACK returns 200. A non-200/expired ACK zeroizes private config and abandons the run. Public controls are pending until command ACK; resume telemetry and injected effects begin only after ACK 200.

## Trust and security boundaries

1. **Simulator to ingestion:** untrusted message boundary despite both being local. HMAC authenticates the demonstration producer; schema validation, replay checks, and quarantine remain mandatory.
2. **Browser to API:** untrusted input boundary. JWT authentication, RBAC, Pydantic validation, output encoding, and database-backed login throttling are enforced server-side.
3. **API to optional Gemini:** outbound, disabled-by-default boundary. Only a validated aggregate incident brief with blinded operational evidence crosses it. `GEMINI_API_KEY` stays in backend environment configuration and is never logged, persisted, returned, or sent to the browser.
4. **Ground truth:** a separate private DB schema and DB role. Only the truth provisioner/reveal/replay comparator and authenticated Docker-private simulator lease handlers have access. The ordinary application/analytics/reasoning connection has explicit `REVOKE` on the private schema and cannot discover exact scenario, cause, station/site, schedule, formula, or config.
5. **Internal simulator lease:** shared service credential is injected only into API/simulator environments; header and config bodies are redacted. The route is not forwarded by the web reverse proxy and is reachable only on the Compose private network. Local HTTP is accepted for the laptop MVP; it is not adequate for a hostile host or production deployment, which would require TLS/mTLS, scoped rotating identities, and network policy.
6. **Public WebSocket:** an authenticated REST call issues a 60-second, one-use ticket. The ticket is consumed on the exact `/api/v1/ws` upgrade route, subscriptions are restricted to public allowlisted channels, messages contain only scalar summaries, and clients use the durable outbox cursor to refetch REST resources or resynchronize.

## Implementation map

| Path | Responsibility |
|---|---|
| `packages/contracts` | Shared event envelopes, measurement registry, canonical signing, and private simulator wire models. |
| `services/simulator` | Addressable seeded random draws, four-station causal simulation, lease/command client, and signed MQTT publication. |
| `apps/api` | FastAPI modular monolith: auth, ingestion, traceability, analytics, incidents/reasoning, simulation orchestration, WebSocket projection, audit, and quarantine. |
| `apps/web` | React dashboard, closed runtime response validators, English/Japanese labels, role-aware controls, and simulation disclaimers. |
| `infra/postgres` | Ordered database initialization, public/private role boundary, immutable evidence/reasoning tables, auth, and operational records. |
| `infra/mosquitto` | Docker-private local MQTT broker configuration. |
| `scripts` | Local startup and bounded validation/evaluation utilities. |
| `docs` | Frozen contracts, decisions, measured validation history, security model, demo guide, and model-neutral handoff. |

## Failure behavior

- MQTT unavailable: simulator retries with a bounded in-memory buffer and exposes degraded health; it does not skip device sequence numbers silently.
- PostgreSQL unavailable: ingestion does not acknowledge application processing; the broker may redeliver. Idempotency makes recovery safe.
- Invalid/replayed event: quarantine it with non-secret reason and payload hash; do not include it in trace/KPI calculations.
- Analytics insufficient sample/data quality: emit `insufficient_evidence`, not a fabricated candidate.
- Gemini disabled/unavailable/invalid: record a safe reason code, invoke the deterministic provider, and return the same reasoning-output schema with `analysis_mode=deterministic_fallback`.
- Private run creation failure: roll back public run and private truth atomically. Lease authentication/transaction failure exposes no config. An unacknowledged expired lease may be reclaimed with a new generation; watchdog exhaustion transitions `provisioning -> failed` generically and never publishes unblinded config.
- Command delivery retries the same version only. Three attempts/30 seconds without ACK, holder silence, failed outcome, or revoked ownership fails the command/job and run, audits/outboxes, stops further commands, and causes ingestion to quarantine late telemetry. This fail-closed rule avoids uncertain split-brain state.
- WebSocket disconnected: REST remains complete; reconnect with `last_event_cursor`, then refetch resources.

## Simulated-versus-real boundary

Implemented here: fictional station state machines; generated identifiers and measurements; local MQTT transport; synthetic causal relationships; local authentication; telemetry HMAC; analytical correlations; incident workflow; optional hosted explanation over aggregates; simulated maintenance records.

Not implemented or implied: real machine drivers; PLC/GPIB/RS-232/SECS-GEM/OPC UA connections; equipment tag maps; production limits; factory identity/time synchronization; machine safety; automatic controls; real calibration or maintenance procedures; industrial accuracy, availability, cybersecurity certification, or production readiness.

A real deployment would require approved adapters, plant network zoning, real tag/unit/limit definition with equipment engineers, device identity reconciliation, clock validation, shadow-mode evaluation, safety/cybersecurity/change-control reviews, and comparison with engineer-confirmed outcomes. None of those are claimed by the MVP.

## Architecture acceptance checks

- The local stack starts without `GEMINI_API_KEY` and without any external equipment or dataset.
- A fixed-seed run produces byte-equivalent canonical events apart from explicitly documented run timestamps/IDs, or exact value-equivalent replay fixtures when IDs/timestamps are fixed.
- One device produces a complete four-station trace through MQTT and PostgreSQL and is retrievable by its device ID.
- Duplicate, conflicting-ID, invalid-HMAC, out-of-sequence, unknown-version, and out-of-bounds cases each have a test with the specified accept/quarantine result.
- All three fixed scenarios cause downstream measurements through the documented equations and rank the intended deterministic hypothesis first across the recorded validation seeds.
- Correlation and incident before/after comparison resources return versioned deterministic statistics with explicit units, windows, sample sizes, null/insufficient-data behavior, and evidence IDs.
- Replay creates a new run token and globally unique lot/device IDs while the truth role copies seed and exact private configuration; the new run remains blinded until its own reveal and is fully audited.
- An unsupported reasoning output and an output with an invented evidence ID are rejected locally.
- Pre-reveal MQTT, REST, WebSocket, logs, evidence, prompts, and UI snapshots contain no exact scenario/cause/schedule, private formula ID, or `CONTACT_FALSE_REJECT`; explicit serialization and leakage tests enforce this.
- The ordinary application, analytics, and reasoning DB roles receive permission-denied on private truth. Lease tests cover invalid service credential, single-winner concurrency, same-request idempotent retry, wrong-instance denial, expired-generation rejection/reclaim, ACK finality, watchdog timeout, and log redaction.
- Initial-ACK tests prove zero MQTT before 200, identical already-ACK retry succeeds before unacknowledged checks, non-200/expiry zeroizes config, and two simulator instances cannot publish one run.
- Command tests prove public 202/pending state, monotonic issuance, current-holder-only polling, exact next-version delivery, idempotent redelivery/ACK, stale/out-of-order/wrong-instance rejection, ACK-driven applied state, timeout/health behavior, and blinded injection payload.
- Golden RFC 8785 signing fixtures pass in both publisher and consumer implementations, and integers above `2^53-1` are rejected before signing/parsing.
- `operator`, `engineer`, `admin`, and `auditor` permissions are tested at the API layer.
- Every operational screen contains a persistent simulated-data label and no company logo or endorsement claim.
