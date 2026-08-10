# YieldBridge three-minute demo

This script demonstrates a fictional local workflow. Say that clearly at the start: no real machines, factory data, vendor integration, or industrial accuracy is involved.

## Before the interview

### 1. Start and verify the local stack

From the project root:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-local.ps1
docker compose ps
python .\scripts\validate-stage5-live.py
python .\scripts\validate-stage5-websocket.py
```

Do not claim a check passed unless its command actually returns successfully. Keep `GEMINI_ENABLED=false` for the core demo; the visible analysis mode should be `deterministic` or, when a mocked/failed provider path is intentionally tested, `deterministic_fallback`.

### 2. Confirm local login

Open [http://127.0.0.1:4173](http://127.0.0.1:4173). Sign in as `admin` using the local `AUTH_DEMO_PASSWORD` from `.env`. Do not show `.env` on screen or paste the password anywhere else.

### 3. Prepare one incident run when needed

The fresh bootstrap run is intentionally only one normal device, which is ideal for Trace Explorer but cannot reach the frozen fault onset near device 40. For an incident demo, prepare one 200-device blinded run before the interview. The following PowerShell keeps the password and bearer token in process memory and does not print them. It stops if another run is active; use the audited **Simulation Control** page to let that run complete or reset it first.

```powershell
$ybConfig = @{}
Get-Content -LiteralPath .\.env | ForEach-Object {
    if ($_ -match '^([^#=][^=]*)=(.*)$') {
        $ybConfig[$Matches[1].Trim()] = $Matches[2]
    }
}

$ybPassword = $ybConfig['AUTH_DEMO_PASSWORD']
if ([string]::IsNullOrWhiteSpace($ybPassword)) { throw 'AUTH_DEMO_PASSWORD is not configured' }

try {
    $ybLoginBody = @{ username = 'admin'; password = $ybPassword } | ConvertTo-Json -Compress
    $ybLogin = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:4173/api/v1/auth/login' `
        -ContentType 'application/json' -Body $ybLoginBody
    $ybHeaders = @{ Authorization = "Bearer $($ybLogin.access_token)" }
    $ybCurrent = Invoke-RestMethod -Headers $ybHeaders `
        -Uri 'http://127.0.0.1:4173/api/v1/simulations/current'
    if ($null -ne $ybCurrent.run) { throw "Active simulated run: $($ybCurrent.run.run_id)" }

    $ybRunBody = @{
        mode = 'blinded_fault'
        seed = 20260805
        speed_multiplier = 100
        devices_per_lot = 200
        lot_count = 1
    } | ConvertTo-Json -Compress
    $ybRun = Invoke-RestMethod -Method Post -Headers $ybHeaders `
        -Uri 'http://127.0.0.1:4173/api/v1/simulations' `
        -ContentType 'application/json' -Body $ybRunBody
    Write-Output "Prepared fictional run $($ybRun.run_id); wait for Completed in Simulation Control."
}
finally {
    Remove-Variable ybConfig, ybPassword, ybLoginBody, ybLogin, ybHeaders -ErrorAction SilentlyContinue
}
```

The exact scenario is selected from the seed using the laptop's private blinding secret. It deliberately remains hidden until reveal. Wait for the run to show `Completed`, then refresh **Incident Workbench** and confirm an incident is listed. Do not reveal it during preparation.

## Timed walkthrough

### 0:00–0:25 — Honest scope and factory overview

Open **Factory Overview**.

Suggested narration:

> YieldBridge is a vendor-neutral, fully simulated local portfolio prototype. The four stations, telemetry, faults, lots, devices, and results are fictional. Deterministic analytics—not an LLM—are authoritative.

Point to the persistent simulation banner, local API health, four station cards, run status, KPI definitions, and recent incident pulse.

### 0:25–0:55 — Complete digital thread

Open **Trace Explorer** and search for `DEV-STG2DEM0-0001-0001` on a fresh volume, or choose a device from the prepared run.

Show:

- one trace ID across `PKG-01 → PKG-02 → TST-01 → TST-02`;
- accepted enter/telemetry/result/exit ordering;
- the final synthetic pass/fail result and failure codes;
- the explicit simulated status and event identities.

Say that ingestion came through signed MQTT and that invalid/conflicting input is quarantined instead of entering the trace or KPIs.

### 0:55–1:20 — Deterministic evidence

Open **Yield Analytics**, then **Incident Workbench**.

Point out:

- KPI numerator/denominator semantics and `insufficient_data` rather than fabricated values;
- candidate scores from deterministic `candidate-score-v1` components;
- aggregate evidence IDs, units, sample sizes, windows, and method versions;
- no raw telemetry or hidden scenario in the reasoning brief.

### 1:20–1:45 — Verified explanation

As `admin` or `engineer`, select the prepared incident and choose **Generate verified analysis**. Wait for the queued job to complete and the view to refresh.

Show the analysis-mode badge, leading hypothesis, evidence-cited claims, safe action label, verifier version, and `SIMULATED_ONLY` limitation. With Gemini disabled, no hosted call or API key is involved.

### 1:45–2:15 — Versioned human decisions

Add a short note such as `Reviewed during local fictional demo.` The incident version increments and the prior analysis is no longer current. Generate the verified analysis again.

Then choose **Record simulated maintenance** and use the action proposed by the current analysis:

- alignment actions use `PKG-01`;
- contact or chamber/soak actions use `TST-01`;
- `SIM_COLLECT_MORE_EVIDENCE` may use any fictional station.

Record an outcome such as `SIM_CHECK_SCHEDULED`. Explain that this creates an append-only, audited decision at the post-mutation incident version; it never sends a machine command. Generate the analysis once more so reveal uses the new current version.

### 2:15–2:40 — Blinded evaluation reveal

On the completed run, choose **Reveal simulated ground truth**, read the warning, check the confirmation box, and confirm.

Show:

- exact fictional scenario and true hypothesis;
- affected fictional station/site;
- predicted-versus-true match field;
- reveal audit ID and the warning that synthetic-label agreement does not prove a real-world cause.

The reveal is one-time and does not rewrite the previously stored diagnosis.

### 2:40–3:00 — Audit, replay, and close

Open **Audit / About** and point to hash-linked entries for simulation, analysis, note, maintenance, and reveal. Show quarantine metadata without raw secrets.

If time permits, return to **Simulation Control** and open the replay confirmation. Explain that replay creates a new run token and new lot/device trace IDs while copying private fictional configuration server-side; the new run remains blinded. Cancel the confirmation during a timed demo unless another run is desired.

Close with:

> The defensible claim is traceable, replayable behavior over known synthetic ground truth on one laptop. A real deployment would still require approved machine adapters, plant security, real tag and unit mapping, shadow-mode validation, and engineer-confirmed outcomes.

## Role-specific alternatives

- **Operator:** read operational views, acknowledge an open incident, and add a simulated note; cannot analyze, control runs, record maintenance, reveal truth, or view audit/quarantine.
- **Engineer:** analyze, transition incidents, record simulated maintenance, and reveal completed current analyses; cannot create/control/replay runs or view audit/quarantine.
- **Admin:** complete demonstration role for all operational actions and audit/quarantine reads.
- **Auditor:** read operational and audit/quarantine data and perform the deliberate reveal; cannot mutate incidents or control simulations.

## Recovery during a demo

- `API unavailable`: run `docker compose ps`, then the API and simulator health checks from the README.
- `401`: the 15-minute bearer session expired; sign in again.
- `409 stale_version`: the incident or run changed; refresh and repeat the deliberate action after reviewing current data.
- `run_active`: let the active run finish or use the audited reset control; do not edit database rows manually.
- no incident after a fresh start: the one-device bootstrap is normal by design; perform the 200-device preparation above.
- reveal disabled: the run must be completed and the selected incident must have a current locally verified analysis.
- maintenance rejected: select the station compatible with the proposed allowlisted action.

Never solve a demo problem by exposing `.env`, bypassing RBAC, changing hidden truth in the database, or claiming a result that was not observed.
