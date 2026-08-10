# Architecture decision log

## ADR-001 — Local modular monolith

Status: Accepted (2026-08-06)

The MVP uses one FastAPI application for ingestion, traceability, analytics, incidents, reasoning, authentication, and audit. The simulator remains a separately runnable process and the React frontend remains a separate build. This preserves clear module boundaries without operational microservice complexity.

## ADR-002 — Local persistence and container parity

Status: Accepted (2026-08-06)

PostgreSQL is the Docker Compose production-like store. The backend also supports SQLite for fast, dependency-light local tests. Both use the same SQLAlchemy models and contracts; TimescaleDB is excluded from the MVP.

## ADR-003 — Deterministic authority

Status: Accepted (2026-08-06)

Seeded causal simulation and deterministic scoring produce official measurements, KPIs, incident candidates, and recommendations. Gemini may only explain validated aggregate evidence using the same output schema and can never create evidence or control simulation state.

## ADR-004 — Fictional/vendor-neutral model

Status: Accepted (2026-08-06)

The factory (`SIM-FAB-01`), stations, parameters, thresholds, and formulas are fictional. Public companies are contextual inspiration only; the product does not claim equipment access, compatibility, reproduction, affiliation, or endorsement.

## ADR-005 — No OpenAI Agents SDK

Status: Accepted (2026-08-06)

Runtime incident orchestration is implemented with ordinary typed Python modules. There is no demonstrated unmet requirement for an additional runtime agent framework, so the OpenAI Agents SDK is not installed.

## ADR-006 — No Git/GitHub operations

Status: Accepted (2026-08-06)

All work remains on the local filesystem. No Git or GitHub command, account, connector, plugin, API, repository, or metadata is accessed.

## ADR-007 — Blinded simulator truth boundary

Status: Accepted (2026-08-06)

Before an audited reveal, operational surfaces expose only `normal` or `blinded_fault`. Exact fault type, cause, station/site, schedule, and formula configuration are stored only in a separately authorized private truth schema. The simulator obtains private configuration through an authenticated lease on the private Compose network; it publishes nothing before the lease ACK succeeds.

## ADR-008 — Acknowledged cross-process controls

Status: Accepted (2026-08-06)

Pause, resume, reset, and blinded-fault activation create monotonic pending commands. The API does not report them as applied until the current simulator lease holder acknowledges the exact next command version. Timeouts fail closed and late events are quarantined.

## ADR-009 — Global trace identifiers

Status: Accepted (2026-08-06)

Lot and device IDs embed a collision-checked run token, making trace routes globally unambiguous while retaining the simulation run ID as an isolation/filter field.

## ADR-010 — Structured reasoning before prose

Status: Accepted (2026-08-06)

Reasoning providers return typed claims and allowlisted action codes. Local verification checks candidate/component values and evidence ownership/version/type/value before a deterministic local renderer creates human-readable text.

## ADR-011 — Runtime-boundary gate allocation

Status: Accepted (2026-08-06)

The runtime contracts are unchanged, but their validation is aligned with the authoritative build stages. Stage 1 proves the five-service foundation, dependency-aware health, private-route isolation, credential rejection, structured logging, and a fail-closed non-publishing simulator placeholder. Initial transactional lease/ACK is mandatory in Stage 2 before the first vertical-slice event can publish. Post-start command/ACK is mandatory in Stage 3 when simulation controls become operational. This corrects an earlier checklist allocation that put Stage 2/3 behavior into the Stage 1 gate.

## ADR-012 — Terminal trace completion and closed wire validation

Status: Accepted (2026-08-06)

The authoritative TST-02 sequence is `enter -> test.result -> exit`; TST-02 electrical measurements are stored once in the test result rather than duplicated as station telemetry. Device, lot, and run completion is committed only with the terminal completed exit after a validated test result. Public errors use the closed Problem envelope with a request ID and `details` list, while signed events and private lease timestamps use exact UTC milliseconds. Private lease configuration and ACK identity are validated against closed schemas before any publisher can be created.

## ADR-013 - Identity-only simulator recovery state

Status: Accepted (2026-08-06)

The simulator persists only exact holder identity, request identity, publication position, applied command version/state, chunk choice, and a pending command replay record. Exact scenario, formula, fault parameters, schedules, and full private configuration never enter the checkpoint. Before initial ACK, recovery replays the same claim request ID; after ACK, it uses a service-authenticated exact-holder recovery endpoint. The private config exists only in memory long enough to materialize signed normal/configured plans and is then cleared best-effort. The checkpoint directory/file are private service-user objects and atomically replaced with directory fsync on POSIX.

## ADR-014 - Recorded fixed-seed detector calibration

Status: Accepted (2026-08-06)

Stage 3 analytics calibration is accepted only through a truth-separated replay harness: public facts are projected and analyzed before held-out scenario comparison. The first ten-seed-per-scenario run measured 34/40 matches because three normal seeds crossed the site-3 contact detector's 3 milliohm absolute floor. The floor was changed to 8 fictional milliohms, retaining standard-error and consecutive-window safeguards; method identities already incorporate the canonical detector configuration hash. The rerun measured 40/40 matches and zero normal false positives across the same 40 explicit cases. This decision is scoped to the fictional simulator and creates no real-equipment performance claim.

## ADR-015 - Aggregate-only optional reasoning with evidence-hash durability

Status: Accepted (2026-08-06)

The official `google-genai` 2.17.0 SDK is an optional backend-only adapter and is disabled by default. Both providers return `reasoning-output-v2`; deterministic analytics and stored candidate scores remain authoritative. The provider boundary accepts only a closed aggregate brief and has no database, web, tool, code-execution, raw-telemetry, private-truth, or equipment-control capability. `evidence_value_path` is frozen to `/value`; one hosted call cycle permits at most two total transient attempts, while invalid/schema/verification failures fall back immediately. Durable analyses and jobs are keyed by incident ID, incident version, and canonical evidence-set SHA-256; the set is re-hashed under the final incident lock before promotion. Only static local rendering is displayed. Prompt/response bodies and keys are never persisted; safe model/version/hash, bounded latency, allowlisted usage counts, outcome, and fallback codes are audited.

## ADR-016 - Local role security and one-use event streaming

Status: Accepted (2026-08-09)

The local MVP uses four explicit demo roles protected by Argon2id password verification, short-lived strict HS256 bearer tokens, database-backed throttling, and backend-enforced route authorization. Browser WebSocket access uses a separate one-use 60-second ticket; the durable outbox is projected through allowlisted public summaries and cannot subscribe to private channels. Ticket values are redacted before structured logging, and nginx disables access logging for the exact WebSocket route. This is a local interview security model, not an identity-provider or production-network claim.

## ADR-017 - Immutable incident versions with canonical evidence ownership

Status: Accepted (2026-08-09)

Each incident version is a complete immutable operational snapshot. Human notes, transitions, and simulated maintenance advance the optimistic-lock version, clear the cached analysis pointer, and carry only candidate-owned evidence plus accepted-event provenance. Evidence IDs/query hashes and candidate IDs are regenerated from the same canonical target-version identity functions used by deterministic analytics. The analytics writer locks the incident, refuses stale computed versions, and treats a complete current candidate/evidence set as an atomic idempotence boundary. Historical rows are never rewritten or deleted; a later safe mutation can exclude dirty unowned rows while preserving the audit trail.
