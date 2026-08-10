import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { App } from "./App"
import type { UserRole } from "./api"

const sessionKey = "yieldbridge.local.session.v1"
const station = {
  station_id: "PKG-01", factory_id: "SIM-FAB-01", route_step: 1, display_name: "Fictional die bonder",
  station_type: "die_bonder", state: "idle", config_version: "sim-config-v1", latest_measurements: [],
  last_event_at: null, simulated: true,
}

function response(payload: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, headers: new Headers(), json: async () => payload } as Response
}
function urlOf(input: RequestInfo | URL) { return typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url }
function storeSession(role: UserRole = "admin") {
  sessionStorage.setItem(sessionKey, JSON.stringify({ id: `usr-${role}`, username: role, role, accessToken: "local-token", expiresAt: Date.now() + 900_000 }))
}
function installApi(role: UserRole = "admin") {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input)
    if (url === "/api/v1/health/ready") return response({ status: "ok", components: { postgres: "ok", mqtt: "ok" } })
    if (url === "/api/v1/auth/login") return response({ access_token: "local-token", token_type: "bearer", expires_in: 900, user: { id: `usr-${role}`, username: role, role } })
    if (url.startsWith("/api/v1/factories")) return response({ items: [{ factory_id: "SIM-FAB-01", name: "YieldBridge Fictional Facility", current_run_id: null, station_count: 4, simulated: true }], next_cursor: null })
    if (url.startsWith("/api/v1/stations/PKG-01/telemetry")) return response({ items: [], next_cursor: null })
    if (url.startsWith("/api/v1/stations")) return response({ items: [station], next_cursor: null })
    if (url === "/api/v1/kpis/overview") return response({ run_id: null, window_start: null, window_end: null, values: [], simulated: true })
    if (url.startsWith("/api/v1/incidents")) return response({ items: [], next_cursor: null })
    if (url === "/api/v1/simulations/current") return response({ run: null })
    if (url === "/api/v1/simulations?state=completed&limit=20") return response({ items: [], next_cursor: null })
    if (url === "/api/v1/simulations?state=reset&limit=20") return response({ items: [], next_cursor: null })
    if (url.startsWith("/api/v1/lots")) return response({ items: [], next_cursor: null })
    if (url.startsWith("/api/v1/audit")) return response({ items: [], next_cursor: null })
    if (url.startsWith("/api/v1/quarantine")) return response({ items: [], next_cursor: null })
    throw new Error(`Unexpected request ${url} ${init?.method ?? "GET"}`)
  })
}

describe("YieldBridge Stage 5 application", () => {
  beforeEach(() => { window.history.replaceState({}, "", "/"); vi.stubGlobal("fetch", installApi()) })

  it("authenticates locally, stores the bearer session, and signs out", async () => {
    const user = userEvent.setup()
    render(<App />)
    expect(screen.getByRole("heading", { name: /Sign in to YieldBridge/ })).toBeVisible()
    expect(screen.getByTestId("simulation-disclaimer")).toHaveTextContent("No real machines")
    await user.type(screen.getByLabelText(/Username/), "admin")
    await user.type(screen.getByLabelText(/Password/), "local-password")
    await user.click(screen.getByRole("button", { name: /Sign in/ }))
    expect(await screen.findByRole("heading", { name: "Factory Overview" })).toBeVisible()
    expect(sessionStorage.getItem(sessionKey)).toContain("local-token")
    const factoryCall = vi.mocked(fetch).mock.calls.find(([input]) => urlOf(input).startsWith("/api/v1/factories"))
    expect(new Headers(factoryCall?.[1]?.headers).get("authorization")).toBe("Bearer local-token")
    await user.click(screen.getByRole("button", { name: "Sign out" }))
    expect(screen.getByRole("heading", { name: /Sign in to YieldBridge/ })).toBeVisible()
    expect(sessionStorage.getItem(sessionKey)).toBeNull()
  })

  it("shows a generic login failure without leaking backend detail", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => urlOf(input) === "/api/v1/health/ready"
      ? response({ status: "ok", components: {} })
      : response({ error: { code: "invalid_credentials", message: "internal-user-does-not-exist", request_id: "req-login", details: [] } }, 401)))
    const user = userEvent.setup(); render(<App />)
    await user.type(screen.getByLabelText(/Username/), "wrong")
    await user.type(screen.getByLabelText(/Password/), "wrong")
    await user.click(screen.getByRole("button", { name: /Sign in/ }))
    expect(await screen.findByRole("alert")).toHaveTextContent("credentials were not accepted")
    expect(screen.queryByText(/internal-user-does-not-exist/)).not.toBeInTheDocument()
  })

  it("renders all seven data-backed routes with a persistent simulation disclaimer", async () => {
    storeSession(); const user = userEvent.setup(); render(<App />)
    expect(await screen.findByRole("heading", { name: "Factory Overview" })).toBeVisible()
    const disclaimer = screen.getByTestId("simulation-disclaimer")
    const routes = ["Trace Explorer", "Station Detail", "Yield Analytics", "Incident Workbench", "Simulation Control", "Audit / About"]
    for (const route of routes) {
      await user.click(screen.getByRole("link", { name: route }))
      expect(screen.getByRole("heading", { level: 1, name: route })).toBeVisible()
      expect(disclaimer).toBeVisible()
    }
    expect(screen.getByText("HMAC validation")).toBeVisible()
    expect(screen.getByText("Decision audit")).toBeVisible()
  })

  it("switches reviewed navigation and core headings to Japanese", async () => {
    storeSession(); const user = userEvent.setup(); render(<App />)
    await user.click(screen.getByRole("button", { name: "Display language: 日本語" }))
    expect(screen.getByRole("link", { name: "工場概要" })).toBeVisible()
    expect(screen.getByRole("link", { name: "トレース検索" })).toBeVisible()
    await user.click(screen.getByRole("link", { name: "歩留まり分析" }))
    expect(screen.getByRole("heading", { level: 1, name: "歩留まり分析" })).toBeVisible()
    expect(document.documentElement).toHaveAttribute("lang", "ja")
  })

  it("mirrors backend RBAC by disabling operator simulation controls", async () => {
    storeSession("operator"); window.history.replaceState({}, "", "/simulation"); render(<App />)
    const create = await screen.findByRole("button", { name: "Create local run" })
    expect(create).toBeDisabled()
    expect(screen.getByText("Operator")).toBeVisible()
  })

  it("keeps audit records unavailable to non-audit roles and explains the boundary", async () => {
    storeSession("engineer"); window.history.replaceState({}, "", "/audit"); const fetchMock = installApi("engineer"); vi.stubGlobal("fetch", fetchMock); render(<App />)
    expect(await screen.findByRole("heading", { name: "Audit records are role restricted" })).toBeVisible()
    expect(fetchMock.mock.calls.some(([input]) => urlOf(input).startsWith("/api/v1/audit"))).toBe(false)
  })

  it("expires the UI session when an authenticated request returns 401", async () => {
    storeSession(); vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = urlOf(input)
      if (url === "/api/v1/health/ready") return response({ status: "ok", components: {} })
      return response({ error: { code: "token_expired", message: "Session expired", request_id: "req-expired", details: [] } }, 401)
    }))
    render(<App />)
    expect(await screen.findByRole("heading", { name: /Sign in to YieldBridge/ })).toBeVisible()
    expect(sessionStorage.getItem(sessionKey)).toBeNull()
  })

  it("shows an accessible retry state when an operational API is unavailable", async () => {
    storeSession(); vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = urlOf(input)
      if (url === "/api/v1/health/ready") return response({ status: "not_ready", components: {} }, 503)
      return response({ error: { code: "not_ready", message: "Database unavailable", request_id: "req-db", details: [] } }, 503)
    }))
    render(<App />)
    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText("Database unavailable")).toBeVisible()
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeVisible()
  })

  it("uses semantic navigation and main landmark for responsive layouts", async () => {
    storeSession(); render(<App />)
    expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeVisible()
    expect(screen.getByRole("main")).toHaveAttribute("id", "main-content")
    expect(screen.getByText("SIMULATED / FICTIONAL")).toBeVisible()
    await waitFor(() => expect(screen.getAllByRole("status").some((item) => item.textContent?.includes("API ready"))).toBe(true))
  })
})
