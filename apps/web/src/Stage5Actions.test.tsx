import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { App } from "./App"
import type { UserRole } from "./api"

const sessionKey = "yieldbridge.local.session.v1"
const timestamp = "2026-08-05T10:30:00.000Z"
const incident = {
  incident_id: "inc_demo", run_id: "run_demo", version: 2, title_key: "handler_contact_pattern",
  severity: "critical", status: "open", window_start: timestamp, window_end: "2026-08-05T10:31:00.000Z",
  affected_count: 8, affected_lot_ids: ["LOT-01K1ABCD-0001"], affected_site_ids: [3],
  latest_analysis_id: "ana_demo", simulated: true,
}
const completedRun = {
  run_id: "run_demo", run_token: "DONE1234", factory_id: "SIM-FAB-01", source_run_id: null,
  mode: "blinded_fault", state: "completed", desired_state: null, health: "healthy", seed: 42,
  speed_multiplier: 10, devices_per_lot: 20, lot_count: 1, version: 2,
  last_issued_command_version: 0, last_applied_command_version: 0, pending_command_id: null,
  simulator_version: "sim-v1", created_at: timestamp, started_at: timestamp,
  completed_at: "2026-08-05T10:31:00.000Z", failure_code: null, simulated: true,
}
const replayRun = {
  ...completedRun, run_id: "run_replay", run_token: "NEWB1234", source_run_id: "run_demo",
  state: "provisioning", version: 1, created_at: "2026-08-05T10:32:00.000Z", started_at: null,
  completed_at: null,
}
const analysis = {
  analysis_id: "ana_demo", incident_id: "inc_demo", incident_version: 2, analysis_mode: "deterministic",
  provider: "deterministic", provider_model: null, leading_hypothesis: "HANDLER_CONTACT_DEGRADATION",
  leading_score: .81, confidence_label: "strongly_supported", claims: [], alternatives: [],
  recommended_actions: [{ action_code: "SIM_RECORD_CONTACT_INSPECTION", hypothesis: "HANDLER_CONTACT_DEGRADATION", evidence_ids: ["ev_demo"] }],
  limitation_codes: ["SIMULATED_ONLY"], verification_status: "passed", verifier_version: "reasoning-verifier-v1",
  render: { template_version: "reasoning-render-v1", headline: "Contact degradation is the leading simulated cause", claim_sentences: ["Site concentration supports the deterministic ranking."], action_labels: ["Record a fictional contact inspection"] },
  created_at: timestamp, simulated: true,
}
const detail = {
  incident,
  evidence: [{ evidence_id: "ev_demo", incident_id: "inc_demo", incident_version: 2, evidence_type: "signature", metric_key: "contact_site_concentration", value: .83, unit: "ratio", window_start: timestamp, window_end: "2026-08-05T10:31:00.000Z", sample_size: 40, method_version: "signature-v1", simulated: true }],
  candidates: [{ hypothesis: "HANDLER_CONTACT_DEGRADATION", score: .81, score_version: "candidate-score-v1", confidence_label: "strongly_supported", components: { temporal_precedence: 1, affected_population_match: .9, statistical_association: .8, fault_signature_match: .9, data_quality_score: 1 }, evidence_ids: ["ev_demo"] }],
  analysis, allowed_transitions: ["acknowledged"], simulated: true,
}

function response(payload: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, headers: new Headers(), json: async () => payload } as Response
}
function urlOf(input: RequestInfo | URL) {
  return typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url
}
function storeSession(role: UserRole) {
  sessionStorage.setItem(sessionKey, JSON.stringify({ id: `usr-${role}`, username: role, role, accessToken: "token", expiresAt: Date.now() + 900_000 }))
}
function installActionApi() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input)
    if (url === "/api/v1/health/ready") return response({ status: "ok", components: { postgres: "ok", mqtt: "ok" } })
    if (url === "/api/v1/incidents?limit=50") return response({ items: [incident], next_cursor: null })
    if (url === "/api/v1/incidents/inc_demo" && !init?.method) return response(detail)
    if (url === "/api/v1/simulations/run_demo") return response(completedRun)
    if (url === "/api/v1/simulations/current") return response({ run: null })
    if (url === "/api/v1/simulations?state=completed&limit=20") return response({ items: [completedRun], next_cursor: null })
    if (url === "/api/v1/simulations?state=reset&limit=20") return response({ items: [], next_cursor: null })
    if (url === "/api/v1/simulations/run_demo/replay" && init?.method === "POST") return response(replayRun, 201)
    if (url === "/api/v1/incidents/inc_demo/maintenance" && init?.method === "POST") return response({
      maintenance_id: "mnt_demo", run_id: "run_demo", incident_id: "inc_demo", station_id: "TST-01",
      incident_version: 3, action_code: "SIM_RECORD_CONTACT_INSPECTION", notes: "Checked fictional contactor",
      outcome_code: "SIM_CHECK_COMPLETED", recorded_by: { id: "usr-engineer", username: "engineer", role: "engineer" },
      recorded_at: "2026-08-05T10:32:00.000Z", audit_id: "aud_maintenance", simulated: true,
    }, 201)
    if (url === "/api/v1/simulations/run_demo/reveal-ground-truth" && init?.method === "POST") return response({
      run_id: "run_demo", incident_id: "inc_demo", analysis_id: "ana_demo",
      exact_scenario: "handler_site3_contact_degradation", true_hypothesis: "HANDLER_CONTACT_DEGRADATION",
      affected_station_id: "TST-01", affected_site_id: 3, fault_start_ordinal: 10, fault_end_ordinal: 20,
      prediction_matched: true, revealed_at: "2026-08-05T10:32:00.000Z", audit_id: "aud_reveal",
      disclaimer: "Confirmed simulated ground truth only", simulated: true,
    })
    throw new Error(`Unexpected request ${url} ${init?.method ?? "GET"}`)
  })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

describe("Stage 5 audited simulation actions", () => {
  beforeEach(() => {
    sessionStorage.clear(); localStorage.clear(); window.history.replaceState({}, "", "/"); installActionApi()
  })

  it("creates an administrator-confirmed replay with the exact versioned contract", async () => {
    storeSession("admin"); window.history.replaceState({}, "", "/simulation")
    const user = userEvent.setup(); render(<App />)
    await user.click(await screen.findByRole("button", { name: /Replay completed\/reset run/ }))
    const dialog = screen.getByRole("dialog", { name: "Create a new blinded replay?" })
    const confirm = within(dialog).getByRole("button", { name: "Confirm new replay" })
    expect(confirm).toBeDisabled()
    await user.click(within(dialog).getByLabelText("Create a new blinded run from completed source DONE1234."))
    await user.click(confirm)
    expect(await screen.findByText("New blinded replay provisioned")).toBeVisible()
    expect(screen.getByText("New trace IDs will be generated locally.")).toBeVisible()

    const request = vi.mocked(fetch).mock.calls.find(([input]) => urlOf(input) === "/api/v1/simulations/run_demo/replay")
    expect(request).toBeDefined()
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({ expected_version: 2, speed_multiplier: null, confirmation: true })
    expect(new Headers(request?.[1]?.headers).get("idempotency-key")).toBe("replay-run_demo-2-same")
  })

  it("records an engineer maintenance decision without issuing an equipment command", async () => {
    storeSession("engineer"); window.history.replaceState({}, "", "/incidents")
    const user = userEvent.setup(); render(<App />)
    await user.click(await screen.findByRole("button", { name: /Record simulated maintenance/ }))
    const dialog = screen.getByRole("dialog", { name: "Record simulated maintenance" })
    expect(within(dialog).getByText("This creates a simulated decision audit record. It does not execute a machine command.")).toBeVisible()
    await user.selectOptions(within(dialog).getByLabelText("Fictional station"), "TST-01")
    await user.selectOptions(within(dialog).getByLabelText("Outcome"), "SIM_CHECK_COMPLETED")
    await user.type(within(dialog).getByLabelText("Notes (optional)"), "Checked fictional contactor")
    await user.click(within(dialog).getByRole("button", { name: "Record audited decision" }))
    expect(await screen.findByText("Simulated maintenance recorded")).toBeVisible()
    expect(screen.getByText(/Decision audit aud_maintenance/)).toBeVisible()

    const request = vi.mocked(fetch).mock.calls.find(([input]) => urlOf(input) === "/api/v1/incidents/inc_demo/maintenance")
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({
      expected_version: 2, station_id: "TST-01", action_code: "SIM_RECORD_CONTACT_INSPECTION",
      notes: "Checked fictional contactor", outcome_code: "SIM_CHECK_COMPLETED",
    })
  })

  it("keeps truth hidden until an auditor explicitly confirms the completed-run reveal", async () => {
    storeSession("auditor"); window.history.replaceState({}, "", "/incidents")
    const user = userEvent.setup(); render(<App />)
    const revealButton = await screen.findByRole("button", { name: /Reveal simulated ground truth/ })
    expect(revealButton).toBeEnabled()
    expect(screen.queryByText("Handler Site3 Contact Degradation")).not.toBeInTheDocument()
    expect(sessionStorage.getItem(sessionKey)).not.toContain("handler_site3_contact_degradation")
    await user.click(revealButton)

    const dialog = screen.getByRole("dialog", { name: "Reveal fictional evaluation data?" })
    expect(within(dialog).getByText("This will reveal fictional evaluation data and will be audited. It does not prove a real-world cause.")).toBeVisible()
    const confirm = within(dialog).getByRole("button", { name: "Confirm audited reveal" })
    expect(confirm).toBeDisabled()
    expect(vi.mocked(fetch).mock.calls.some(([input]) => urlOf(input).includes("reveal-ground-truth"))).toBe(false)
    await user.click(within(dialog).getByLabelText("I understand this reveals confirmed simulated ground truth only."))
    await user.click(confirm)

    expect(await screen.findByText("Handler Site3 Contact Degradation")).toBeVisible()
    expect(screen.getByText("Reveal audit aud_reveal")).toBeVisible()
    expect(screen.getByText("This comparison evaluates synthetic labels only; it does not prove a real-world cause.")).toBeVisible()
    const request = vi.mocked(fetch).mock.calls.find(([input]) => urlOf(input).includes("reveal-ground-truth"))
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({ incident_id: "inc_demo", analysis_id: "ana_demo", confirmation: true })
    expect(String(request?.[1]?.body)).not.toContain("scenario")
    expect(sessionStorage.getItem(sessionKey)).not.toContain("handler_site3_contact_degradation")
  })

  it("mirrors the role matrix for operators and non-admin replay viewers", async () => {
    storeSession("operator"); window.history.replaceState({}, "", "/incidents"); render(<App />)
    expect(await screen.findByRole("button", { name: /Record simulated maintenance/ })).toBeDisabled()
    expect(screen.getByRole("button", { name: /Reveal simulated ground truth/ })).toBeDisabled()

    sessionStorage.clear(); storeSession("engineer"); window.history.replaceState({}, "", "/simulation")
    render(<App />)
    await waitFor(() => expect(screen.getAllByRole("button", { name: /Replay completed\/reset run/ }).at(-1)).toBeDisabled())
  })
})
