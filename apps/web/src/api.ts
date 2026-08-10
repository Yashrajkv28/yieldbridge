export type StationId = "PKG-01" | "PKG-02" | "TST-01" | "TST-02"
export type RouteStep = 1 | 2 | 3 | 4
export type SiteId = 1 | 2 | 3 | 4
export type DeviceResult = "pass" | "fail"

export type UserRole = "operator" | "engineer" | "admin" | "auditor"
export type AuthUser = { id: string; username: string; role: UserRole }
export type AuthSession = AuthUser & { accessToken: string; expiresAt: number }

const SESSION_KEY = "yieldbridge.local.session.v1"

export function readSession(): AuthSession | null {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY)
    if (!raw) return null
    const value = JSON.parse(raw) as Partial<AuthSession>
    const roles: UserRole[] = ["operator", "engineer", "admin", "auditor"]
    if (
      typeof value.id !== "string" || typeof value.username !== "string" ||
      typeof value.accessToken !== "string" || typeof value.expiresAt !== "number" ||
      !roles.includes(value.role as UserRole) || value.expiresAt <= Date.now()
    ) {
      try { sessionStorage.removeItem(SESSION_KEY) } catch { /* In-memory auth can still continue. */ }
      return null
    }
    return value as AuthSession
  } catch {
    return null
  }
}

export function saveSession(session: AuthSession): void {
  try { sessionStorage.setItem(SESSION_KEY, JSON.stringify(session)) } catch { /* Session remains in React memory. */ }
}

export function clearSession(): void {
  try { sessionStorage.removeItem(SESSION_KEY) } catch { /* Nothing else to clear. */ }
}

export async function authorizedFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const session = readSession()
  const headers = new Headers(init.headers)
  if (!headers.has("Accept")) headers.set("Accept", "application/json")
  if (session && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${session.accessToken}`)
  const response = await fetch(input, { ...init, headers })
  if (response.status === 401 && session) {
    clearSession()
    window.dispatchEvent(new CustomEvent("yieldbridge:unauthorized"))
  }
  return response
}

export type Page<T> = {
  items: T[]
  next_cursor: string | null
}

export type LotSummary = {
  lot_id: string
  simulation_run_id: string
  ordinal: number
  status: "created" | "in_progress" | "completed" | "aborted"
  planned_devices: number
  completed_devices: number
  pass_count: number
  fail_count: number
  yield_value: number | null
  data_status: "available" | "insufficient_data"
  started_at: string | null
  completed_at: string | null
  simulated: true
}

export type DeviceSummary = {
  device_id: string
  lot_id: string
  simulation_run_id: string
  ordinal: number
  status: "created" | "in_process" | "completed" | "failed_route"
  site_id: SiteId | null
  result: DeviceResult | null
  simulated: true
}

export type LotDetail = {
  lot: LotSummary
  devices: Page<DeviceSummary>
  failure_code_counts: Record<string, number>
}

export type Measurement = {
  name: string
  value: number | null
  unit: string
  quality: "valid" | "anomalous" | "missing"
  event_timestamp: string | null
}

export type TraceEvent = {
  event_id: string
  timestamp: string
  sequence_number: number
  station_id: StationId
  route_step: RouteStep
  kind: "process_enter" | "process_exit" | "telemetry" | "test_result"
  state: string
  site_id: SiteId | null
  measurements: Measurement[]
  data_quality_warning_codes: string[]
}

export type DeviceTrace = {
  device: DeviceSummary
  route_complete: boolean
  events: TraceEvent[]
  final_result: {
    result: DeviceResult
    failure_codes: string[]
    test_result_id: string
  } | null
  related_incident_ids: string[]
  simulated: true
}

export type Problem = {
  error: {
    code: string
    message: string
    request_id: string
    details: { field: string | null; reason: string }[]
  }
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(message: string, status = 0, code = "network_error", requestId: string | null = null) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

const lotStatuses = ["created", "in_progress", "completed", "aborted"] as const
const deviceStatuses = ["created", "in_process", "completed", "failed_route"] as const
const eventKinds = ["process_enter", "process_exit", "telemetry", "test_result"] as const
const stationIds = ["PKG-01", "PKG-02", "TST-01", "TST-02"] as const
const qualities = ["valid", "anomalous", "missing"] as const
const lotIdPattern = /^LOT-[0-9A-HJKMNP-TV-Z]{8}-\d{4}$/
const deviceIdPattern = /^DEV-[0-9A-HJKMNP-TV-Z]{8}-\d{4}-\d{4}$/
const rfc3339MillisecondsPattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function hasExactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const actual = Object.keys(value)
  return actual.length === keys.length && actual.every((key) => keys.includes(key))
}

function isOneOf<T extends string>(value: unknown, choices: readonly T[]): value is T {
  return typeof value === "string" && choices.includes(value as T)
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string"
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value)
}

function isNonnegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0
}

function isTimestamp(value: unknown): value is string {
  return (
    typeof value === "string" &&
    rfc3339MillisecondsPattern.test(value) &&
    !Number.isNaN(Date.parse(value))
  )
}

function isNullableTimestamp(value: unknown): value is string | null {
  return value === null || isTimestamp(value)
}

function isSiteId(value: unknown): value is SiteId | null {
  return value === null || value === 1 || value === 2 || value === 3 || value === 4
}

function isDeviceResult(value: unknown): value is DeviceResult | null {
  return value === null || value === "pass" || value === "fail"
}

function isLotSummary(value: unknown): value is LotSummary {
  return (
    isRecord(value) &&
    hasExactKeys(value, [
      "lot_id", "simulation_run_id", "ordinal", "status", "planned_devices", "completed_devices",
      "pass_count", "fail_count", "yield_value", "data_status", "started_at", "completed_at", "simulated",
    ]) &&
    typeof value.lot_id === "string" && lotIdPattern.test(value.lot_id) &&
    typeof value.simulation_run_id === "string" && value.simulation_run_id.startsWith("run_") &&
    isPositiveInteger(value.ordinal) &&
    Number(value.lot_id.slice(-4)) === value.ordinal &&
    isOneOf(value.status, lotStatuses) &&
    isNonnegativeInteger(value.planned_devices) &&
    isNonnegativeInteger(value.completed_devices) &&
    isNonnegativeInteger(value.pass_count) &&
    isNonnegativeInteger(value.fail_count) &&
    (value.yield_value === null || isFiniteNumber(value.yield_value)) &&
    (value.data_status === "available" || value.data_status === "insufficient_data") &&
    isNullableTimestamp(value.started_at) &&
    isNullableTimestamp(value.completed_at) &&
    value.simulated === true
  )
}

function isDeviceSummary(value: unknown): value is DeviceSummary {
  return (
    isRecord(value) &&
    hasExactKeys(value, [
      "device_id", "lot_id", "simulation_run_id", "ordinal", "status", "site_id", "result", "simulated",
    ]) &&
    typeof value.device_id === "string" && deviceIdPattern.test(value.device_id) &&
    typeof value.lot_id === "string" && lotIdPattern.test(value.lot_id) &&
    value.device_id.slice(4, 17) === value.lot_id.slice(4) &&
    typeof value.simulation_run_id === "string" && value.simulation_run_id.startsWith("run_") &&
    isPositiveInteger(value.ordinal) &&
    Number(value.device_id.slice(-4)) === value.ordinal &&
    isOneOf(value.status, deviceStatuses) &&
    isSiteId(value.site_id) &&
    isDeviceResult(value.result) &&
    value.simulated === true
  )
}

function isMeasurement(value: unknown): value is Measurement {
  return (
    isRecord(value) &&
    hasExactKeys(value, ["name", "value", "unit", "quality", "event_timestamp"]) &&
    typeof value.name === "string" && value.name.length > 0 &&
    (value.value === null || isFiniteNumber(value.value)) &&
    typeof value.unit === "string" &&
    isOneOf(value.quality, qualities) &&
    (value.quality === "missing" ? value.value === null : value.value !== null) &&
    isNullableTimestamp(value.event_timestamp)
  )
}

function isTraceEvent(value: unknown): value is TraceEvent {
  const routeMatchesStation =
    isRecord(value) &&
    ((value.route_step === 1 && value.station_id === "PKG-01") ||
      (value.route_step === 2 && value.station_id === "PKG-02") ||
      (value.route_step === 3 && value.station_id === "TST-01") ||
      (value.route_step === 4 && value.station_id === "TST-02"))
  return (
    isRecord(value) &&
    hasExactKeys(value, [
      "event_id", "timestamp", "sequence_number", "station_id", "route_step", "kind", "state", "site_id",
      "measurements", "data_quality_warning_codes",
    ]) &&
    typeof value.event_id === "string" && value.event_id.startsWith("evt_") &&
    isTimestamp(value.timestamp) &&
    isPositiveInteger(value.sequence_number) &&
    isOneOf(value.station_id, stationIds) &&
    (value.route_step === 1 || value.route_step === 2 || value.route_step === 3 || value.route_step === 4) &&
    routeMatchesStation &&
    isOneOf(value.kind, eventKinds) &&
    typeof value.state === "string" && value.state.length > 0 &&
    isSiteId(value.site_id) &&
    Array.isArray(value.measurements) &&
    value.measurements.every(isMeasurement) &&
    Array.isArray(value.data_quality_warning_codes) &&
    value.data_quality_warning_codes.every((code) => typeof code === "string" && code.length > 0)
  )
}

function isPage<T>(value: unknown, itemGuard: (item: unknown) => item is T): value is Page<T> {
  return (
    isRecord(value) &&
    hasExactKeys(value, ["items", "next_cursor"]) &&
    Array.isArray(value.items) &&
    value.items.every(itemGuard) &&
    isNullableString(value.next_cursor)
  )
}

function isLotDetail(value: unknown): value is LotDetail {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["lot", "devices", "failure_code_counts"]) ||
    !isLotSummary(value.lot) ||
    !isPage(value.devices, isDeviceSummary) ||
    !isRecord(value.failure_code_counts) ||
    !Object.entries(value.failure_code_counts).every(
      ([code, count]) => code.length > 0 && isNonnegativeInteger(count),
    )
  ) return false

  const detail = value as LotDetail
  return detail.devices.items.every(
    (device) =>
      device.lot_id === detail.lot.lot_id &&
      device.simulation_run_id === detail.lot.simulation_run_id,
  )
}

function isDeviceTrace(value: unknown): value is DeviceTrace {
  const finalResult = value && isRecord(value) ? value.final_result : undefined
  const events: TraceEvent[] | null =
    isRecord(value) && Array.isArray(value.events) && value.events.every(isTraceEvent)
      ? value.events
      : null
  const validFinalResult =
    finalResult === null ||
    (isRecord(finalResult) &&
      hasExactKeys(finalResult, ["result", "failure_codes", "test_result_id"]) &&
      (finalResult.result === "pass" || finalResult.result === "fail") &&
      Array.isArray(finalResult.failure_codes) &&
      finalResult.failure_codes.every((code) => typeof code === "string") &&
      typeof finalResult.test_result_id === "string")

  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["device", "route_complete", "events", "final_result", "related_incident_ids", "simulated"]) ||
    !isDeviceSummary(value.device) ||
    typeof value.route_complete !== "boolean" ||
    events === null ||
    !validFinalResult ||
    !Array.isArray(value.related_incident_ids) ||
    !value.related_incident_ids.every((id) => typeof id === "string" && id.length > 0) ||
    value.simulated !== true
  ) return false

  const device = value.device
  const typedFinalResult = finalResult as DeviceTrace["final_result"]
  const completeRouteFacts = ([1, 2, 3, 4] as const).every((step) =>
    events.some((event) => event.route_step === step && event.kind === "process_enter") &&
    events.some(
      (event) => event.route_step === step && event.kind === "process_exit" && event.state === "completed",
    ),
  )
  const tstEvents = events.filter((event) => event.route_step === 3 || event.route_step === 4)
  const stableTestSite = tstEvents.length === 0
    ? device.site_id === null
    : device.site_id !== null && tstEvents.every((event) => event.site_id === device.site_id)
  const packagingSitesAreEmpty = events
    .filter((event) => event.route_step === 1 || event.route_step === 2)
    .every((event) => event.site_id === null)
  const failureCodesAreConsistent =
    typedFinalResult === null ||
    (typedFinalResult.result === "pass"
      ? typedFinalResult.failure_codes.length === 0
      : typedFinalResult.failure_codes.length > 0) &&
      new Set(typedFinalResult.failure_codes).size === typedFinalResult.failure_codes.length

  return (
    (typedFinalResult === null ? device.result === null : device.result === typedFinalResult.result) &&
    (value.route_complete
      ? completeRouteFacts &&
        typedFinalResult !== null &&
        events.some((event) => event.route_step === 4 && event.kind === "test_result")
      : typedFinalResult === null) &&
    stableTestSite &&
    packagingSitesAreEmpty &&
    failureCodesAreConsistent
  )
}

function parseProblem(value: unknown): Problem | null {
  if (!isRecord(value) || !isRecord(value.error)) return null
  const error = value.error
  if (
    typeof error.code !== "string" ||
    typeof error.message !== "string" ||
    typeof error.request_id !== "string" ||
    !Array.isArray(error.details)
  ) {
    return null
  }
  return value as Problem
}

async function requestJson<T>(
  path: string,
  guard: (value: unknown) => value is T,
  signal?: AbortSignal,
): Promise<T> {
  let response: Response
  try {
    response = await authorizedFetch(path, { headers: { Accept: "application/json" }, signal })
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error
    throw new ApiError("The local API could not be reached.")
  }

  const responseRequestId = response.headers?.get?.("x-request-id") ?? null
  let payload: unknown
  try {
    payload = await response.json()
  } catch {
    throw new ApiError(
      "The local API returned an unreadable response.",
      response.status,
      "invalid_response",
      responseRequestId,
    )
  }

  if (!response.ok) {
    const problem = parseProblem(payload)
    throw new ApiError(
      problem?.error.message ?? "The local API rejected the request.",
      response.status,
      problem?.error.code ?? "request_failed",
      problem?.error.request_id ?? responseRequestId,
    )
  }

  if (!guard(payload)) {
    throw new ApiError(
      "The local API response did not match the frozen trace contract.",
      response.status,
      "invalid_response",
      responseRequestId,
    )
  }

  return payload
}

export function getLots(cursor?: string, signal?: AbortSignal): Promise<Page<LotSummary>> {
  const search = new URLSearchParams({ limit: "50" })
  if (cursor) search.set("cursor", cursor)
  return requestJson(`/api/v1/lots?${search.toString()}`, (value): value is Page<LotSummary> => isPage(value, isLotSummary), signal)
}

export async function getLot(lotId: string, signal?: AbortSignal, deviceCursor?: string): Promise<LotDetail> {
  const search = new URLSearchParams({ device_limit: "200" })
  if (deviceCursor) search.set("device_cursor", deviceCursor)
  const detail = await requestJson(
    `/api/v1/lots/${encodeURIComponent(lotId)}?${search.toString()}`,
    isLotDetail,
    signal,
  )
  if (detail.lot.lot_id !== lotId) {
    throw new ApiError("The local API returned a mismatched lot.", 200, "invalid_response")
  }
  return detail
}

export async function getDeviceTrace(deviceId: string, signal?: AbortSignal): Promise<DeviceTrace> {
  const trace = await requestJson(`/api/v1/devices/${encodeURIComponent(deviceId)}/trace`, isDeviceTrace, signal)
  if (trace.device.device_id !== deviceId) {
    throw new ApiError("The local API returned a mismatched device trace.", 200, "invalid_response")
  }
  return trace
}

function lotRecency(lot: LotSummary): number {
  const timestamp = lot.completed_at ?? lot.started_at
  return timestamp ? Date.parse(timestamp) || 0 : 0
}

export async function discoverLatestDeviceId(signal?: AbortSignal): Promise<string | null> {
  const lots: LotSummary[] = []
  let cursor: string | null = null
  const seenLotCursors = new Set<string>()

  do {
    const page = await getLots(cursor ?? undefined, signal)
    lots.push(...page.items)
    cursor = page.next_cursor
    if (cursor && seenLotCursors.has(cursor)) {
      throw new ApiError("The local API repeated a lot page cursor.", 200, "invalid_response")
    }
    if (cursor) seenLotCursors.add(cursor)
  } while (cursor)

  const newestFirst = [...lots].sort(
    (left, right) => lotRecency(right) - lotRecency(left) || right.ordinal - left.ordinal,
  )

  for (const lot of newestFirst) {
    const devices: DeviceSummary[] = []
    const seenDeviceCursors = new Set<string>()
    let deviceCursor: string | null = null
    do {
      const detail = await getLot(lot.lot_id, signal, deviceCursor ?? undefined)
      devices.push(...detail.devices.items)
      deviceCursor = detail.devices.next_cursor
      if (deviceCursor && seenDeviceCursors.has(deviceCursor)) {
        throw new ApiError("The local API repeated a device page cursor.", 200, "invalid_response")
      }
      if (deviceCursor) seenDeviceCursors.add(deviceCursor)
    } while (deviceCursor)
    const newestDevice = devices.sort((left, right) => right.ordinal - left.ordinal)[0]
    if (newestDevice) return newestDevice.device_id
  }

  return null
}

export type FactorySummary = {
  factory_id: "SIM-FAB-01"; name: string; current_run_id: string | null; station_count: 4; simulated: true
}
export type StationState = "idle" | "running" | "warning" | "stopped" | "maintenance"
export type StationSummary = {
  station_id: StationId; factory_id: "SIM-FAB-01"; route_step: RouteStep; display_name: string
  station_type: "die_bonder" | "wire_bonder" | "test_handler" | "electrical_tester"
  state: StationState; config_version: string; latest_measurements: Measurement[]
  last_event_at: string | null; simulated: true
}
export type TelemetryPoint = {
  event_id: string; station_id: StationId; device_id: string | null; lot_id: string | null
  site_id: SiteId | null; sequence_number: number; measurement: Measurement; simulated: true
}
export type KpiValue = {
  metric: "overall_yield" | "first_pass_yield" | "throughput" | "station_utilization" |
    "active_incidents" | "site_yield" | "electrical_reject_rate"
  value: number | null; unit: "ratio" | "devices_per_sim_hour" | "count"
  numerator: number | null; denominator: number | null
  data_status: "available" | "insufficient_data"; definition_version: "kpi-v1"
}
export type KpiOverview = {
  run_id: string | null; window_start: string | null; window_end: string | null
  values: KpiValue[]; simulated: true
}
export type Hypothesis = "PKG_ALIGNMENT_DRIFT" | "HANDLER_CONTACT_DEGRADATION" | "HANDLER_THERMAL_INSTABILITY" | "TESTER_CALIBRATION_OFFSET" | "UPSTREAM_LOT_QUALITY" | "INSUFFICIENT_EVIDENCE"
export type Candidate = {
  hypothesis: Hypothesis; score: number; score_version: "candidate-score-v1"
  confidence_label: "strongly_supported" | "possible" | "insufficient_evidence"
  components: { temporal_precedence: number; affected_population_match: number; statistical_association: number; fault_signature_match: number; data_quality_score: number }; evidence_ids: string[]
}
export type Evidence = {
  evidence_id: string; incident_id: string; incident_version: number; evidence_type: "temporal" | "population" | "association" | "signature" | "data_quality"
  metric_key: string; value: number | string | boolean; unit: string | null
  window_start: string; window_end: string; sample_size: number; method_version: string; simulated: true
}
export type IncidentSummary = {
  incident_id: string; run_id: string; version: number; title_key: string
  severity: "info" | "warning" | "critical"
  status: "open" | "acknowledged" | "monitoring" | "resolved" | "closed"
  window_start: string; window_end: string; affected_count: number
  affected_lot_ids: string[]; affected_site_ids: number[]; latest_analysis_id: string | null; simulated: true
}
export type VerifiedAnalysis = {
  analysis_id: string; incident_id: string; incident_version: number
  analysis_mode: "gemini_assisted" | "deterministic" | "deterministic_fallback"
  provider: "gemini" | "deterministic"; provider_model: string | null
  leading_hypothesis: Hypothesis; leading_score: number
  confidence_label: "strongly_supported" | "possible" | "insufficient_evidence"
  claims: unknown[]; alternatives: { hypothesis: Hypothesis; score: number; evidence_ids: string[] }[]
  recommended_actions: { action_code: SafeActionCode; hypothesis: Hypothesis; evidence_ids: string[] }[]
  limitation_codes: string[]; verification_status: "passed"; verifier_version: string
  render: { template_version: string; headline: string; claim_sentences: string[]; action_labels: string[] }
  created_at: string; simulated: true
}
export type IncidentDetail = {
  incident: IncidentSummary; evidence: Evidence[]; candidates: Candidate[]
  analysis: VerifiedAnalysis | null; allowed_transitions: IncidentSummary["status"][]; simulated: true
}
export type SimulationRun = {
  run_id: string; run_token: string; factory_id: "SIM-FAB-01"; source_run_id: string | null
  mode: "normal" | "blinded_fault"; state: "provisioning" | "running" | "paused" | "completed" | "reset" | "failed"
  desired_state: "running" | "paused" | "reset" | null; health: "healthy" | "degraded" | "failed"
  seed: number; speed_multiplier: number; devices_per_lot: number; lot_count: number; version: number
  last_issued_command_version: number; last_applied_command_version: number; pending_command_id: string | null
  simulator_version: string | null; created_at: string; started_at: string | null; completed_at: string | null
  failure_code: string | null; simulated: true
}
export type SafeActionCode =
  | "SIM_INSPECT_ALIGNMENT_TREND"
  | "SIM_RECALIBRATE_AND_REPLAY"
  | "SIM_ISOLATE_SITE_AND_RETEST"
  | "SIM_RECORD_CONTACT_INSPECTION"
  | "SIM_VERIFY_CHAMBER_CONTROL"
  | "SIM_VERIFY_SOAK_DURATION"
  | "SIM_COLLECT_MORE_EVIDENCE"
export type MaintenanceEvent = {
  maintenance_id: string; run_id: string; incident_id: string; station_id: StationId
  incident_version: number; action_code: SafeActionCode; notes: string | null; outcome_code: string | null
  recorded_by: AuthUser; recorded_at: string; audit_id: string; simulated: true
}
export type IncidentNoteResult = {
  incident: IncidentSummary
  audit_id: string
}
export type GroundTruthReveal = {
  run_id: string; incident_id: string; analysis_id: string
  exact_scenario: "pkg_alignment_drift" | "handler_site3_contact_degradation" | "handler_thermal_instability" | "normal"
  true_hypothesis: "PKG_ALIGNMENT_DRIFT" | "HANDLER_CONTACT_DEGRADATION" | "HANDLER_THERMAL_INSTABILITY" | null
  affected_station_id: StationId | null; affected_site_id: SiteId | null
  fault_start_ordinal: number | null; fault_end_ordinal: number | null; prediction_matched: boolean | null
  revealed_at: string; audit_id: string; disclaimer: "Confirmed simulated ground truth only"; simulated: true
}
export type Job = {
  job_id: string; job_type: "incident_analysis" | "simulation_pause" | "simulation_resume" | "simulation_reset" | "blinded_fault_activation"; resource_id: string
  status: "queued" | "running" | "succeeded" | "failed" | "fallback_succeeded"
  command_version: number | null; created_at: string; completed_at: string | null
  result_resource_id: string | null; safe_failure_code: string | null
}
export type AuditEntry = {
  audit_id: string; actor_user_id: string | null; actor_role: string | null; action: string
  resource_type: string; resource_id: string; request_id: string; before_version: number | null
  after_version: number | null; occurred_at: string; details: Record<string, unknown>; entry_hash: string
}
export type QuarantineEntry = {
  quarantine_id: string; received_at: string; topic: string; raw_sha256: string
  event_id_if_parseable: string | null; reason_code: string; redacted_excerpt: string | null
  resolution_status: "open" | "reviewed"
}

async function operationalRequest<T>(
  path: string,
  validate: (value: unknown) => value is T,
  init: RequestInit = {},
): Promise<T> {
  let response: Response
  try {
    response = await authorizedFetch(path, init)
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error
    throw new ApiError("The local API could not be reached.")
  }
  const requestId = response.headers?.get?.("x-request-id") ?? null
  let payload: unknown
  try { payload = await response.json() } catch {
    throw new ApiError("The local API returned an unreadable response.", response.status, "invalid_response", requestId)
  }
  if (!response.ok) {
    const problem = parseProblem(payload)
    const direct = isRecord(payload) && isRecord(payload.detail) ? payload.detail : null
    throw new ApiError(
      problem?.error.message ?? (direct && typeof direct.message === "string" ? direct.message : "The local API rejected the request."),
      response.status,
      problem?.error.code ?? (direct && typeof direct.code === "string" ? direct.code : "request_failed"),
      problem?.error.request_id ?? requestId,
    )
  }
  if (!validate(payload)) throw new ApiError("The local API response did not match its closed contract.", response.status, "invalid_response", requestId)
  return payload
}

function isPageOf<T>(value: unknown, guard: (item: unknown) => item is T): value is Page<T> {
  return isPage(value, guard)
}
function isFactory(value: unknown): value is FactorySummary {
  return isRecord(value) && hasExactKeys(value, ["factory_id", "name", "current_run_id", "station_count", "simulated"]) &&
    value.factory_id === "SIM-FAB-01" && typeof value.name === "string" && isNullableString(value.current_run_id) &&
    value.station_count === 4 && value.simulated === true
}
function isStation(value: unknown): value is StationSummary {
  return isRecord(value) && hasExactKeys(value, ["station_id", "factory_id", "route_step", "display_name", "station_type", "state", "config_version", "latest_measurements", "last_event_at", "simulated"]) &&
    isOneOf(value.station_id, stationIds) && value.factory_id === "SIM-FAB-01" && [1, 2, 3, 4].includes(value.route_step as number) &&
    typeof value.display_name === "string" && typeof value.station_type === "string" &&
    ["idle", "running", "warning", "stopped", "maintenance"].includes(String(value.state)) &&
    typeof value.config_version === "string" && Array.isArray(value.latest_measurements) && value.latest_measurements.every(isMeasurement) &&
    isNullableTimestamp(value.last_event_at) && value.simulated === true
}
function isTelemetry(value: unknown): value is TelemetryPoint {
  return isRecord(value) && hasExactKeys(value, ["event_id", "station_id", "device_id", "lot_id", "site_id", "sequence_number", "measurement", "simulated"]) &&
    typeof value.event_id === "string" && isOneOf(value.station_id, stationIds) && isNullableString(value.device_id) &&
    isNullableString(value.lot_id) && isSiteId(value.site_id) && isPositiveInteger(value.sequence_number) &&
    isMeasurement(value.measurement) && value.simulated === true
}
function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string")
}
function isUnitInterval(value: unknown): value is number {
  return isFiniteNumber(value) && value >= 0 && value <= 1
}
const hypotheses = ["PKG_ALIGNMENT_DRIFT", "HANDLER_CONTACT_DEGRADATION", "HANDLER_THERMAL_INSTABILITY", "TESTER_CALIBRATION_OFFSET", "UPSTREAM_LOT_QUALITY", "INSUFFICIENT_EVIDENCE"] as const satisfies readonly Hypothesis[]
const componentKeys = ["temporal_precedence", "affected_population_match", "statistical_association", "fault_signature_match", "data_quality_score"] as const
function isKpiValue(value: unknown): value is KpiValue {
  return isRecord(value) && hasExactKeys(value, ["metric", "value", "unit", "numerator", "denominator", "data_status", "definition_version"]) &&
    isOneOf(value.metric, ["overall_yield", "first_pass_yield", "throughput", "station_utilization", "active_incidents", "site_yield", "electrical_reject_rate"] as const) &&
    (value.value === null || isFiniteNumber(value.value)) && isOneOf(value.unit, ["ratio", "devices_per_sim_hour", "count"] as const) &&
    (value.numerator === null || isNonnegativeInteger(value.numerator)) && (value.denominator === null || isFiniteNumber(value.denominator)) &&
    isOneOf(value.data_status, ["available", "insufficient_data"] as const) && value.definition_version === "kpi-v1"
}
function isKpi(value: unknown): value is KpiOverview {
  return isRecord(value) && hasExactKeys(value, ["run_id", "window_start", "window_end", "values", "simulated"]) &&
    isNullableString(value.run_id) && isNullableTimestamp(value.window_start) && isNullableTimestamp(value.window_end) &&
    Array.isArray(value.values) && value.values.every(isKpiValue) && value.simulated === true
}
function isIncident(value: unknown): value is IncidentSummary {
  return isRecord(value) && hasExactKeys(value, ["incident_id", "run_id", "version", "title_key", "severity", "status", "window_start", "window_end", "affected_count", "affected_lot_ids", "affected_site_ids", "latest_analysis_id", "simulated"]) &&
    typeof value.incident_id === "string" && typeof value.run_id === "string" && isPositiveInteger(value.version) &&
    typeof value.title_key === "string" && isOneOf(value.severity, ["info", "warning", "critical"] as const) &&
    isOneOf(value.status, ["open", "acknowledged", "monitoring", "resolved", "closed"] as const) &&
    isTimestamp(value.window_start) && isTimestamp(value.window_end) && isNonnegativeInteger(value.affected_count) &&
    isStringArray(value.affected_lot_ids) && value.affected_lot_ids.every((item) => lotIdPattern.test(item)) &&
    Array.isArray(value.affected_site_ids) && value.affected_site_ids.every((item) => isSiteId(item) && item !== null) &&
    isNullableString(value.latest_analysis_id) && value.simulated === true
}
function isCandidate(value: unknown): value is Candidate {
  return isRecord(value) && hasExactKeys(value, ["hypothesis", "score", "score_version", "confidence_label", "components", "evidence_ids"]) &&
    isOneOf(value.hypothesis, hypotheses) && isUnitInterval(value.score) && value.score_version === "candidate-score-v1" &&
    isOneOf(value.confidence_label, ["strongly_supported", "possible", "insufficient_evidence"] as const) &&
    isRecord(value.components) && hasExactKeys(value.components, componentKeys) && Object.values(value.components).every(isUnitInterval) && isStringArray(value.evidence_ids)
}
function isEvidence(value: unknown): value is Evidence {
  return isRecord(value) && hasExactKeys(value, ["evidence_id", "incident_id", "incident_version", "evidence_type", "metric_key", "value", "unit", "window_start", "window_end", "sample_size", "method_version", "simulated"]) &&
    typeof value.evidence_id === "string" && typeof value.incident_id === "string" && isPositiveInteger(value.incident_version) &&
    isOneOf(value.evidence_type, ["temporal", "population", "association", "signature", "data_quality"] as const) && typeof value.metric_key === "string" &&
    (typeof value.value === "string" || typeof value.value === "boolean" || isFiniteNumber(value.value)) && isNullableString(value.unit) &&
    isTimestamp(value.window_start) && isTimestamp(value.window_end) && isNonnegativeInteger(value.sample_size) &&
    typeof value.method_version === "string" && value.simulated === true
}
function isEvidenceIds(value: unknown): value is string[] { return isStringArray(value) && value.length <= 20 }
const safeActionCodes = [
  "SIM_INSPECT_ALIGNMENT_TREND", "SIM_RECALIBRATE_AND_REPLAY", "SIM_ISOLATE_SITE_AND_RETEST",
  "SIM_RECORD_CONTACT_INSPECTION", "SIM_VERIFY_CHAMBER_CONTROL", "SIM_VERIFY_SOAK_DURATION",
  "SIM_COLLECT_MORE_EVIDENCE",
] as const satisfies readonly SafeActionCode[]
function isSafeActionCode(value: unknown): value is SafeActionCode { return isOneOf(value, safeActionCodes) }
function isAlternative(value: unknown): value is VerifiedAnalysis["alternatives"][number] {
  return isRecord(value) && hasExactKeys(value, ["hypothesis", "score", "evidence_ids"]) && isOneOf(value.hypothesis, hypotheses) && isUnitInterval(value.score) && isEvidenceIds(value.evidence_ids)
}
function isRecommendedAction(value: unknown): value is VerifiedAnalysis["recommended_actions"][number] {
  return isRecord(value) && hasExactKeys(value, ["action_code", "hypothesis", "evidence_ids"]) && isSafeActionCode(value.action_code) && isOneOf(value.hypothesis, hypotheses) && isEvidenceIds(value.evidence_ids)
}
function isClaim(value: unknown): boolean {
  if (!isRecord(value) || typeof value.claim_type !== "string" || !isOneOf(value.hypothesis, hypotheses)) return false
  if (value.claim_type === "candidate_score") return hasExactKeys(value, ["claim_type", "hypothesis", "asserted_score", "score_version", "evidence_ids"]) && isUnitInterval(value.asserted_score) && value.score_version === "candidate-score-v1" && isEvidenceIds(value.evidence_ids)
  if (value.claim_type === "component_value") return hasExactKeys(value, ["claim_type", "hypothesis", "component", "asserted_value", "evidence_ids"]) && typeof value.component === "string" && isUnitInterval(value.asserted_value) && isEvidenceIds(value.evidence_ids)
  if (["evidence_observation", "population_comparison", "temporal_order"].includes(value.claim_type)) return hasExactKeys(value, ["claim_type", "hypothesis", "evidence_id", "evidence_value_path", "asserted_value", "unit"]) && typeof value.evidence_id === "string" && typeof value.evidence_value_path === "string" && (typeof value.asserted_value === "string" || typeof value.asserted_value === "boolean" || isFiniteNumber(value.asserted_value)) && isNullableString(value.unit)
  return false
}
function isRender(value: unknown): value is VerifiedAnalysis["render"] {
  return isRecord(value) && hasExactKeys(value, ["template_version", "headline", "claim_sentences", "action_labels"]) &&
    typeof value.template_version === "string" && typeof value.headline === "string" && isStringArray(value.claim_sentences) && isStringArray(value.action_labels)
}
function isAnalysis(value: unknown): value is VerifiedAnalysis {
  return isRecord(value) && hasExactKeys(value, ["analysis_id", "incident_id", "incident_version", "analysis_mode", "provider", "provider_model", "leading_hypothesis", "leading_score", "confidence_label", "claims", "alternatives", "recommended_actions", "limitation_codes", "verification_status", "verifier_version", "render", "created_at", "simulated"]) &&
    typeof value.analysis_id === "string" && typeof value.incident_id === "string" && isPositiveInteger(value.incident_version) &&
    isOneOf(value.analysis_mode, ["gemini_assisted", "deterministic", "deterministic_fallback"] as const) &&
    isOneOf(value.provider, ["gemini", "deterministic"] as const) && isNullableString(value.provider_model) &&
    isOneOf(value.leading_hypothesis, hypotheses) && isUnitInterval(value.leading_score) &&
    isOneOf(value.confidence_label, ["strongly_supported", "possible", "insufficient_evidence"] as const) &&
    Array.isArray(value.claims) && value.claims.every(isClaim) && Array.isArray(value.alternatives) && value.alternatives.every(isAlternative) &&
    Array.isArray(value.recommended_actions) && value.recommended_actions.every(isRecommendedAction) && isStringArray(value.limitation_codes) && value.limitation_codes.every((item) => ["SIMULATED_ONLY", "DATA_QUALITY_LIMITED", "SAMPLE_SIZE_LIMITED"].includes(item)) && value.limitation_codes.includes("SIMULATED_ONLY") &&
    value.verification_status === "passed" && value.verifier_version === "reasoning-verifier-v1" && isRender(value.render) && isTimestamp(value.created_at) && value.simulated === true
}
function isIncidentDetail(value: unknown): value is IncidentDetail {
  return isRecord(value) && hasExactKeys(value, ["incident", "evidence", "candidates", "analysis", "allowed_transitions", "simulated"]) &&
    isIncident(value.incident) && Array.isArray(value.evidence) && value.evidence.every(isEvidence) &&
    Array.isArray(value.candidates) && value.candidates.every(isCandidate) && (value.analysis === null || isAnalysis(value.analysis)) &&
    Array.isArray(value.allowed_transitions) && value.allowed_transitions.every((item) => isOneOf(item, ["open", "acknowledged", "monitoring", "resolved", "closed"] as const)) && value.simulated === true
}
function isIncidentNoteResult(value: unknown): value is IncidentNoteResult {
  return isRecord(value) && hasExactKeys(value, ["incident", "audit_id"]) &&
    isIncident(value.incident) && typeof value.audit_id === "string" && value.audit_id.length > 0
}
function isRun(value: unknown): value is SimulationRun {
  return isRecord(value) && hasExactKeys(value, ["run_id", "run_token", "factory_id", "source_run_id", "mode", "state", "desired_state", "health", "seed", "speed_multiplier", "devices_per_lot", "lot_count", "version", "last_issued_command_version", "last_applied_command_version", "pending_command_id", "simulator_version", "created_at", "started_at", "completed_at", "failure_code", "simulated"]) &&
    typeof value.run_id === "string" && typeof value.run_token === "string" && value.factory_id === "SIM-FAB-01" && isNullableString(value.source_run_id) &&
    isOneOf(value.mode, ["normal", "blinded_fault"] as const) && isOneOf(value.state, ["provisioning", "running", "paused", "completed", "reset", "failed"] as const) &&
    (value.desired_state === null || isOneOf(value.desired_state, ["running", "paused", "reset"] as const)) && isOneOf(value.health, ["healthy", "degraded", "failed"] as const) &&
    isNonnegativeInteger(value.seed) && isFiniteNumber(value.speed_multiplier) && value.speed_multiplier > 0 && isPositiveInteger(value.devices_per_lot) && isPositiveInteger(value.lot_count) &&
    isPositiveInteger(value.version) && isNonnegativeInteger(value.last_issued_command_version) && isNonnegativeInteger(value.last_applied_command_version) &&
    value.last_applied_command_version <= value.last_issued_command_version && isNullableString(value.pending_command_id) && isNullableString(value.simulator_version) &&
    isTimestamp(value.created_at) && isNullableTimestamp(value.started_at) && isNullableTimestamp(value.completed_at) && isNullableString(value.failure_code) && value.simulated === true
}
function isAuthUser(value: unknown): value is AuthUser {
  return isRecord(value) && hasExactKeys(value, ["id", "username", "role"]) && typeof value.id === "string" &&
    typeof value.username === "string" && isOneOf(value.role, ["operator", "engineer", "admin", "auditor"] as const)
}
function isMaintenance(value: unknown): value is MaintenanceEvent {
  return isRecord(value) && hasExactKeys(value, ["maintenance_id", "run_id", "incident_id", "station_id", "incident_version", "action_code", "notes", "outcome_code", "recorded_by", "recorded_at", "audit_id", "simulated"]) &&
    typeof value.maintenance_id === "string" && typeof value.run_id === "string" && typeof value.incident_id === "string" &&
    isOneOf(value.station_id, stationIds) && isPositiveInteger(value.incident_version) && isSafeActionCode(value.action_code) &&
    isNullableString(value.notes) && isNullableString(value.outcome_code) && isAuthUser(value.recorded_by) &&
    isTimestamp(value.recorded_at) && typeof value.audit_id === "string" && value.simulated === true
}
function isGroundTruthReveal(value: unknown): value is GroundTruthReveal {
  if (!isRecord(value) || !hasExactKeys(value, ["run_id", "incident_id", "analysis_id", "exact_scenario", "true_hypothesis", "affected_station_id", "affected_site_id", "fault_start_ordinal", "fault_end_ordinal", "prediction_matched", "revealed_at", "audit_id", "disclaimer", "simulated"])) return false
  const scenarios = ["pkg_alignment_drift", "handler_site3_contact_degradation", "handler_thermal_instability", "normal"] as const
  const hypotheses = ["PKG_ALIGNMENT_DRIFT", "HANDLER_CONTACT_DEGRADATION", "HANDLER_THERMAL_INSTABILITY"] as const
  const ordinal = (item: unknown) => item === null || isPositiveInteger(item)
  if (!(typeof value.run_id === "string" && typeof value.incident_id === "string" && typeof value.analysis_id === "string" &&
    isOneOf(value.exact_scenario, scenarios) && (value.true_hypothesis === null || isOneOf(value.true_hypothesis, hypotheses)) &&
    (value.affected_station_id === null || isOneOf(value.affected_station_id, stationIds)) && isSiteId(value.affected_site_id) &&
    ordinal(value.fault_start_ordinal) && ordinal(value.fault_end_ordinal) &&
    (value.prediction_matched === null || typeof value.prediction_matched === "boolean") && isTimestamp(value.revealed_at) &&
    typeof value.audit_id === "string" && value.disclaimer === "Confirmed simulated ground truth only" && value.simulated === true)) return false
  const expected: Record<GroundTruthReveal["exact_scenario"], GroundTruthReveal["true_hypothesis"]> = {
    pkg_alignment_drift: "PKG_ALIGNMENT_DRIFT",
    handler_site3_contact_degradation: "HANDLER_CONTACT_DEGRADATION",
    handler_thermal_instability: "HANDLER_THERMAL_INSTABILITY",
    normal: null,
  }
  return value.true_hypothesis === expected[value.exact_scenario]
}
function isJob(value: unknown): value is Job {
  return isRecord(value) && hasExactKeys(value, ["job_id", "job_type", "resource_id", "status", "command_version", "created_at", "completed_at", "result_resource_id", "safe_failure_code"]) &&
    typeof value.job_id === "string" && isOneOf(value.job_type, ["incident_analysis", "simulation_pause", "simulation_resume", "simulation_reset", "blinded_fault_activation"] as const) && typeof value.resource_id === "string" &&
    isOneOf(value.status, ["queued", "running", "succeeded", "failed", "fallback_succeeded"] as const) &&
    (value.command_version === null || isPositiveInteger(value.command_version)) && isTimestamp(value.created_at) && isNullableTimestamp(value.completed_at) &&
    isNullableString(value.result_resource_id) && isNullableString(value.safe_failure_code)
}
function containsForbiddenTruth(value: unknown): boolean {
  const forbidden = ["ground_truth", "hidden_truth", "exact_fault", "fault_scenario", "scenario", "exact_scenario", "true_cause", "fault_start_ordinal", "fault_end_ordinal", "formula_id", "private_config"]
  if (typeof value === "string") {
    const normalized = value.toLowerCase().replaceAll(/[^a-z0-9]+/g, "_")
    return forbidden.some((fragment) => normalized.includes(fragment))
  }
  if (Array.isArray(value)) return value.some(containsForbiddenTruth)
  if (!isRecord(value)) return false
  return Object.entries(value).some(([key, nested]) => {
    const normalized = key.toLowerCase().replaceAll(/[^a-z0-9]+/g, "_")
    return forbidden.some((fragment) => normalized.includes(fragment)) || containsForbiddenTruth(nested)
  })
}
function isAudit(value: unknown): value is AuditEntry {
  return isRecord(value) && hasExactKeys(value, ["audit_id", "actor_user_id", "actor_role", "action", "resource_type", "resource_id", "request_id", "before_version", "after_version", "occurred_at", "details", "entry_hash"]) &&
    typeof value.audit_id === "string" && isNullableString(value.actor_user_id) && isNullableString(value.actor_role) && typeof value.action === "string" &&
    typeof value.resource_type === "string" && typeof value.resource_id === "string" && typeof value.request_id === "string" &&
    (value.before_version === null || isNonnegativeInteger(value.before_version)) && (value.after_version === null || isNonnegativeInteger(value.after_version)) &&
    isTimestamp(value.occurred_at) && isRecord(value.details) && !containsForbiddenTruth(value.details) && typeof value.entry_hash === "string" && /^[0-9a-f]{64}$/i.test(value.entry_hash)
}
function isQuarantine(value: unknown): value is QuarantineEntry {
  return isRecord(value) && hasExactKeys(value, ["quarantine_id", "received_at", "topic", "raw_sha256", "event_id_if_parseable", "reason_code", "redacted_excerpt", "resolution_status"]) &&
    typeof value.quarantine_id === "string" && isTimestamp(value.received_at) && typeof value.topic === "string" &&
    typeof value.raw_sha256 === "string" && /^[0-9a-f]{64}$/i.test(value.raw_sha256) && isNullableString(value.event_id_if_parseable) &&
    typeof value.reason_code === "string" && isNullableString(value.redacted_excerpt) && isOneOf(value.resolution_status, ["open", "reviewed"] as const)
}

export async function login(username: string, password: string): Promise<AuthSession> {
  const token = await operationalRequest("/api/v1/auth/login", (value): value is {
    access_token: string; token_type: "bearer"; expires_in: number; user: AuthUser
  } => isRecord(value) && hasExactKeys(value, ["access_token", "token_type", "expires_in", "user"]) &&
    typeof value.access_token === "string" && value.token_type === "bearer" && isPositiveInteger(value.expires_in) &&
    isRecord(value.user) && hasExactKeys(value.user, ["id", "username", "role"]) && typeof value.user.id === "string" &&
    typeof value.user.username === "string" && ["operator", "engineer", "admin", "auditor"].includes(String(value.user.role)), {
      method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ username, password }),
    })
  const session = { ...token.user, accessToken: token.access_token, expiresAt: Date.now() + token.expires_in * 1000 }
  saveSession(session)
  return session
}

export function getFactories(signal?: AbortSignal) { return operationalRequest("/api/v1/factories?limit=50", (v): v is Page<FactorySummary> => isPageOf(v, isFactory), { signal }) }
export function getStations(signal?: AbortSignal) { return operationalRequest("/api/v1/stations?factory_id=SIM-FAB-01&limit=50", (v): v is Page<StationSummary> => isPageOf(v, isStation), { signal }) }
export function getStation(id: StationId, signal?: AbortSignal) { return operationalRequest(`/api/v1/stations/${id}`, isStation, { signal }) }
export function getStationTelemetry(id: StationId, from: string, to: string, signal?: AbortSignal) {
  const query = new URLSearchParams({ from, to, limit: "100" })
  return operationalRequest(`/api/v1/stations/${id}/telemetry?${query}`, (v): v is Page<TelemetryPoint> => isPageOf(v, isTelemetry), { signal })
}
export function getKpis(signal?: AbortSignal) { return operationalRequest("/api/v1/kpis/overview", isKpi, { signal }) }
export function getIncidents(signal?: AbortSignal) { return operationalRequest("/api/v1/incidents?limit=50", (v): v is Page<IncidentSummary> => isPageOf(v, isIncident), { signal }) }
export function getIncident(id: string, signal?: AbortSignal) { return operationalRequest(`/api/v1/incidents/${encodeURIComponent(id)}`, isIncidentDetail, { signal }) }
export function getCurrentSimulation(signal?: AbortSignal) {
  return operationalRequest("/api/v1/simulations/current", (v): v is { run: SimulationRun | null } => isRecord(v) && hasExactKeys(v, ["run"]) && (v.run === null || isRun(v.run)), { signal })
}
export function getSimulation(runId: string, signal?: AbortSignal) {
  return operationalRequest(`/api/v1/simulations/${encodeURIComponent(runId)}`, (value): value is SimulationRun => isRun(value) && value.run_id === runId, { signal })
}
export function getSimulations(state: SimulationRun["state"], signal?: AbortSignal) {
  const search = new URLSearchParams({ state, limit: "20" })
  return operationalRequest(`/api/v1/simulations?${search}`, (value): value is Page<SimulationRun> => isPageOf(value, isRun), { signal })
}
export function createSimulation(body: { mode: "normal" | "blinded_fault"; seed: number; speed_multiplier: number; devices_per_lot: number; lot_count: number }) {
  return operationalRequest("/api/v1/simulations", isRun, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
}
export function replaySimulation(source: SimulationRun, speedMultiplier: number | null = null) {
  return operationalRequest(`/api/v1/simulations/${encodeURIComponent(source.run_id)}/replay`, (value): value is SimulationRun =>
    isRun(value) && value.mode === source.mode && value.source_run_id === source.run_id && value.run_id !== source.run_id, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": `replay-${source.run_id}-${source.version}-${speedMultiplier ?? "same"}` },
      body: JSON.stringify({ expected_version: source.version, speed_multiplier: speedMultiplier, confirmation: true }),
    })
}
export function commandSimulation(run: SimulationRun, action: "pause" | "resume" | "reset" | "inject-blinded-fault") {
  const confirmed = action === "reset" || action === "inject-blinded-fault"
  return operationalRequest(`/api/v1/simulations/${encodeURIComponent(run.run_id)}/${action}`, isJob, {
    method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": `${action}-${run.run_id}-${run.version}` },
    body: JSON.stringify({ expected_version: run.version, ...(confirmed ? { confirmation: true } : {}) }),
  })
}
export function analyzeIncident(incident: IncidentSummary) {
  return operationalRequest(`/api/v1/incidents/${encodeURIComponent(incident.incident_id)}/analyze`, (v): v is Job | VerifiedAnalysis => isJob(v) || isAnalysis(v), {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ expected_version: incident.version }),
  })
}
export function transitionIncident(incident: IncidentSummary, target_status: IncidentSummary["status"], note: string | null = null) {
  return operationalRequest(`/api/v1/incidents/${encodeURIComponent(incident.incident_id)}/transitions`, isIncident, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_version: incident.version, target_status, note }),
  })
}
export function addIncidentNote(incident: IncidentSummary, note: string) {
  return operationalRequest(`/api/v1/incidents/${encodeURIComponent(incident.incident_id)}/notes`, (value): value is IncidentNoteResult =>
    isIncidentNoteResult(value) && value.incident.incident_id === incident.incident_id &&
    value.incident.run_id === incident.run_id && value.incident.version === incident.version + 1, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected_version: incident.version, note }),
    })
}
export function recordMaintenance(incident: IncidentSummary, body: { station_id: StationId; action_code: SafeActionCode; notes: string | null; outcome_code: string | null }) {
  return operationalRequest(`/api/v1/incidents/${encodeURIComponent(incident.incident_id)}/maintenance`, (value): value is MaintenanceEvent =>
    isMaintenance(value) && value.incident_id === incident.incident_id && value.run_id === incident.run_id && value.incident_version === incident.version + 1, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected_version: incident.version, ...body }),
    })
}
export function revealGroundTruth(run: SimulationRun, incident: IncidentSummary, analysisId: string) {
  return operationalRequest(`/api/v1/simulations/${encodeURIComponent(run.run_id)}/reveal-ground-truth`, (value): value is GroundTruthReveal =>
    isGroundTruthReveal(value) && value.run_id === run.run_id && value.incident_id === incident.incident_id && value.analysis_id === analysisId, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ incident_id: incident.incident_id, analysis_id: analysisId, confirmation: true }),
    })
}
export function getJob(id: string, signal?: AbortSignal) { return operationalRequest(`/api/v1/jobs/${encodeURIComponent(id)}`, isJob, { signal }) }
export function getAudit(signal?: AbortSignal) { return operationalRequest("/api/v1/audit?limit=50", (v): v is Page<AuditEntry> => isPageOf(v, isAudit), { signal }) }
export function getQuarantine(signal?: AbortSignal) { return operationalRequest("/api/v1/quarantine?limit=50", (v): v is Page<QuarantineEntry> => isPageOf(v, isQuarantine), { signal }) }
