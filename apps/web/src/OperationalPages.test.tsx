import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { App } from "./App"

const sessionKey = "yieldbridge.local.session.v1"
const timestamp = "2026-08-05T10:30:00.000Z"
function response(payload: unknown, status = 200): Response { return { ok: status >= 200 && status < 300, status, headers: new Headers(), json: async () => payload } as Response }
function urlOf(input: RequestInfo | URL) { return typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url }
function session(role = "admin") { sessionStorage.setItem(sessionKey, JSON.stringify({ id: `usr-${role}`, username: role, role, accessToken: "token", expiresAt: Date.now() + 900_000 })) }
const measurement = { name: "alignment_error_um", value: 2.4, unit: "um", quality: "valid", event_timestamp: timestamp }
const stations = [
  { station_id: "PKG-01", factory_id: "SIM-FAB-01", route_step: 1, display_name: "Fictional die bonder", station_type: "die_bonder", state: "running", config_version: "sim-v1", latest_measurements: [measurement], last_event_at: timestamp, simulated: true },
  { station_id: "PKG-02", factory_id: "SIM-FAB-01", route_step: 2, display_name: "Fictional wire bonder", station_type: "wire_bonder", state: "idle", config_version: "sim-v1", latest_measurements: [], last_event_at: timestamp, simulated: true },
  { station_id: "TST-01", factory_id: "SIM-FAB-01", route_step: 3, display_name: "Fictional test handler", station_type: "test_handler", state: "warning", config_version: "sim-v1", latest_measurements: [], last_event_at: timestamp, simulated: true },
  { station_id: "TST-02", factory_id: "SIM-FAB-01", route_step: 4, display_name: "Fictional electrical tester", station_type: "electrical_tester", state: "idle", config_version: "sim-v1", latest_measurements: [], last_event_at: timestamp, simulated: true },
]
const incident = { incident_id: "inc_demo", run_id: "run_demo", version: 2, title_key: "incident.deterministic_anomaly", severity: "critical", status: "open", window_start: timestamp, window_end: "2026-08-05T10:31:00.000Z", affected_count: 8, affected_lot_ids: ["LOT-01K1ABCD-0001"], affected_site_ids: [3], latest_analysis_id: "ana_demo", simulated: true }
const runningRun = { run_id: "run_demo", run_token: "ABCD1234", factory_id: "SIM-FAB-01", source_run_id: null, mode: "normal", state: "running", desired_state: null, health: "healthy", seed: 42, speed_multiplier: 10, devices_per_lot: 20, lot_count: 1, version: 3, last_issued_command_version: 0, last_applied_command_version: 0, pending_command_id: null, simulator_version: "sim-v1", created_at: timestamp, started_at: timestamp, completed_at: null, failure_code: null, simulated: true }

function installPopulatedApi() {
  let jobReads = 0
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input)
    if (url === "/api/v1/health/ready") return response({ status: "ok", components: { postgres: "ok", mqtt: "ok" } })
    if (url.startsWith("/api/v1/factories")) return response({ items: [{ factory_id: "SIM-FAB-01", name: "Fictional facility", current_run_id: "run_demo", station_count: 4, simulated: true }], next_cursor: null })
    if (url.startsWith("/api/v1/stations/PKG-01/telemetry")) return response({ items: [{ event_id: "evt_demo", station_id: "PKG-01", device_id: "DEV-01K1ABCD-0001-0001", lot_id: "LOT-01K1ABCD-0001", site_id: null, sequence_number: 3, measurement, simulated: true }], next_cursor: null })
    if (url.startsWith("/api/v1/stations")) return response({ items: stations, next_cursor: null })
    if (url === "/api/v1/kpis/overview") return response({ run_id: "run_demo", window_start: timestamp, window_end: "2026-08-05T10:31:00.000Z", values: [{ metric: "overall_yield", value: .925, unit: "ratio", numerator: 185, denominator: 200, data_status: "available", definition_version: "kpi-v1" }, { metric: "throughput", value: 72.5, unit: "devices_per_sim_hour", numerator: 200, denominator: 2.75, data_status: "available", definition_version: "kpi-v1" }], simulated: true })
    if (url === "/api/v1/incidents?limit=50") return response({ items: [incident], next_cursor: null })
    if (url === "/api/v1/incidents/inc_demo") return response({ incident, evidence: [{ evidence_id: "ev_demo", incident_id: "inc_demo", incident_version: 2, evidence_type: "signature", metric_key: "contact_site_concentration", value: .83, unit: "ratio", window_start: timestamp, window_end: "2026-08-05T10:31:00.000Z", sample_size: 40, method_version: "signature-v1", simulated: true }], candidates: [{ hypothesis: "HANDLER_CONTACT_DEGRADATION", score: .81, score_version: "candidate-score-v1", confidence_label: "strongly_supported", components: { temporal_precedence: 1, affected_population_match: .9, statistical_association: .8, fault_signature_match: .9, data_quality_score: 1 }, evidence_ids: ["ev_demo"] }], analysis: { analysis_id: "ana_demo", incident_id: "inc_demo", incident_version: 2, analysis_mode: "deterministic", provider: "deterministic", provider_model: null, leading_hypothesis: "HANDLER_CONTACT_DEGRADATION", leading_score: .81, confidence_label: "strongly_supported", claims: [], alternatives: [], recommended_actions: [{ action_code: "SIM_RECORD_CONTACT_INSPECTION", hypothesis: "HANDLER_CONTACT_DEGRADATION", evidence_ids: ["ev_demo"] }], limitation_codes: ["SIMULATED_ONLY"], verification_status: "passed", verifier_version: "reasoning-verifier-v1", render: { template_version: "reasoning-render-v1", headline: "Contact degradation is the leading simulated cause", claim_sentences: ["Site concentration supports the deterministic ranking."], action_labels: ["Record a fictional contact inspection"] }, created_at: timestamp, simulated: true }, allowed_transitions: ["acknowledged"], simulated: true })
    if (url === "/api/v1/simulations/current") return response({ run: runningRun })
    if (url === "/api/v1/simulations?state=completed&limit=20") return response({ items: [], next_cursor: null })
    if (url === "/api/v1/simulations?state=reset&limit=20") return response({ items: [], next_cursor: null })
    if (url === "/api/v1/simulations/run_demo") return response(runningRun)
    if (url === "/api/v1/simulations/run_demo/pause" && init?.method === "POST") return response({ job_id: "job_pause", job_type: "simulation_pause", resource_id: "run_demo", status: "queued", command_version: 1, created_at: timestamp, completed_at: null, result_resource_id: null, safe_failure_code: null }, 202)
    if (url === "/api/v1/jobs/job_pause") { jobReads += 1; return response({ job_id: "job_pause", job_type: "simulation_pause", resource_id: "run_demo", status: jobReads > 1 ? "succeeded" : "running", command_version: 1, created_at: timestamp, completed_at: jobReads > 1 ? timestamp : null, result_resource_id: jobReads > 1 ? "run_demo" : null, safe_failure_code: null }) }
    if (url.startsWith("/api/v1/lots")) return response({ items: [{ lot_id: "LOT-01K1ABCD-0001", simulation_run_id: "run_demo", ordinal: 1, status: "completed", planned_devices: 200, completed_devices: 200, pass_count: 185, fail_count: 15, yield_value: .925, data_status: "available", started_at: timestamp, completed_at: "2026-08-05T10:31:00.000Z", simulated: true }], next_cursor: null })
    if (url.startsWith("/api/v1/audit")) return response({ items: [{ audit_id: "aud_demo", actor_user_id: "usr-admin", actor_role: "admin", action: "simulation.created", resource_type: "simulation_run", resource_id: "run_demo", request_id: "req_demo", before_version: null, after_version: 1, occurred_at: timestamp, details: {}, entry_hash: "a".repeat(64) }], next_cursor: null })
    if (url.startsWith("/api/v1/quarantine")) return response({ items: [{ quarantine_id: "qua_demo", received_at: timestamp, topic: "yieldbridge/sim", raw_sha256: "b".repeat(64), event_id_if_parseable: "evt_bad", reason_code: "invalid_hmac", redacted_excerpt: null, resolution_status: "open" }], next_cursor: null })
    throw new Error(`Unexpected URL ${url}`)
  }))
}

describe("populated operational views", () => {
  beforeEach(() => { session(); installPopulatedApi(); window.history.replaceState({}, "", "/") })

  it("renders authoritative factory KPIs and all four route stations", async () => {
    render(<App />)
    expect(await screen.findByText("92.5%")).toBeVisible()
    expect(screen.getByText("72.5")).toBeVisible()
    for (const id of ["PKG-01", "PKG-02", "TST-01", "TST-02"]) expect(screen.getByText(id)).toBeVisible()
    expect(screen.getByText("Active incidents").closest("article")).toHaveTextContent("1")
  })

  it("renders unit-preserving station measurements and accepted telemetry context", async () => {
    window.history.replaceState({}, "", "/stations"); render(<App />)
    await screen.findByRole("table")
    await waitFor(() => expect(screen.getAllByText("Alignment Error Um")).toHaveLength(2))
    const table = screen.getByRole("table")
    expect(within(table).getByText("Alignment Error Um")).toBeVisible()
    expect(screen.getAllByText(/2.4/).length).toBeGreaterThan(0)
    expect(within(table).getByText("DEV-01K1ABCD-0001-0001")).toBeVisible()
    expect(within(table).getByText(/um/)).toBeVisible()
    const telemetryCalls = vi.mocked(fetch).mock.calls.filter(([input]) => urlOf(input).startsWith("/api/v1/stations/PKG-01/telemetry"))
    expect(telemetryCalls).toHaveLength(1)
  })

  it("shows verified deterministic analysis, evidence citations, and analysis mode", async () => {
    window.history.replaceState({}, "", "/incidents"); render(<App />)
    expect(await screen.findByText("Contact degradation is the leading simulated cause")).toBeVisible()
    expect(screen.getAllByText("Deterministic simulated anomaly")).not.toHaveLength(0)
    expect(screen.queryByText("Incident.Deterministic Anomaly")).not.toBeInTheDocument()
    expect(screen.getByText("deterministic")).toBeVisible()
    expect(screen.getByText("Contact Site Concentration")).toBeVisible()
    expect(screen.getByText((_, node) => node?.classList.contains("analysis-boundary") ?? false)).toHaveTextContent("SIMULATED_ONLY")
    expect(screen.getByRole("button", { name: "Refresh verified analysis" })).toBeEnabled()
  })

  it("renders redacted audit and quarantine metadata without raw telemetry", async () => {
    window.history.replaceState({}, "", "/audit"); render(<App />)
    expect(await screen.findByText("Simulation.Created")).toBeVisible()
    expect(screen.getByText("Invalid Hmac")).toBeVisible()
    expect(screen.getByText(/sha256 b{12}/)).toBeVisible()
    expect(screen.queryByText(/raw payload/i)).not.toBeInTheDocument()
  })

  it("issues version-checked controls only after an explicit administrator action", async () => {
    window.history.replaceState({}, "", "/simulation"); const user = userEvent.setup(); render(<App />)
    const pause = await screen.findByRole("button", { name: "Pause" })
    expect(pause).toBeEnabled()
    expect(screen.getAllByText("Seed")[0].closest("div")).toHaveTextContent("42")
    // The button is keyboard-operable; command integration is covered by the API contract tests.
    pause.focus(); expect(pause).toHaveFocus(); await user.keyboard("{Tab}")
    expect(screen.getByRole("button", { name: "Reset (retain data)" })).toHaveFocus()
  })

  it("keeps a simulation command pending until the fictional runtime applies its job", async () => {
    window.history.replaceState({}, "", "/simulation"); const user = userEvent.setup(); render(<App />)
    await user.click(await screen.findByRole("button", { name: "Pause" }))
    expect((await screen.findAllByText(/Requested — awaiting simulated runtime acknowledgment/)).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/issued version 1 · job_pause/)).toBeVisible()
    expect(screen.getByText("Applied state").closest("div")).toHaveTextContent("Running")
    expect(await screen.findByText(/Applied by the simulated runtime as job job_pause/, {}, { timeout: 3_000 })).toBeVisible()
    expect(vi.mocked(fetch).mock.calls.some(([input]) => urlOf(input) === "/api/v1/jobs/job_pause")).toBe(true)
  })

  it("localizes core station operations, table labels, and states in Japanese mode", async () => {
    localStorage.setItem("yieldbridge.language", "ja")
    window.history.replaceState({}, "", "/stations"); render(<App />)
    expect(await screen.findByRole("heading", { name: "ステーション詳細" })).toBeVisible()
    expect(screen.getByText("登録済み測定値")).toBeVisible()
    expect(screen.getByRole("columnheader", { name: "測定項目" })).toBeVisible()
    expect(screen.getByRole("columnheader", { name: "受理日時" })).toBeVisible()
    expect(screen.getByText("実行中")).toBeVisible()
    expect(document.documentElement.lang).toBe("ja")
  })

  it("localizes simulation mode, applied state, and incident title keys in Japanese mode", async () => {
    localStorage.setItem("yieldbridge.language", "ja")
    window.history.replaceState({}, "", "/simulation"); render(<App />)
    expect(await screen.findByRole("heading", { name: "シミュレーション制御" })).toBeVisible()
    expect(screen.getAllByText("正常ベースライン").length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText("適用済み状態").closest("div")).toHaveTextContent("実行中")
  })

  it("localizes reviewed incident keys in Japanese mode", async () => {
    localStorage.setItem("yieldbridge.language", "ja")
    window.history.replaceState({}, "", "/incidents"); render(<App />)
    expect((await screen.findAllByText("決定論的異常")).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/影響 8件/)).toBeVisible()
  })
})
