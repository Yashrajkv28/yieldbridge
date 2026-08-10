import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { App } from "./App"
import type { UserRole } from "./api"

const sessionKey = "yieldbridge.local.session.v1"
const timestamp = "2026-08-05T10:30:00.000Z"
const baseIncident = {
  incident_id: "inc_demo", run_id: "run_demo", version: 2, title_key: "handler_contact_pattern",
  severity: "warning", status: "open", window_start: timestamp, window_end: "2026-08-05T10:31:00.000Z",
  affected_count: 2, affected_lot_ids: ["LOT-01K1ABCD-0001"], affected_site_ids: [3],
  latest_analysis_id: null, simulated: true,
}
const run = {
  run_id: "run_demo", run_token: "ABCD1234", factory_id: "SIM-FAB-01", source_run_id: null,
  mode: "normal", state: "running", desired_state: null, health: "healthy", seed: 42,
  speed_multiplier: 10, devices_per_lot: 20, lot_count: 1, version: 3,
  last_issued_command_version: 0, last_applied_command_version: 0, pending_command_id: null,
  simulator_version: "sim-v1", created_at: timestamp, started_at: timestamp,
  completed_at: null, failure_code: null, simulated: true,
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
function installNoteApi(mode: "success" | "stale" = "success") {
  let version = 2
  let listReads = 0
  let detailReads = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input)
    const incident = { ...baseIncident, version }
    if (url === "/api/v1/health/ready") return response({ status: "ok", components: { postgres: "ok", mqtt: "ok" } })
    if (url === "/api/v1/incidents?limit=50") { listReads += 1; return response({ items: [incident], next_cursor: null }) }
    if (url === "/api/v1/incidents/inc_demo" && !init?.method) {
      detailReads += 1
      return response({ incident, evidence: [], candidates: [], analysis: null, allowed_transitions: ["acknowledged"], simulated: true })
    }
    if (url === "/api/v1/simulations/run_demo") return response(run)
    if (url === "/api/v1/incidents/inc_demo/notes" && init?.method === "POST") {
      if (mode === "stale") return response({ detail: { code: "stale_version", message: "sensitive backend stale detail", details: [] } }, 409)
      version = 3
      return response({ incident: { ...baseIncident, version }, audit_id: "aud_note" }, 201)
    }
    throw new Error(`Unexpected request ${url} ${init?.method ?? "GET"}`)
  })
  vi.stubGlobal("fetch", fetchMock)
  return { fetchMock, listReads: () => listReads, detailReads: () => detailReads }
}

describe("operator incident-note workflow", () => {
  beforeEach(() => {
    sessionStorage.clear(); localStorage.clear(); window.history.replaceState({}, "", "/incidents")
  })

  it.each<UserRole>(["operator", "engineer", "admin"])("shows the simulated note form to %s", async (role) => {
    installNoteApi(); storeSession(role); render(<App />)
    expect(await screen.findByRole("heading", { name: "Add an incident note" })).toBeVisible()
    expect(screen.getByLabelText("Simulated incident note")).toHaveAccessibleDescription(/fictional incident/i)
  })

  it("hides the note workflow from an auditor", async () => {
    installNoteApi(); storeSession("auditor"); render(<App />)
    await screen.findByText("Handler Contact Pattern")
    expect(screen.queryByRole("heading", { name: "Add an incident note" })).not.toBeInTheDocument()
    expect(screen.queryByLabelText("Simulated incident note")).not.toBeInTheDocument()
  })

  it("posts the current version and trimmed note, then refreshes list and detail", async () => {
    const api = installNoteApi(); storeSession("operator")
    const user = userEvent.setup(); render(<App />)
    const field = await screen.findByLabelText("Simulated incident note")
    const submit = screen.getByRole("button", { name: "Record simulated note" })
    expect(submit).toBeDisabled()
    await user.type(field, "  Reviewed fictional incident  ")
    await user.click(submit)

    expect(await screen.findByText("Simulated incident note recorded.")).toBeVisible()
    expect(screen.getByText("aud_note")).toBeVisible()
    expect(field).toHaveValue("")
    await waitFor(() => { expect(api.listReads()).toBeGreaterThan(1); expect(api.detailReads()).toBeGreaterThan(1) })
    const noteCall = api.fetchMock.mock.calls.find(([input]) => urlOf(input) === "/api/v1/incidents/inc_demo/notes")
    expect(JSON.parse(String(noteCall?.[1]?.body))).toEqual({ expected_version: 2, note: "Reviewed fictional incident" })
  })

  it("keeps the note for retry and shows a safe stale-version error after refreshing", async () => {
    const api = installNoteApi("stale"); storeSession("operator")
    const user = userEvent.setup(); render(<App />)
    const field = await screen.findByLabelText("Simulated incident note")
    await user.type(field, "Review after refresh")
    await user.click(screen.getByRole("button", { name: "Record simulated note" }))

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("This incident changed before the simulated note was saved")
    expect(alert).not.toHaveTextContent("sensitive backend stale detail")
    expect(field).toHaveValue("Review after refresh")
    await waitFor(() => { expect(api.listReads()).toBeGreaterThan(1); expect(api.detailReads()).toBeGreaterThan(1) })
  })

  it("renders reviewed Japanese labels for the simulated note control", async () => {
    localStorage.setItem("yieldbridge.language", "ja")
    installNoteApi(); storeSession("operator"); render(<App />)
    expect(await screen.findByRole("heading", { name: "インシデントメモを追加" })).toBeVisible()
    expect(screen.getByLabelText("架空インシデントのメモ")).toBeVisible()
    expect(screen.getByRole("button", { name: "架空メモを記録" })).toBeDisabled()
  })
})
