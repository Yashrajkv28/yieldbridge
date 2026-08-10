import { beforeEach, describe, expect, it, vi } from "vitest"
import { addIncidentNote, getAudit, getCurrentSimulation, getIncident, replaySimulation, type IncidentSummary, type SimulationRun } from "./api"

const timestamp = "2026-08-05T10:30:00.000Z"
const run = {
  run_id: "run_demo", run_token: "ABCD1234", factory_id: "SIM-FAB-01", source_run_id: null,
  mode: "normal", state: "running", desired_state: null, health: "healthy", seed: 42,
  speed_multiplier: 10, devices_per_lot: 20, lot_count: 1, version: 3,
  last_issued_command_version: 0, last_applied_command_version: 0, pending_command_id: null,
  simulator_version: "sim-v1", created_at: timestamp, started_at: timestamp,
  completed_at: null, failure_code: null, simulated: true,
}
const incident: IncidentSummary = {
  incident_id: "inc_demo", run_id: "run_demo", version: 2, title_key: "handler_contact_pattern",
  severity: "critical", status: "open", window_start: timestamp, window_end: timestamp,
  affected_count: 8, affected_lot_ids: ["LOT-01K1ABCD-0001"], affected_site_ids: [3],
  latest_analysis_id: null, simulated: true,
}

function response(payload: unknown): Response {
  return { ok: true, status: 200, headers: new Headers(), json: async () => payload } as Response
}

describe("closed Stage 5 operational transport contracts", () => {
  beforeEach(() => {
    sessionStorage.setItem("yieldbridge.local.session.v1", JSON.stringify({
      id: "usr-admin", username: "admin", role: "admin", accessToken: "token", expiresAt: Date.now() + 900_000,
    }))
  })

  it("rejects a SimulationRun response containing an accidental ground-truth field", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({ run: { ...run, exact_scenario: "forbidden" } })))
    await expect(getCurrentSimulation()).rejects.toMatchObject({ code: "invalid_response" })
  })

  it("accepts the closed current-run contract while a new simulation is provisioning", async () => {
    const provisioning = {
      ...run,
      state: "provisioning",
      version: 1,
      simulator_version: null,
      started_at: null,
      completed_at: null,
    }
    vi.stubGlobal("fetch", vi.fn(async () => response({ run: provisioning })))
    await expect(getCurrentSimulation()).resolves.toEqual({ run: provisioning })
  })

  it("rejects an IncidentDetail response containing an unknown hidden-truth field", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({
      incident, evidence: [], candidates: [], analysis: null, allowed_transitions: ["acknowledged"],
      simulated: true, hidden_truth: { exact_fault: "forbidden" },
    })))
    await expect(getIncident("inc_demo")).rejects.toMatchObject({ code: "invalid_response" })
  })

  it("rejects unexpected candidate component keys instead of retaining them in page state", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({
      incident, evidence: [], candidates: [{
        hypothesis: "HANDLER_CONTACT_DEGRADATION", score: .81, score_version: "candidate-score-v1",
        confidence_label: "strongly_supported", evidence_ids: [], components: {
          temporal_precedence: 1, affected_population_match: .9, statistical_association: .8,
          fault_signature_match: .9, data_quality_score: 1, exact_scenario: 1,
        },
      }], analysis: null, allowed_transitions: ["acknowledged"], simulated: true,
    })))
    await expect(getIncident("inc_demo")).rejects.toMatchObject({ code: "invalid_response" })
  })

  it("recursively rejects private truth fragments nested inside audit details", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({ items: [{
      audit_id: "aud_demo", actor_user_id: "usr-admin", actor_role: "admin", action: "simulation.created",
      resource_type: "simulation_run", resource_id: "run_demo", request_id: "req_demo", before_version: null,
      after_version: 1, occurred_at: timestamp, details: { safe: { formula_id: "private" } }, entry_hash: "a".repeat(64),
    }], next_cursor: null })))
    await expect(getAudit()).rejects.toMatchObject({ code: "invalid_response" })
  })

  it("accepts the same fully closed resources without forbidden fields", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString()
      return response(url.includes("simulations") ? { run } : {
        incident, evidence: [], candidates: [], analysis: null, allowed_transitions: ["acknowledged"], simulated: true,
      })
    })
    vi.stubGlobal("fetch", fetchMock)
    await expect(getCurrentSimulation()).resolves.toEqual({ run })
    await expect(getIncident("inc_demo")).resolves.toMatchObject({ incident, simulated: true })
  })

  it("accepts a reset normal-source replay while preserving its public mode and issuing new IDs", async () => {
    const source = { ...run, mode: "normal", state: "reset" } as SimulationRun
    const replay = {
      ...source, run_id: "run_replay", run_token: "EFGH5678", source_run_id: source.run_id,
      state: "provisioning", version: 1, created_at: timestamp, started_at: null, completed_at: null,
    } as SimulationRun
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => response(replay))
    vi.stubGlobal("fetch", fetchMock)

    await expect(replaySimulation(source)).resolves.toEqual(replay)
    const headers = new Headers(fetchMock.mock.calls[0]?.[1]?.headers)
    expect(headers.get("idempotency-key")).toBe("replay-run_demo-3-same")
  })

  it("accepts only the closed, version-incremented incident-note response", async () => {
    const updated = { ...incident, version: 3 }
    vi.stubGlobal("fetch", vi.fn(async () => response({ incident: updated, audit_id: "aud_note" })))
    await expect(addIncidentNote(incident, "Reviewed fictional incident")).resolves.toEqual({ incident: updated, audit_id: "aud_note" })

    vi.stubGlobal("fetch", vi.fn(async () => response({ incident: updated, audit_id: "aud_note", internal_note: "forbidden" })))
    await expect(addIncidentNote(incident, "Reviewed fictional incident")).rejects.toMatchObject({ code: "invalid_response" })

    vi.stubGlobal("fetch", vi.fn(async () => response({ incident: { ...updated, version: 4 }, audit_id: "aud_note" })))
    await expect(addIncidentNote(incident, "Reviewed fictional incident")).rejects.toMatchObject({ code: "invalid_response" })
  })
})
