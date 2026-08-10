# YieldBridge

YieldBridge is a polished, local portfolio MVP for a **fully fictional and simulated** semiconductor packaging-to-test workflow. It traces synthetic device events across four fictional stations, calculates deterministic KPIs and anomaly evidence, ranks candidate causes, and supports an audited incident workflow.

YieldBridge has no connection to real machines, PLCs, factories, production networks, or proprietary datasets. It is vendor-neutral, uses no company logos, and is not affiliated with, endorsed by, or built for Shibuya Corporation, TESEC Corporation, or any equipment vendor. Do not use it for production control or real manufacturing decisions.

## What is included

- Four fictional stations: `PKG-01` die bonder, `PKG-02` wire bonder, `TST-01` test handler, and `TST-02` electrical tester.
- Seeded production runs with normal or blinded-fault mode and deterministic causal formulas.
- Signed MQTT ingestion with schema validation, duplicate handling, sequence diagnostics, and append-only quarantine records.
- Device and lot traceability from packaging through final test.
- Authoritative deterministic KPIs, anomaly detection, versioned evidence, candidate-cause scoring, and incident analyses.
- Optional Gemini-assisted explanation over validated aggregate evidence only; disabled by default with automatic deterministic fallback.
- Backend-enforced authentication and role-based access, one-use WebSocket tickets, audit records, operator notes, simulated maintenance records, replay, and controlled truth reveal.
- Seven local dashboard views with persistent simulation disclaimers and reviewed English/Japanese operational labels.

## Local quick start

Prerequisites:

- Docker Desktop with Docker Compose.
- Windows PowerShell 5.1 or PowerShell 7.

From the project root, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-local.ps1
```

The script creates `.env` from `.env.example` if needed, fills empty secret fields with locally generated values, builds the five containers, and starts them. It does not require a GPU, external dataset, Gemini key, or any real equipment.

Open [http://127.0.0.1:4173](http://127.0.0.1:4173).

Four local demo usernames are provisioned: `operator`, `engineer`, `admin`, and `auditor`. They share the local-only password stored as `AUTH_DEMO_PASSWORD` in `.env`. Read that value on the laptop and enter it in the login screen; do not paste it into chat, source files, screenshots, logs, or issue reports.

Check health:

```powershell
docker compose ps
docker compose exec api python -m yieldbridge_api.healthcheck
docker compose exec simulator python -m yieldbridge_simulator.healthcheck
```

Stop while preserving PostgreSQL, MQTT, and simulator state:

```powershell
docker compose down
```

Restart with the same local data:

```powershell
docker compose up --build -d
```

Only the web gateway is bound to the host, on `127.0.0.1:4173`. PostgreSQL, Mosquitto, the API, and the simulator remain on Docker networks; the backend network is marked internal.

## Demo path

On a fresh data volume, the bootstrap run creates a complete one-device trace at `DEV-STG2DEM0-0001-0001`. Use it in **Trace Explorer** to show the four-station digital thread. For an incident-focused interview run, follow the local preparation and timed walkthrough in [docs/demo-script.md](docs/demo-script.md).

The seven dashboard views are:

1. Factory Overview
2. Trace Explorer
3. Station Detail
4. Yield Analytics
5. Incident Workbench
6. Simulation Control
7. Audit / About

## Deterministic and Gemini analysis

Deterministic Python analytics are always authoritative. They calculate official KPIs, anomaly signals, evidence, candidate scores, and the default structured explanation.

Gemini is an optional hosted reasoning adapter through the official `google-genai` Python SDK. It is disabled by default:

```dotenv
GEMINI_ENABLED=false
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
```

When explicitly enabled, the key stays in the API environment. Gemini receives only a schema-validated aggregate incident brief, has no tools, cannot query the database, cannot calculate official KPIs, and cannot control even simulated equipment. Responses are verified locally; timeout, quota, credential, model, malformed-output, and verification failures fall back to deterministic reasoning under the same response contract.

## Validation commands

The commands below execute checks; this README does not claim their result. Recorded results belong in `docs/validation-log.md` only after a successful run.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\validate-foundation.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\verify-vertical-slice.ps1
python .\scripts\evaluate-stage3.py
python .\scripts\validate-stage5-live.py
python .\scripts\validate-stage5-websocket.py
```

Frontend checks:

```powershell
Set-Location .\apps\web
npm test -- --reporter=verbose
npm run build
npm audit --audit-level=moderate
```

The authenticated vertical-slice and live Stage 5 scripts read `.env` without printing passwords, bearer tokens, or WebSocket tickets. The vertical-slice script creates an isolated one-device run, verifies its run-scoped trace and database projections, and accepts `-BaseUrl` and `-ComposeProject` when the stack uses non-default values. Run these scripts only while the local stack is healthy and no conflicting active run exists. See `docs/validation-log.md` for exact commands and measured results from completed gates.

## Documentation

- [Architecture](docs/architecture.md)
- [API contracts](docs/api-contracts.md)
- [Data dictionary](docs/data-dictionary.md)
- [Simulation assumptions](docs/simulation-assumptions.md)
- [Security model](docs/security-model.md)
- [UI and accessibility review](docs/accessibility-review.md)
- [Demo script](docs/demo-script.md)
- [Build status](docs/build-status.md)
- [Validation log](docs/validation-log.md)
- [Decisions](docs/decisions.md)
- [Model-neutral handoff](docs/handoff.md)

## Important limitations

This is a laptop demonstration, not an industrial system. It has no real protocol adapters, machine safety functions, production limits, calibration procedures, factory identity integration, high-availability design, hostile-host isolation, or cybersecurity certification. Synthetic diagnosis results measure only known simulator ground truth and do not establish real-world accuracy.

## License

MIT; see [LICENSE](LICENSE).
