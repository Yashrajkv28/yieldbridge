import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react"
import {
  ApiError,
  discoverLatestDeviceId,
  getDeviceTrace,
  type DeviceTrace,
  type RouteStep,
  type StationId,
  type TraceEvent,
} from "./api"
import "./TraceExplorer.css"

type Language = "en" | "ja"
type TraceState =
  | { status: "loading"; discovery: boolean }
  | { status: "empty" }
  | { status: "invalid" }
  | { status: "not_found"; deviceId: string; requestId: string | null }
  | { status: "error"; message: string; requestId: string | null }
  | { status: "ready"; trace: DeviceTrace }

const deviceIdPattern = /^DEV-[0-9A-HJKMNP-TV-Z]{8}-\d{4}-\d{4}$/

const route: { step: RouteStep; stationId: StationId; name: Record<Language, string> }[] = [
  { step: 1, stationId: "PKG-01", name: { en: "Die bonding", ja: "ダイボンディング" } },
  { step: 2, stationId: "PKG-02", name: { en: "Wire bonding", ja: "ワイヤボンディング" } },
  { step: 3, stationId: "TST-01", name: { en: "Test handling", ja: "テストハンドリング" } },
  { step: 4, stationId: "TST-02", name: { en: "Electrical test", ja: "電気試験" } },
]

const copy = {
  en: {
    eyebrow: "Digital thread / accepted events",
    title: "Trace Explorer",
    description: "Follow one fictional device through its complete packaging-to-test route.",
    stage: "Stage 2 vertical slice",
    searchLabel: "Exact device ID",
    searchPlaceholder: "DEV-XXXXXXXX-0001-0001",
    searchHint: "Search is exact and case-sensitive. IDs come only from the local simulator.",
    searchAction: "Open trace",
    latest: "Finding the latest stored device…",
    loading: "Loading accepted trace events…",
    emptyHeading: "No stored device trace yet",
    emptyBody: "Run the local Stage 2 simulator once. The newest stored device will be discovered here automatically.",
    invalidHeading: "Check the device ID format",
    invalidBody: "Enter a complete fictional ID in the format DEV-XXXXXXXX-0001-0001.",
    notFoundHeading: "Device trace not found",
    notFoundBody: "No accepted trace matches this exact device ID in the local database.",
    errorHeading: "Trace could not be loaded",
    retry: "Try again",
    requestId: "Request ID",
    device: "Device",
    run: "Simulation run",
    lot: "Lot",
    site: "Test site",
    result: "Final result",
    route: "Route",
    unassigned: "Not assigned",
    pending: "Pending",
    complete: "Complete · 4 of 4 stations",
    incomplete: "Incomplete · accepted events missing",
    simulated: "Simulated",
    routeHeading: "Route-ordered trace",
    routeDescription: "Measurements are shown exactly as returned by the validated local API, with their registered units.",
    step: "Route step",
    acceptedEvents: "accepted events",
    noEvents: "No accepted events for this route step",
    entered: "Entry state",
    exited: "Exit state",
    notRecorded: "Not recorded",
    measurements: "Measurements",
    noMeasurements: "No measurements recorded",
    warnings: "Data-quality warnings",
    incidents: "Related incidents",
    noIncidents: "No related incidents",
    noIncidentsBody: "This accepted device trace is not linked to an incident.",
    boundaryHeading: "Accepted-data boundary",
    boundaryBody:
      "This trace contains accepted events only. Excluded or quarantined telemetry never appears here; rejection records belong in Audit / About.",
    pass: "Pass",
    fail: "Fail",
    valid: "Valid",
    anomalous: "Anomalous",
    missing: "Missing",
  },
  ja: {
    eyebrow: "デジタルスレッド / 受理済みイベント",
    title: "トレース検索",
    description: "1台の架空デバイスをパッケージングから試験まで追跡します。",
    stage: "ステージ2 垂直スライス",
    searchLabel: "完全一致デバイスID",
    searchPlaceholder: "DEV-XXXXXXXX-0001-0001",
    searchHint: "完全一致・大文字小文字を区別します。IDはローカルシミュレーター専用です。",
    searchAction: "トレースを開く",
    latest: "最新の保存済みデバイスを検索中…",
    loading: "受理済みトレースイベントを読み込み中…",
    emptyHeading: "保存済みデバイストレースがありません",
    emptyBody: "ローカルのステージ2シミュレーターを実行すると、最新デバイスを自動検出します。",
    invalidHeading: "デバイスID形式を確認してください",
    invalidBody: "DEV-XXXXXXXX-0001-0001 形式の完全な架空IDを入力してください。",
    notFoundHeading: "デバイストレースが見つかりません",
    notFoundBody: "ローカルデータベースにこの完全一致IDの受理済みトレースはありません。",
    errorHeading: "トレースを読み込めませんでした",
    retry: "再試行",
    requestId: "リクエストID",
    device: "デバイス",
    run: "シミュレーション実行",
    lot: "ロット",
    site: "テストサイト",
    result: "最終結果",
    route: "ルート",
    unassigned: "未割当",
    pending: "保留中",
    complete: "完了 · 4/4 ステーション",
    incomplete: "未完了 · 受理済みイベント不足",
    simulated: "シミュレーション",
    routeHeading: "ルート順トレース",
    routeDescription: "測定値と登録単位は、検証済みローカルAPIの応答どおりに表示されます。",
    step: "ルート工程",
    acceptedEvents: "件の受理済みイベント",
    noEvents: "このルート工程の受理済みイベントはありません",
    entered: "入場状態",
    exited: "退出状態",
    notRecorded: "記録なし",
    measurements: "測定値",
    noMeasurements: "測定値なし",
    warnings: "データ品質警告",
    incidents: "関連インシデント",
    noIncidents: "関連インシデントなし",
    noIncidentsBody: "この受理済みデバイストレースはインシデントに紐づいていません。",
    boundaryHeading: "受理データ境界",
    boundaryBody:
      "このトレースには受理済みイベントのみが含まれます。除外または隔離されたテレメトリは表示されず、拒否記録は監査・情報画面で扱います。",
    pass: "合格",
    fail: "不合格",
    valid: "有効",
    anomalous: "異常",
    missing: "欠損",
  },
} as const

function formatMeasurementValue(value: number | null): string {
  return value === null ? "—" : String(value)
}

function formatTimestamp(value: string, language: Language): string {
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return new Intl.DateTimeFormat(language === "ja" ? "ja-JP" : "en-GB", {
    dateStyle: "medium",
    timeStyle: "medium",
    timeZone: "UTC",
  }).format(date)
}

function TraceMessage({
  kind,
  heading,
  body,
  requestId,
  requestIdLabel,
  onRetry,
  retryLabel,
}: {
  kind: "loading" | "empty" | "warning" | "error"
  heading: string
  body?: string
  requestId?: string | null
  requestIdLabel?: string
  onRetry?: () => void
  retryLabel?: string
}) {
  return (
    <section className={`trace-message trace-message--${kind}`} role={kind === "error" ? "alert" : "status"} aria-live="polite">
      <span className="trace-message__signal" aria-hidden="true" />
      <div>
        <h2>{heading}</h2>
        {body && <p>{body}</p>}
        {requestId && <p className="request-id">{requestIdLabel ?? "Request ID"}: <code>{requestId}</code></p>}
        {onRetry && retryLabel && (
          <button className="secondary-button" type="button" onClick={onRetry}>
            {retryLabel}
          </button>
        )}
      </div>
    </section>
  )
}

function StationCard({
  routeStep,
  events,
  language,
}: {
  routeStep: (typeof route)[number]
  events: TraceEvent[]
  language: Language
}) {
  const text = copy[language]
  const orderedEvents = [...events].sort(
    (left, right) => left.sequence_number - right.sequence_number || left.timestamp.localeCompare(right.timestamp),
  )
  const entry = orderedEvents.find((event) => event.kind === "process_enter")
  const exit = [...orderedEvents].reverse().find((event) => event.kind === "process_exit")
  const measurements = orderedEvents.flatMap((event) =>
    event.measurements.map((measurement) => ({ eventId: event.event_id, measurement })),
  )
  const warnings = [...new Set(orderedEvents.flatMap((event) => event.data_quality_warning_codes))]
  const lastEvent = orderedEvents.at(-1)

  return (
    <li className={`trace-station${events.length === 0 ? " trace-station--missing" : ""}`}>
      <header className="trace-station__header">
        <div className="trace-station__number" aria-hidden="true">{String(routeStep.step).padStart(2, "0")}</div>
        <div>
          <p>{text.step} {routeStep.step}</p>
          <h3>{routeStep.stationId} <span>· {routeStep.name[language]}</span></h3>
        </div>
        <span className={`station-event-count${events.length === 0 ? " station-event-count--empty" : ""}`}>
          {events.length} {text.acceptedEvents}
        </span>
      </header>

      {events.length === 0 ? (
        <p className="trace-station__empty">{text.noEvents}</p>
      ) : (
        <>
          <dl className="state-pair">
            <div>
              <dt>{text.entered}</dt>
              <dd>{entry?.state ?? text.notRecorded}</dd>
            </div>
            <div>
              <dt>{text.exited}</dt>
              <dd>{exit?.state ?? text.notRecorded}</dd>
            </div>
          </dl>

          <div className="measurement-block">
            <h4>{text.measurements}</h4>
            {measurements.length === 0 ? (
              <p className="measurement-empty">{text.noMeasurements}</p>
            ) : (
              <ul className="measurement-list">
                {measurements.map(({ eventId, measurement }, index) => (
                  <li key={`${eventId}-${measurement.name}-${index}`}>
                    <span className="measurement-name">{measurement.name}</span>
                    <strong>{formatMeasurementValue(measurement.value)} <span>{measurement.unit}</span></strong>
                    <span className={`quality quality--${measurement.quality}`}>
                      {text[measurement.quality]}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {warnings.length > 0 && (
            <div className="quality-warning" role="note">
              <strong>{text.warnings}</strong>
              <ul>{warnings.map((warning) => <li key={warning}><code>{warning}</code></li>)}</ul>
            </div>
          )}

          {lastEvent && (
            <p className="last-event">
              <span>SEQ {lastEvent.sequence_number}</span>
              <time dateTime={lastEvent.timestamp}>{formatTimestamp(lastEvent.timestamp, language)} UTC</time>
            </p>
          )}
        </>
      )}
    </li>
  )
}

function TraceResult({ trace, language }: { trace: DeviceTrace; language: Language }) {
  const text = copy[language]
  const eventsByStep = useMemo(() => {
    const grouped = new Map<RouteStep, TraceEvent[]>()
    route.forEach(({ step }) => grouped.set(step, []))
    trace.events.forEach((event) => grouped.get(event.route_step)?.push(event))
    return grouped
  }, [trace])
  const result = trace.final_result?.result ?? trace.device.result

  return (
    <div className="trace-results">
      <section className="trace-identity" aria-label={text.device}>
        <div className="trace-identity__lead">
          <span className="simulated-pill">{text.simulated}</span>
          <p>{text.device}</p>
          <h2>{trace.device.device_id}</h2>
          <span className={`result-pill result-pill--${result ?? "pending"}`}>
            {result === "pass" ? text.pass : result === "fail" ? text.fail : text.pending}
          </span>
        </div>
        <dl className="trace-facts">
          <div><dt>{text.run}</dt><dd>{trace.device.simulation_run_id}</dd></div>
          <div><dt>{text.lot}</dt><dd>{trace.device.lot_id}</dd></div>
          <div><dt>{text.site}</dt><dd>{trace.device.site_id ? `SITE-${trace.device.site_id}` : text.unassigned}</dd></div>
          <div><dt>{text.result}</dt><dd>{result === "pass" ? text.pass : result === "fail" ? text.fail : text.pending}</dd></div>
          <div className="trace-facts__route">
            <dt>{text.route}</dt>
            <dd className={trace.route_complete ? "route-complete" : "route-incomplete"}>
              <span aria-hidden="true" />{trace.route_complete ? text.complete : text.incomplete}
            </dd>
          </div>
        </dl>
      </section>

      <section className="trace-route" aria-labelledby="trace-route-heading">
        <div className="section-heading">
          <div>
            <p className="section-kicker">PKG-01 → PKG-02 → TST-01 → TST-02</p>
            <h2 id="trace-route-heading">{text.routeHeading}</h2>
            <p className="section-description">{text.routeDescription}</p>
          </div>
          <span className={`route-status ${trace.route_complete ? "route-status--complete" : "route-status--incomplete"}`}>
            {trace.route_complete ? text.complete : text.incomplete}
          </span>
        </div>
        <ol className="trace-timeline">
          {route.map((routeStep) => (
            <StationCard
              key={routeStep.stationId}
              routeStep={routeStep}
              events={eventsByStep.get(routeStep.step) ?? []}
              language={language}
            />
          ))}
        </ol>
      </section>

      <div className="trace-bottom-grid">
        <section className="incident-empty" aria-labelledby="related-incidents-heading">
          <p className="section-kicker">{language === "en" ? "Incident linkage" : "インシデント連携"}</p>
          <h2 id="related-incidents-heading">{text.incidents}</h2>
          {trace.related_incident_ids.length === 0 ? (
            <div className="incident-empty__body">
              <span aria-hidden="true">0</span>
              <div><strong>{text.noIncidents}</strong><p>{text.noIncidentsBody}</p></div>
            </div>
          ) : (
            <ul className="incident-id-list">
              {trace.related_incident_ids.map((incidentId) => <li key={incidentId}><code>{incidentId}</code></li>)}
            </ul>
          )}
        </section>

        <aside className="accepted-boundary" aria-labelledby="accepted-boundary-heading">
          <p className="section-kicker">{language === "en" ? "Trace integrity" : "トレース完全性"}</p>
          <h2 id="accepted-boundary-heading">{text.boundaryHeading}</h2>
          <p>{text.boundaryBody}</p>
        </aside>
      </div>
    </div>
  )
}

export function TraceExplorer({ language }: { language: Language }) {
  const text = copy[language]
  const initialDevice = new URLSearchParams(window.location.search).get("device") ?? ""
  const [searchValue, setSearchValue] = useState(initialDevice)
  const [loadVersion, setLoadVersion] = useState(0)
  const [state, setState] = useState<TraceState>({ status: "loading", discovery: !initialDevice })
  const activeController = useRef<AbortController | null>(null)

  const loadFromLocation = useCallback(async () => {
    activeController.current?.abort()
    const controller = new AbortController()
    activeController.current = controller
    const requestedDeviceId = new URLSearchParams(window.location.search).get("device")?.trim() ?? ""

    if (requestedDeviceId && !deviceIdPattern.test(requestedDeviceId)) {
      setState({ status: "invalid" })
      return
    }

    setState({ status: "loading", discovery: !requestedDeviceId })

    try {
      const deviceId = requestedDeviceId || (await discoverLatestDeviceId(controller.signal))
      if (!deviceId) {
        setState({ status: "empty" })
        return
      }
      if (!requestedDeviceId) {
        const url = new URL(window.location.href)
        url.searchParams.set("device", deviceId)
        window.history.replaceState({}, "", `${url.pathname}${url.search}`)
        setSearchValue(deviceId)
      }
      const trace = await getDeviceTrace(deviceId, controller.signal)
      setState({ status: "ready", trace })
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return
      if (error instanceof ApiError && error.status === 404) {
        setState({ status: "not_found", deviceId: requestedDeviceId, requestId: error.requestId })
        return
      }
      setState({
        status: "error",
        message: error instanceof Error ? error.message : "The local API could not be reached.",
        requestId: error instanceof ApiError ? error.requestId : null,
      })
    }
  }, [])

  useEffect(() => {
    void loadFromLocation()
    return () => activeController.current?.abort()
  }, [loadFromLocation, loadVersion])

  useEffect(() => {
    const handlePopState = () => {
      setSearchValue(new URLSearchParams(window.location.search).get("device") ?? "")
      setLoadVersion((version) => version + 1)
    }
    window.addEventListener("popstate", handlePopState)
    return () => window.removeEventListener("popstate", handlePopState)
  }, [])

  function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const deviceId = searchValue.trim()
    if (!deviceIdPattern.test(deviceId)) {
      activeController.current?.abort()
      setState({ status: "invalid" })
      return
    }
    const url = new URL(window.location.href)
    url.searchParams.set("device", deviceId)
    window.history.pushState({}, "", `${url.pathname}${url.search}`)
    setSearchValue(deviceId)
    setLoadVersion((version) => version + 1)
  }

  return (
    <>
      <header className="page-heading trace-page-heading">
        <div>
          <p className="page-heading__eyebrow">{text.eyebrow}</p>
          <h1>{text.title}</h1>
          <p>{text.description}</p>
        </div>
        <span className="foundation-chip">{text.stage}</span>
      </header>

      <form className="trace-search" role="search" onSubmit={handleSearch} noValidate>
        <div className="trace-search__field">
          <label htmlFor="device-id-search">{text.searchLabel}</label>
          <input
            id="device-id-search"
            name="device"
            value={searchValue}
            placeholder={text.searchPlaceholder}
            autoComplete="off"
            spellCheck={false}
            aria-describedby="device-search-hint"
            onChange={(event) => setSearchValue(event.target.value)}
          />
          <span id="device-search-hint">{text.searchHint}</span>
        </div>
        <button type="submit">{text.searchAction}</button>
      </form>

      {state.status === "loading" && (
        <TraceMessage kind="loading" heading={state.discovery ? text.latest : text.loading} />
      )}
      {state.status === "empty" && (
        <TraceMessage kind="empty" heading={text.emptyHeading} body={text.emptyBody} />
      )}
      {state.status === "invalid" && (
        <TraceMessage kind="warning" heading={text.invalidHeading} body={text.invalidBody} />
      )}
      {state.status === "not_found" && (
        <TraceMessage
          kind="error"
          heading={text.notFoundHeading}
          body={`${text.notFoundBody} (${state.deviceId})`}
          requestId={state.requestId}
          requestIdLabel={text.requestId}
        />
      )}
      {state.status === "error" && (
        <TraceMessage
          kind="error"
          heading={text.errorHeading}
          body={state.message}
          requestId={state.requestId}
          requestIdLabel={text.requestId}
          onRetry={() => setLoadVersion((version) => version + 1)}
          retryLabel={text.retry}
        />
      )}
      {state.status === "ready" && <TraceResult trace={state.trace} language={language} />}
    </>
  )
}
