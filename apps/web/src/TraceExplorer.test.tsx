import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { App } from "./App"
import type { DeviceTrace, LotDetail, LotSummary, TraceEvent } from "./api"

const deviceId = "DEV-01K1ABCD-0001-0001"
const searchedDeviceId = "DEV-01K1ABCD-0001-0002"
const lotId = "LOT-01K1ABCD-0001"
const runId = "run_01K1ABCD"

const lot: LotSummary = {
  lot_id: lotId,
  simulation_run_id: runId,
  ordinal: 1,
  status: "completed",
  planned_devices: 1,
  completed_devices: 1,
  pass_count: 1,
  fail_count: 0,
  yield_value: 1,
  data_status: "available",
  started_at: "2026-08-05T10:30:00.000Z",
  completed_at: "2026-08-05T10:31:00.000Z",
  simulated: true,
}

const device = {
  device_id: deviceId,
  lot_id: lotId,
  simulation_run_id: runId,
  ordinal: 1,
  status: "completed" as const,
  site_id: 2 as const,
  result: "pass" as const,
  simulated: true as const,
}

const lotDetail: LotDetail = {
  lot,
  devices: { items: [device], next_cursor: null },
  failure_code_counts: {},
}

const stationMeasurements = {
  "PKG-01": { name: "alignment_error_um", value: 4.25, unit: "um" },
  "PKG-02": { name: "wire_pull_force_gf", value: 8.7, unit: "gf" },
  "TST-01": { name: "contact_resistance_mohm", value: 15.2, unit: "mohm" },
  "TST-02": { name: "leakage_current_ua", value: 0.42, unit: "uA" },
} as const

function eventsForStep(routeStep: 1 | 2 | 3 | 4): TraceEvent[] {
  const stationId = (["PKG-01", "PKG-02", "TST-01", "TST-02"] as const)[routeStep - 1]
  const measurement = stationMeasurements[stationId]
  const baseSequence = (routeStep - 1) * 3
  const timestamp = (offset: number) => `2026-08-05T10:30:${String(baseSequence + offset).padStart(2, "0")}.000Z`
  return [
    {
      event_id: `evt_${stationId}_enter`,
      timestamp: timestamp(0),
      sequence_number: baseSequence + 1,
      station_id: stationId,
      route_step: routeStep,
      kind: "process_enter",
      state: "running",
      site_id: routeStep >= 3 ? 2 : null,
      measurements: [],
      data_quality_warning_codes: [],
    },
    {
      event_id: `evt_${stationId}_measurement`,
      timestamp: timestamp(1),
      sequence_number: baseSequence + 2,
      station_id: stationId,
      route_step: routeStep,
      kind: routeStep === 4 ? "test_result" : "telemetry",
      state: "running",
      site_id: routeStep >= 3 ? 2 : null,
      measurements: [{ ...measurement, quality: "valid", event_timestamp: "2026-08-05T10:30:05.000Z" }],
      data_quality_warning_codes: [],
    },
    {
      event_id: `evt_${stationId}_exit`,
      timestamp: timestamp(2),
      sequence_number: baseSequence + 3,
      station_id: stationId,
      route_step: routeStep,
      kind: "process_exit",
      state: "completed",
      site_id: routeStep >= 3 ? 2 : null,
      measurements: [],
      data_quality_warning_codes: [],
    },
  ]
}

function makeTrace(complete = true, id = deviceId): DeviceTrace {
  const traceDevice = { ...device, device_id: id, ordinal: Number(id.slice(-4)) }
  if (!complete) {
    return {
      device: { ...traceDevice, status: "in_process", result: null },
      route_complete: false,
      events: [1, 2, 3].flatMap((step) => eventsForStep(step as 1 | 2 | 3)),
      final_result: null,
      related_incident_ids: [],
      simulated: true,
    }
  }
  return {
    device: traceDevice,
    route_complete: true,
    events: [1, 2, 3, 4].flatMap((step) => eventsForStep(step as 1 | 2 | 3 | 4)),
    final_result: { result: "pass", failure_codes: [], test_result_id: "result_01K1ABCD" },
    related_incident_ids: [],
    simulated: true,
  }
}

function jsonResponse(payload: unknown, status = 200, headers = new Headers()): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers,
    json: async () => payload,
  } as Response
}

function urlOf(input: RequestInfo | URL): string {
  if (typeof input === "string") return input
  if (input instanceof URL) return input.toString()
  return input.url
}

function installFetch(handler: (url: string) => Response | Promise<Response>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = urlOf(input)
    if (url === "/api/v1/health/ready") {
      return jsonResponse({ status: "ok", components: { postgres: "ok", mqtt: "ok" } })
    }
    return handler(url)
  })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

describe("Stage 2 Trace Explorer", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/traces")
    sessionStorage.setItem("yieldbridge.local.session.v1", JSON.stringify({
      id: "usr-admin", username: "admin", role: "admin", accessToken: "local-token",
      expiresAt: Date.now() + 900_000,
    }))
  })

  it("discovers and renders the latest complete stored device trace", async () => {
    const fetchMock = installFetch((url) => {
      if (url === "/api/v1/lots?limit=50") return jsonResponse({ items: [lot], next_cursor: null })
      if (url === `/api/v1/lots/${lotId}?device_limit=200`) return jsonResponse(lotDetail)
      if (url === `/api/v1/devices/${deviceId}/trace`) return jsonResponse(makeTrace())
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)

    expect(screen.getByRole("heading", { name: "Finding the latest stored device…" })).toBeVisible()
    expect(await screen.findByRole("heading", { level: 2, name: deviceId })).toBeVisible()
    expect(screen.getAllByText("Complete · 4 of 4 stations")).toHaveLength(2)
    expect(screen.getByText(runId)).toBeVisible()
    expect(screen.getByText(lotId)).toBeVisible()
    expect(screen.getByText("SITE-2")).toBeVisible()

    for (const stationId of ["PKG-01", "PKG-02", "TST-01", "TST-02"]) {
      expect(screen.getByRole("heading", { level: 3, name: new RegExp(`^${stationId}`) })).toBeVisible()
    }
    expect(screen.getByText("alignment_error_um")).toBeVisible()
    expect(screen.getByText(/4\.25/)).toBeVisible()
    expect(screen.getAllByText("running")).toHaveLength(4)
    expect(screen.getAllByText("completed").length).toBeGreaterThanOrEqual(4)
    expect(screen.getByText("No related incidents")).toBeVisible()
    expect(screen.getByText(/Excluded or quarantined telemetry never appears here/)).toBeVisible()
    expect(screen.getByTestId("simulation-disclaimer")).toBeVisible()
    expect(window.location.search).toBe(`?device=${deviceId}`)
    expect(fetchMock.mock.calls.some(([input]) => urlOf(input) === `/api/v1/devices/${deviceId}/trace`)).toBe(true)
  })

  it("keeps all four route steps visible when a trace is incomplete", async () => {
    window.history.replaceState({}, "", `/traces?device=${deviceId}`)
    installFetch((url) => {
      if (url === `/api/v1/devices/${deviceId}/trace`) return jsonResponse(makeTrace(false))
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)

    expect(await screen.findByRole("heading", { level: 2, name: deviceId })).toBeVisible()
    expect(screen.getAllByText("Incomplete · accepted events missing")).toHaveLength(2)
    expect(screen.getByText("No accepted events for this route step")).toBeVisible()
    expect(screen.getByRole("heading", { level: 3, name: /^TST-02/ })).toBeVisible()
    expect(screen.getAllByText("Pending").length).toBeGreaterThanOrEqual(1)
  })

  it("shows the safe not-found problem and request ID", async () => {
    window.history.replaceState({}, "", `/traces?device=${deviceId}`)
    installFetch((url) => {
      if (url === `/api/v1/devices/${deviceId}/trace`) {
        return jsonResponse({
          error: {
            code: "not_found",
            message: "Device trace not found.",
            request_id: "req_trace_404",
            details: [],
          },
        }, 404)
      }
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)

    const alert = await screen.findByRole("alert")
    expect(within(alert).getByRole("heading", { name: "Device trace not found" })).toBeVisible()
    expect(within(alert).getByText(/DEV-01K1ABCD-0001-0001/)).toBeVisible()
    expect(within(alert).getByText(/req_trace_404/)).toBeVisible()
  })

  it("navigates from the shell and searches an exact device ID", async () => {
    window.history.replaceState({}, "", "/")
    const user = userEvent.setup()
    const fetchMock = installFetch((url) => {
      if (url === "/api/v1/lots?limit=50") return jsonResponse({ items: [], next_cursor: null })
      if (url === `/api/v1/devices/${searchedDeviceId}/trace`) return jsonResponse(makeTrace(true, searchedDeviceId))
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)
    await user.click(screen.getByRole("link", { name: "Trace Explorer" }))
    expect(await screen.findByRole("heading", { name: "No stored device trace yet" })).toBeVisible()

    await user.type(screen.getByRole("textbox", { name: "Exact device ID" }), searchedDeviceId)
    await user.click(screen.getByRole("button", { name: "Open trace" }))

    expect(await screen.findByRole("heading", { level: 2, name: searchedDeviceId })).toBeVisible()
    expect(window.location.pathname).toBe("/traces")
    expect(window.location.search).toBe(`?device=${searchedDeviceId}`)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      `/api/v1/devices/${searchedDeviceId}/trace`,
      expect.any(Object),
    ))
  })

  it("rejects a non-contract device ID without issuing a trace request", async () => {
    const user = userEvent.setup()
    const fetchMock = installFetch((url) => {
      if (url === "/api/v1/lots?limit=50") return jsonResponse({ items: [], next_cursor: null })
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)
    expect(await screen.findByRole("heading", { name: "No stored device trace yet" })).toBeVisible()
    await user.type(screen.getByRole("textbox", { name: "Exact device ID" }), "DEV-STG2DEMO-0001-0001")
    await user.click(screen.getByRole("button", { name: "Open trace" }))

    expect(screen.getByRole("heading", { name: "Check the device ID format" })).toBeVisible()
    expect(fetchMock.mock.calls.some(([input]) => urlOf(input).includes("/devices/"))).toBe(false)
  })

  it("shows a header request ID for a generic error and retries successfully", async () => {
    window.history.replaceState({}, "", `/traces?device=${deviceId}`)
    const user = userEvent.setup()
    let attempts = 0
    installFetch((url) => {
      if (url !== `/api/v1/devices/${deviceId}/trace`) throw new Error(`Unexpected URL: ${url}`)
      attempts += 1
      if (attempts === 1) {
        return jsonResponse(
          { unavailable: true },
          503,
          new Headers({ "x-request-id": "req_header_503" }),
        )
      }
      return jsonResponse(makeTrace())
    })

    render(<App />)
    const alert = await screen.findByRole("alert")
    expect(within(alert).getByRole("heading", { name: "Trace could not be loaded" })).toBeVisible()
    expect(within(alert).getByText(/req_header_503/)).toBeVisible()
    await user.click(within(alert).getByRole("button", { name: "Try again" }))
    expect(await screen.findByRole("heading", { level: 2, name: deviceId })).toBeVisible()
    expect(attempts).toBe(2)
  })

  it("rejects unknown fields in a successful closed-schema response", async () => {
    window.history.replaceState({}, "", `/traces?device=${deviceId}`)
    installFetch((url) => {
      if (url === `/api/v1/devices/${deviceId}/trace`) {
        return jsonResponse({ ...makeTrace(), private_truth: "must-not-render" })
      }
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)
    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText(/did not match the frozen trace contract/)).toBeVisible()
    expect(screen.queryByText("must-not-render")).not.toBeInTheDocument()
  })

  it("rejects a lot detail containing a device owned by another lot", async () => {
    const otherLotId = "LOT-01K1ABCD-0002"
    const otherDevice = {
      ...device,
      device_id: "DEV-01K1ABCD-0002-0001",
      lot_id: otherLotId,
    }
    installFetch((url) => {
      if (url === "/api/v1/lots?limit=50") return jsonResponse({ items: [lot], next_cursor: null })
      if (url === `/api/v1/lots/${lotId}?device_limit=200`) {
        return jsonResponse({ ...lotDetail, devices: { items: [otherDevice], next_cursor: null } })
      }
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)
    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText(/did not match the frozen trace contract/)).toBeVisible()
    expect(screen.queryByText(otherDevice.device_id)).not.toBeInTheDocument()
  })

  it.each([
    {
      invariant: "a non-completed route exit",
      mutate: (trace: DeviceTrace) => {
        const exit = trace.events.find((event) => event.kind === "process_exit")
        if (exit) exit.state = "failed"
      },
    },
    {
      invariant: "a complete route without a test-result event",
      mutate: (trace: DeviceTrace) => {
        trace.events = trace.events.filter((event) => event.kind !== "test_result")
      },
    },
    {
      invariant: "an unstable TST site assignment",
      mutate: (trace: DeviceTrace) => {
        const event = trace.events.find((candidate) => candidate.route_step === 4)
        if (event) event.site_id = 3
      },
    },
    {
      invariant: "a passing result with a failure code",
      mutate: (trace: DeviceTrace) => {
        if (trace.final_result) trace.final_result.failure_codes = ["ELECTRICAL_REJECT"]
      },
    },
  ])("rejects $invariant", async ({ mutate }) => {
    window.history.replaceState({}, "", `/traces?device=${deviceId}`)
    const invalidTrace = makeTrace()
    mutate(invalidTrace)
    installFetch((url) => {
      if (url === `/api/v1/devices/${deviceId}/trace`) return jsonResponse(invalidTrace)
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)
    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText(/did not match the frozen trace contract/)).toBeVisible()
    expect(screen.queryByRole("heading", { level: 2, name: deviceId })).not.toBeInTheDocument()
  })

  it("preserves the selected device when the active Trace Explorer link is clicked", async () => {
    window.history.replaceState({}, "", `/traces?device=${deviceId}`)
    const user = userEvent.setup()
    const fetchMock = installFetch((url) => {
      if (url === `/api/v1/devices/${deviceId}/trace`) return jsonResponse(makeTrace())
      throw new Error(`Unexpected URL: ${url}`)
    })

    render(<App />)
    expect(await screen.findByRole("heading", { level: 2, name: deviceId })).toBeVisible()
    await user.click(screen.getByRole("link", { name: "Trace Explorer" }))

    expect(window.location.search).toBe(`?device=${deviceId}`)
    expect(screen.getByRole("heading", { level: 2, name: deviceId })).toBeVisible()
    const traceCalls = fetchMock.mock.calls.filter(([input]) => urlOf(input).includes("/devices/"))
    expect(traceCalls).toHaveLength(1)
  })
})
