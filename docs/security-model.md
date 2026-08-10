# YieldBridge security model

## Scope and assumptions

YieldBridge is a local portfolio prototype for fictional manufacturing data. The security design protects the integrity of its demonstration boundaries: browser authentication, signed simulated telemetry, private synthetic ground truth, provider credentials, versioned decisions, and secret-safe logs.

It is not a production security architecture. The model assumes a trusted laptop owner, a current Docker Desktop installation, and no hostile administrator on the host. It does not claim plant-network isolation, industrial identity management, safety certification, hardware-backed keys, high availability, or defense against a compromised host or container runtime.

## Trust boundaries

| Boundary | Controls | Residual limitation |
|---|---|---|
| Browser → web/API | Loopback-only host binding, bearer JWT, backend RBAC, closed Pydantic requests/responses, request IDs, safe error bodies | Local HTTP, demo accounts, and browser session storage are acceptable only for the laptop MVP. |
| Simulator → MQTT ingestion | RFC 8785 canonical JSON, HMAC-SHA256, key ID, strict schema/topic/identity validation, sequence diagnostics, duplicate conflict handling, quarantine | Shared local secret authenticates the simulator demonstration; it is not per-device industrial identity. |
| Simulator → internal API | Docker-internal network, constant-time service-token comparison, lease holder/generation/expiry, monotonic commands, ACK and watchdog rules | Internal HTTP is not TLS/mTLS and assumes a non-hostile Docker host. |
| Application → PostgreSQL truth | Separate `yb_app` and `yb_truth` roles; explicit revoke on `private` schema; exact scenario absent from public tables | The truth role still exists in the API process for bounded provisioning/replay/reveal operations. Production separation would need a stronger service boundary. |
| API → optional Gemini | Disabled by default; server-only key; validated aggregate brief; schema-constrained output; no tools; strict verifier; timeout, retry, cache, and call limit; deterministic fallback | Enabling Gemini sends aggregate fictional evidence to a hosted provider and introduces provider availability/cost/privacy considerations. |
| API → WebSocket client | 60-second one-use ticket, exact upgrade route, allowlisted channels/types/summary keys, cursor/resync, heartbeat, ticket/log redaction | WebSocket messages are hints; clients must refetch authoritative REST resources. |

## Secret inventory

`.env.example` contains empty placeholders. `scripts/start-local.ps1` creates `.env` if absent and fills empty required secrets with cryptographically random local values.

| Variable | Consumers | Purpose | Must never appear in |
|---|---|---|---|
| `POSTGRES_PASSWORD` | PostgreSQL bootstrap | Owner/database initialization credential | source, screenshots, API responses |
| `YB_APP_PASSWORD` | API, PostgreSQL | Ordinary public-schema database role | browser, logs, frontend bundle |
| `YB_TRUTH_PASSWORD` | API, PostgreSQL | Private truth database role | browser, logs, ordinary queries |
| `JWT_SECRET` | API | HS256 access-token signing | token payloads, browser source, logs |
| `AUTH_DEMO_PASSWORD` | API startup, local operator | Provisions all four demo users | database plaintext, fixtures, screenshots |
| `SIMULATOR_SERVICE_TOKEN` | API, simulator | Authenticates internal lease/command requests | public API, nginx access logs |
| `BLINDING_SECRET_VERSIONED` | API truth operations | Deterministically selects one hidden scenario from a public seed | public run/evidence/prompt/log |
| `MQTT_HMAC_SECRET` | API, simulator | Signs/verifies simulated events | event body, quarantine response, logs |
| `GEMINI_API_KEY` | API only, optional | Hosted Gemini request credential | frontend, tests, screenshots, response bodies |

Keep `.env` private and local. Do not paste any value into chat. The application never needs a Gemini key for core operation.

## Authentication

- Demo users are `operator`, `engineer`, `admin`, and `auditor`; the backend provisions each with an Argon2id password hash.
- Unknown-user verification follows a dummy Argon2id path to reduce username timing differences.
- Login attempts are throttled by keyed username/client-fingerprint hashes stored in append-only `auth_events`; raw failed usernames and passwords are not persisted.
- Successful login returns a strict HS256 JWT with exactly `sub`, `role`, `iat`, `exp`, `jti`, and `iss` claims. Default lifetime is 900 seconds.
- Authorization parsing rejects malformed, oversized, expired, wrongly issued, or extra-claim tokens.
- The frontend clears its local bearer session at expiry or after an API `401`. Frontend visibility is convenience only; all permissions are enforced by the API.

## Role matrix

`Read` means authenticated access to public simulated operational data. A dash means the API denies the action.

| Capability | Operator | Engineer | Admin | Auditor |
|---|:---:|:---:|:---:|:---:|
| Factory/station/telemetry/trace/KPI/incident reads | Read | Read | Read | Read |
| Maintenance record reads | Read | Read | Read | Read |
| Acknowledge an open incident | Yes | Yes | Yes | — |
| Other allowed incident transitions | — | Yes | Yes | — |
| Add an operator note | Yes | Yes | Yes | — |
| Request current-version incident analysis | — | Yes | Yes | — |
| Record allowlisted simulated maintenance | — | Yes | Yes | — |
| Create/control/replay a simulation | — | — | Yes | — |
| Reveal ground truth after completed current verified analysis | — | Yes | Yes | Yes |
| Read audit and quarantine metadata | — | — | Yes | Yes |

Job reads are owner-scoped for ordinary users, while administrative/audit visibility follows backend service rules. The public API never offers a machine-control endpoint; simulation controls affect only the fictional runtime.

## Telemetry integrity and quarantine

1. The simulator removes `signature`, canonicalizes the closed envelope using RFC 8785, and computes HMAC-SHA256 with the configured local key.
2. Ingestion limits payload size and validates JSON shape, schema version, exact timestamp form, `simulated=true`, topic/envelope identity, station registry, units/bounds, run/lot/device ownership, and HMAC before projection.
3. Accepted event IDs and run/stream sequence identities are unique. Exact re-delivery is idempotent; a same-ID/different-body event is a security conflict.
4. Invalid messages are represented by append-only `quarantined_events` rows with hashes, safe reason codes, and redacted excerpts. They are excluded from traces, KPIs, evidence, and reasoning.
5. Public quarantine responses omit raw payloads, signatures, secret values, and hidden truth.

This HMAC proves that the configured local simulator knew the shared secret; it does not establish real equipment authenticity.

## Ground-truth separation

- Public run mode is only `normal` or `blinded_fault`.
- Exact scenario, causal formula/configuration, affected population, and schedule live in `private.simulation_ground_truth` and are inaccessible to `yb_app`.
- The simulator receives exact configuration only through an authenticated, short-lived, generation-bound lease. It publishes no production event before initial lease ACK succeeds.
- Replay copies private configuration inside a truth-role transaction but creates new public run/lot/device identities. The browser never receives the copied configuration.
- Reveal is allowed only for a completed run with the current locally verified incident analysis, requires explicit confirmation, is one-time, and creates an audit record. The reveal result is labeled confirmed **simulated** ground truth and proves nothing about a real factory.

## Evidence and decision integrity

- Accepted events, analytical evidence, evidence-source links, analyses, verification results, maintenance records, and auth/audit facts are append-only by database privilege where applicable.
- Candidate evidence references are checked for incident ownership and version.
- Notes, status transitions, and maintenance decisions use optimistic `expected_version`; stale versions return a conflict.
- Each mutation creates the next incident version, invalidates the previous current analysis, and atomically carries the evidence/candidate snapshot forward to deterministic version-specific identities.
- Maintenance action codes are allowlisted and station-compatible. A maintenance row records a simulated decision only; it does not execute code or equipment commands.
- Audit entries contain before/after versions and a hash of the prior entry plus canonical safe content. This is tamper-evident within the prototype, not an external notarization system.

## Gemini boundary

`GEMINI_ENABLED=false` is the safe default. If it is changed to `true`:

- `GEMINI_API_KEY` is read only by the API container.
- The official `google-genai` SDK receives one closed `IncidentBrief` containing validated candidates, aggregate evidence IDs/values/units/sample sizes/methods, and limitation codes.
- Raw telemetry histories, private truth, database credentials, operator notes, and maintenance free text are not fields in the brief.
- No web search, tool use, database access, code execution, or simulator control is configured.
- Temperature is zero and the response uses the closed `ReasoningOutput` schema.
- A local verifier checks provider/mode/model identity, incident version, candidate/component equality, evidence ownership and exact values, hypothesis/action allowlists, and forbidden truth leakage.
- Final prose is rendered locally from verified structured claims.
- Timeout, quota, missing credentials, unsupported model, malformed output, verification failure, provider failure, or call-limit exhaustion returns deterministic fallback under the same verified contract.

## HTTP, WebSocket, and logs

- Nginx binds only `127.0.0.1:4173`, proxies public `/api/v1` routes, returns `404` for `/internal/v1`, and sets `nosniff`, no-referrer, and frame-deny headers.
- The WebSocket upgrade is exact `/api/v1/ws?ticket=...`; nginx access logging is disabled for that route, and backend logging redacts ticket/token/key query parameters.
- WebSocket tickets are stored only as hashes and can be consumed once within 60 seconds.
- Structured logging redacts common secret fields, bearer values, service tokens, API keys, and credential-like query parameters. Access logging is disabled at Uvicorn to avoid credential-bearing request-targets.
- Public errors contain safe codes, messages, validation details, and request IDs without exception internals or secret values.

## Operational guidance

- Do not expose port 4173 beyond loopback or place this MVP on an untrusted network.
- Do not publish `.env`, database volumes, screenshots containing credentials, or log archives without review.
- Stop with `docker compose down` to preserve data. Treat any volume-removal command as destructive and back up what is needed first.
- Change local secrets only with all consumers updated consistently. Changing `AUTH_DEMO_PASSWORD` and restarting the API re-hashes the four demo accounts; database-role password rotation requires a deliberate PostgreSQL role update as well as `.env` changes.
- Keep Gemini disabled unless hosted processing is explicitly wanted and an authorized key is already configured locally.

## Out of scope for production

A real deployment would require TLS/mTLS, per-machine identities and key rotation, an external identity provider, secrets management, network policy, least-privilege split services, audit export/retention, backups and recovery objectives, vulnerability management, dependency provenance, plant cybersecurity review, safety/change control, and validation against engineer-confirmed real outcomes. None is claimed here.
