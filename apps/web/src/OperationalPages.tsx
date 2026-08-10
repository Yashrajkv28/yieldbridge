import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react"
import {
  addIncidentNote,
  ApiError,
  analyzeIncident,
  commandSimulation,
  createSimulation,
  getAudit,
  getCurrentSimulation,
  getFactories,
  getIncident,
  getIncidents,
  getJob,
  getKpis,
  getLots,
  getQuarantine,
  getSimulation,
  getSimulations,
  getStationTelemetry,
  getStations,
  recordMaintenance,
  replaySimulation,
  revealGroundTruth,
  transitionIncident,
  type AuditEntry,
  type AuthSession,
  type FactorySummary,
  type IncidentDetail,
  type IncidentNoteResult,
  type IncidentSummary,
  type Job,
  type KpiOverview,
  type LotSummary,
  type GroundTruthReveal,
  type MaintenanceEvent,
  type QuarantineEntry,
  type SafeActionCode,
  type SimulationRun,
  type StationId,
  type StationSummary,
  type TelemetryPoint,
} from "./api"

export type Language = "en" | "ja"

const labels = {
  en: {
    loading: "Loading validated local data…", retry: "Retry", unavailable: "Data unavailable",
    empty: "No simulated records yet", simulated: "SIMULATED / FICTIONAL", updated: "Last event",
  },
  ja: {
    loading: "検証済みローカルデータを読み込み中…", retry: "再試行", unavailable: "データを取得できません",
    empty: "シミュレーション記録はまだありません", simulated: "シミュレーション / 架空", updated: "最終イベント",
  },
} as const

type LoadState<T> = { state: "loading" } | { state: "ready"; data: T } | { state: "error"; error: ApiError }

function useLoad<T>(loader: (signal: AbortSignal) => Promise<T>, dependencies: unknown[] = []): [LoadState<T>, () => void] {
  const [version, setVersion] = useState(0)
  const [result, setResult] = useState<LoadState<T>>({ state: "loading" })
  useEffect(() => {
    const controller = new AbortController()
    setResult({ state: "loading" })
    loader(controller.signal).then((data) => setResult({ state: "ready", data })).catch((error: unknown) => {
      if (error instanceof DOMException && error.name === "AbortError") return
      setResult({ state: "error", error: error instanceof ApiError ? error : new ApiError("The local API could not be reached.") })
    })
    return () => controller.abort()
    // Loader functions are intentionally scoped at the callsite and refreshed through primitive dependencies.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, ...dependencies])
  return [result, () => setVersion((value) => value + 1)]
}

function PageHeader({ eyebrow, title, description, language }: { eyebrow: string; title: string; description: string; language: Language }) {
  return <header className="page-heading operational-heading">
    <div><p className="page-heading__eyebrow">{eyebrow}</p><h1>{title}</h1><p>{description}</p></div>
    <span className="simulation-chip"><span aria-hidden="true" />{labels[language].simulated}</span>
  </header>
}

function Remote({ state, retry, language, children }: { state: LoadState<unknown>; retry: () => void; language: Language; children: ReactNode }) {
  if (state.state === "loading") return <section className="remote-state" role="status"><span className="loader" aria-hidden="true" /><h2>{labels[language].loading}</h2></section>
  if (state.state === "error") return <section className="remote-state remote-state--error" role="alert">
    <span className="state-mark" aria-hidden="true">!</span><div><h2>{labels[language].unavailable}</h2><p>{state.error.message}</p>
      {state.error.requestId && <code>Request {state.error.requestId}</code>}<button className="button button--secondary" onClick={retry}>{labels[language].retry}</button></div>
  </section>
  return <>{children}</>
}

function formatTime(value: string | null, language: Language) {
  if (!value) return "—"
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? value : new Intl.DateTimeFormat(language === "ja" ? "ja-JP" : "en-GB", {
    dateStyle: "medium", timeStyle: "short", timeZone: "UTC",
  }).format(date) + " UTC"
}

function pretty(value: string) { return value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase()) }
function percent(value: number | null) { return value === null ? "—" : `${(value * 100).toFixed(1)}%` }
function bi(language: Language, en: string, ja: string) { return language === "ja" ? ja : en }
function stateLabel(language: Language, value: string) {
  if (language === "en") return pretty(value)
  return ({
    idle: "待機", running: "実行中", paused: "一時停止", completed: "完了", failed: "失敗",
    healthy: "正常", warning: "警告", open: "未対応", acknowledged: "確認済み",
    investigating: "調査中", resolved: "解決済み", closed: "終了", queued: "待機中",
    succeeded: "成功", fallback_succeeded: "フォールバック成功", normal: "正常ベースライン",
    blinded_fault: "ブラインド障害", provisioning: "準備中", reset: "リセット済み",
  } as Record<string, string>)[value] ?? value
}
function incidentTitle(language: Language, value: string) {
  if (language === "en") return ({
    "incident.deterministic_anomaly": "Deterministic simulated anomaly",
    "incident.synthetic_yield_shift": "Synthetic yield shift",
  } as Record<string, string>)[value] ?? pretty(value.replaceAll(".", "_"))
  return ({
    "incident.deterministic_anomaly": "決定論的異常",
    "incident.synthetic_yield_shift": "合成歩留まり変動",
    handler_contact_pattern: "ハンドラー接触パターン",
  } as Record<string, string>)[value] ?? value
}
function metricLabel(language: Language, value: string) {
  const japanese: Record<string, string> = {
    overall_yield: "総合歩留まり", first_pass_yield: "初回合格率", throughput: "スループット",
    active_incidents: "対応中インシデント", completed_devices: "完了デバイス数",
    failed_devices: "不合格デバイス数", tested_devices: "試験済みデバイス数",
  }
  return language === "ja" ? japanese[value] ?? value : pretty(value)
}
function delay(milliseconds: number) { return new Promise<void>((resolve) => window.setTimeout(resolve, milliseconds)) }

export function FactoryOverview({ language }: { language: Language }) {
  const [state, retry] = useLoad(async (signal) => {
    const [factories, stations, kpis, incidents, current] = await Promise.all([
      getFactories(signal), getStations(signal), getKpis(signal), getIncidents(signal), getCurrentSimulation(signal),
    ])
    return { factories: factories.items, stations: stations.items, kpis, incidents: incidents.items, current: current.run }
  })
  return <>
    <PageHeader language={language} eyebrow={bi(language, "01 / Flow visibility", "01 / 工程の可視化")} title={language === "ja" ? "工場概要" : "Factory Overview"}
      description={language === "ja" ? "架空のパッケージングから試験までを、検証済みローカルデータで確認します。" : "A fast, evidence-backed view of the fictional packaging-to-test line."} />
    <Remote state={state} retry={retry} language={language}>{state.state === "ready" && <FactoryContent {...state.data} language={language} />}</Remote>
  </>
}

function FactoryContent({ factories, stations, kpis, incidents, current, language }: {
  factories: FactorySummary[]; stations: StationSummary[]; kpis: KpiOverview; incidents: IncidentSummary[]; current: SimulationRun | null; language: Language
}) {
  const kpi = (metric: string) => kpis.values.find((item) => item.metric === metric)?.value ?? null
  const open = incidents.filter((item) => item.status !== "closed" && item.status !== "resolved")
  return <div className="page-stack">
    <section className="hero-status" aria-labelledby="factory-status-title">
      <div><p className="section-kicker">{factories[0]?.name ?? "SIM-FAB-01"}</p><h2 id="factory-status-title">{current ? `${stateLabel(language, current.state)} · ${current.run_token}` : bi(language, "No active simulation run", "実行中のシミュレーションなし")}</h2>
        <p>{current ? `Seed ${current.seed} · ${current.devices_per_lot} devices/lot · ${current.speed_multiplier}× simulated speed` : bi(language, "Latest completed accepted data remains visible. Start a new deterministic run from Simulation Control.", "最新の完了済み受理データを表示しています。シミュレーション制御から新しい決定論的実行を開始できます。")}</p></div>
      <span className={`state-badge state-badge--${current?.health ?? "idle"}`}>{stateLabel(language, current?.health ?? "idle")}</span>
    </section>
    <section className="metric-grid" aria-label={bi(language, "Key performance indicators", "主要業績評価指標")}>
      <Metric label={bi(language, "Overall yield", "総合歩留まり")} value={percent(kpi("overall_yield"))} meta={bi(language, "kpi-v1 / authoritative", "kpi-v1 / 正式値")} />
      <Metric label={bi(language, "First-pass yield", "初回合格率")} value={percent(kpi("first_pass_yield"))} meta={bi(language, "accepted results only", "受理済み結果のみ")} />
      <Metric label={bi(language, "Throughput", "スループット")} value={kpi("throughput")?.toFixed(1) ?? "—"} meta={bi(language, "devices / simulated hour", "デバイス / シミュレーション時間")} />
      <Metric label={bi(language, "Active incidents", "対応中インシデント")} value={String(open.length)} meta={bi(language, `${incidents.length} total in view`, `表示中 合計${incidents.length}件`)} tone={open.length ? "warning" : "normal"} />
    </section>
    <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Four-station route", "4ステーション工程")}</p><h2>{bi(language, "Packaging → test", "パッケージング → 試験")}</h2></div><span className="definition-tag">{bi(language, "LIVE LOCAL SNAPSHOT", "ローカル最新状態")}</span></div>
      {stations.length ? <ol className="live-route">{stations.sort((a, b) => a.route_step - b.route_step).map((station) => <li key={station.station_id}>
        <div className="route-index">0{station.route_step}</div><div><span>{pretty(station.station_type)}</span><strong>{station.station_id}</strong><small>{station.display_name}</small></div>
        <span className={`state-badge state-badge--${station.state}`}>{stateLabel(language, station.state)}</span>
      </li>)}</ol> : <Empty language={language} />}
    </section>
    <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Incident pulse", "インシデント状況")}</p><h2>{bi(language, "Recent simulated exceptions", "最近のシミュレーション例外")}</h2></div></div>
      {open.length ? <div className="compact-list">{open.slice(0, 4).map((incident) => <article key={incident.incident_id}><span className={`severity-dot severity-dot--${incident.severity}`} /><div><strong>{incidentTitle(language, incident.title_key)}</strong><small>{bi(language, `${incident.affected_count} affected · ${incident.status}`, `影響 ${incident.affected_count}件 · ${stateLabel(language, incident.status)}`)}</small></div><code>{incident.incident_id}</code></article>)}</div> : <Empty language={language} detail={bi(language, "No open deterministic incidents in the current local dataset.", "現在のローカルデータに未対応の決定論的インシデントはありません。")} />}
    </section>
  </div>
}

function Metric({ label, value, meta, tone = "normal" }: { label: string; value: string; meta: string; tone?: "normal" | "warning" }) {
  return <article className={`metric-card metric-card--${tone}`}><span>{label}</span><strong>{value}</strong><small>{meta}</small></article>
}
function Empty({ language, detail }: { language: Language; detail?: string }) {
  return <div className="inline-empty"><span aria-hidden="true">○</span><p><strong>{labels[language].empty}</strong>{detail && <small>{detail}</small>}</p></div>
}

export function StationDetailPage({ language }: { language: Language }) {
  const [selected, setSelected] = useState<StationId>("PKG-01")
  const [state, retry] = useLoad((signal) => getStations(signal))
  const station = state.state === "ready" ? state.data.items.find((item) => item.station_id === selected) ?? null : null
  return <>
    <PageHeader language={language} eyebrow={bi(language, "03 / Process context", "03 / 工程コンテキスト")} title={language === "ja" ? "ステーション詳細" : "Station Detail"}
      description={bi(language, "Inspect allowlisted measurements, registered units, and accepted-event context for one fictional station.", "架空ステーション1台の許可済み測定値、登録単位、受理イベントのコンテキストを確認します。")} />
    <Remote state={state} retry={retry} language={language}>{state.state === "ready" && <div className="page-stack">
      <div className="station-tabs" role="group" aria-label={bi(language, "Select a fictional station", "架空ステーションを選択")}>{state.data.items.map((item) => <button aria-pressed={selected === item.station_id} onClick={() => setSelected(item.station_id)} key={item.station_id}><span>0{item.route_step}</span>{item.station_id}</button>)}</div>
      {station && <section className="panel station-hero"><div><p className="section-kicker">{bi(language, `Route step 0${station.route_step} · ${pretty(station.station_type)}`, `工程 0${station.route_step} · ${station.station_type}`)}</p><h2>{station.display_name}</h2><p>{bi(language, "Configuration", "構成")} <code>{station.config_version}</code> · {labels[language].updated} {formatTime(station.last_event_at, language)}</p></div><span className={`state-badge state-badge--${station.state}`}>{stateLabel(language, station.state)}</span></section>}
      <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Latest accepted values", "最新の受理値")}</p><h2>{bi(language, "Registered measurements", "登録済み測定値")}</h2></div><span className="definition-tag">{bi(language, "UNITS PRESERVED", "単位を保持")}</span></div>
        {station?.latest_measurements.length ? <div className="measurement-grid">{station.latest_measurements.map((item) => <article key={item.name}><span>{pretty(item.name)}</span><strong>{item.value ?? "—"} <small>{item.unit}</small></strong><em className={`quality quality--${item.quality}`}>{stateLabel(language, item.quality)}</em></article>)}</div> : <Empty language={language} detail={bi(language, "No accepted measurement has reached this station yet.", "このステーションには受理済み測定値がまだありません。")} />}
      </section>
      <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "24 simulated-hour window", "24シミュレーション時間")}</p><h2>{bi(language, "Accepted telemetry trail", "受理済みテレメトリ")}</h2></div></div>
        {station && <StationTelemetry key={`${station.station_id}:${station.last_event_at ?? "none"}`} station={station} language={language} />}
      </section>
    </div>}</Remote>
  </>
}

function StationTelemetry({ station, language }: { station: StationSummary; language: Language }) {
  const telemetryWindow = useMemo(() => {
    const end = station.last_event_at ? new Date(station.last_event_at) : new Date()
    const start = new Date(end.valueOf() - 23.9 * 60 * 60 * 1000)
    return { from: start.toISOString(), to: end.toISOString() }
  }, [station.last_event_at])
  const [telemetry, retryTelemetry] = useLoad(
    (signal) => getStationTelemetry(station.station_id, telemetryWindow.from, telemetryWindow.to, signal),
    [station.station_id, telemetryWindow.from, telemetryWindow.to],
  )
  return <Remote state={telemetry} retry={retryTelemetry} language={language}>{telemetry.state === "ready" && <TelemetryTable points={telemetry.data.items} language={language} />}</Remote>
}

function TelemetryTable({ points, language }: { points: TelemetryPoint[]; language: Language }) {
  if (!points.length) return <Empty language={language} detail={bi(language, "No telemetry is present in the selected validated window.", "選択した検証済み期間にテレメトリはありません。")} />
  return <div className="table-scroll"><table><thead><tr><th>{bi(language, "Measurement", "測定項目")}</th><th>{bi(language, "Value", "値")}</th><th>{bi(language, "Device / lot", "デバイス / ロット")}</th><th>{bi(language, "Site", "サイト")}</th><th>{bi(language, "Accepted at", "受理日時")}</th></tr></thead><tbody>{points.slice(0, 40).map((point) => <tr key={`${point.event_id}-${point.measurement.name}`}><td>{pretty(point.measurement.name)}</td><td><strong>{point.measurement.value ?? "—"}</strong> {point.measurement.unit}</td><td><code>{point.device_id ?? "—"}</code><small>{point.lot_id ?? "—"}</small></td><td>{point.site_id ? `SITE-${point.site_id}` : "—"}</td><td>{formatTime(point.measurement.event_timestamp, language)}</td></tr>)}</tbody></table></div>
}

export function YieldAnalytics({ language }: { language: Language }) {
  const [state, retry] = useLoad(async (signal) => ({ kpis: await getKpis(signal), lots: (await getLots(undefined, signal)).items }))
  return <>
    <PageHeader language={language} eyebrow={bi(language, "04 / Deterministic metrics", "04 / 決定論的指標")} title={language === "ja" ? "歩留まり分析" : "Yield Analytics"}
      description={bi(language, "Authoritative local KPIs with definition versions, populations, and honest insufficient-data states.", "定義バージョン、母集団、データ不足状態を明示した正式なローカルKPIです。")} />
    <Remote state={state} retry={retry} language={language}>{state.state === "ready" && <AnalyticsContent kpis={state.data.kpis} lots={state.data.lots} language={language} />}</Remote>
  </>
}
function AnalyticsContent({ kpis, lots, language }: { kpis: KpiOverview; lots: LotSummary[]; language: Language }) {
  return <div className="page-stack">
    <section className="metric-grid">{kpis.values.length ? kpis.values.map((item) => <Metric key={item.metric} label={metricLabel(language, item.metric)} value={item.unit === "ratio" ? percent(item.value) : item.value?.toFixed(2) ?? "—"} meta={bi(language, `${item.data_status} · ${item.definition_version}`, `${stateLabel(language, item.data_status)} · ${item.definition_version}`)} />) : <Empty language={language} />}</section>
    <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Lot population", "ロット母集団")}</p><h2>{bi(language, "Yield by simulated lot", "架空ロット別歩留まり")}</h2></div><span className="definition-tag">{bi(language, "ACCEPTED TEST RESULTS", "受理済み試験結果")}</span></div>
      {lots.length ? <div className="yield-bars">{lots.slice(0, 12).map((lot) => <article key={lot.lot_id}><div><strong>{lot.lot_id}</strong><small>{bi(language, `${lot.completed_devices}/${lot.planned_devices} completed`, `${lot.completed_devices}/${lot.planned_devices} 完了`)}</small></div><div className="bar-track" aria-label={bi(language, `${lot.lot_id} yield ${percent(lot.yield_value)}`, `${lot.lot_id} 歩留まり ${percent(lot.yield_value)}`)}><span style={{ width: `${Math.max(0, Math.min(100, (lot.yield_value ?? 0) * 100))}%` }} /></div><b>{percent(lot.yield_value)}</b></article>)}</div> : <Empty language={language} />}
    </section>
    <aside className="method-note"><strong>{bi(language, "Deterministic authority", "決定論的分析が正式値")}</strong><p>{bi(language, "KPIs are calculated by versioned Python definitions. Hosted reasoning never calculates or replaces these values.", "KPIはバージョン管理されたPython定義で計算されます。ホスト型推論がこれらの値を計算または置換することはありません。")}</p><code>kpi-v1</code></aside>
  </div>
}

export function IncidentWorkbench({ language, session }: { language: Language; session: AuthSession }) {
  const [selected, setSelected] = useState<string | null>(null)
  const [state, retry] = useLoad((signal) => getIncidents(signal))
  useEffect(() => { if (state.state === "ready" && !selected) setSelected(state.data.items[0]?.incident_id ?? null) }, [state, selected])
  const [detail, retryDetail] = useLoad(async (signal) => selected ? getIncident(selected, signal) : null, [selected])
  return <>
    <PageHeader language={language} eyebrow={bi(language, "05 / Evidence first", "05 / エビデンス優先")} title={language === "ja" ? "インシデント分析" : "Incident Workbench"}
      description={bi(language, "Review candidate causes, cited aggregate evidence, and a locally verified explanation contract.", "原因候補、引用された集約エビデンス、ローカル検証済み説明を確認します。")} />
    <Remote state={state} retry={retry} language={language}>{state.state === "ready" && <div className="incident-layout">
      <aside className="incident-rail" aria-label={bi(language, "Incident list", "インシデント一覧")}>{state.data.items.length ? state.data.items.map((item) => <button className={selected === item.incident_id ? "active" : ""} onClick={() => setSelected(item.incident_id)} key={item.incident_id}><span><i className={`severity-dot severity-dot--${item.severity}`} />{stateLabel(language, item.severity)}</span><strong>{incidentTitle(language, item.title_key)}</strong><small>{bi(language, `${item.status} · ${item.affected_count} affected`, `${stateLabel(language, item.status)} · 影響 ${item.affected_count}件`)}</small></button>) : <Empty language={language} />}</aside>
      <div className="incident-main"><Remote state={detail} retry={retryDetail} language={language}>{detail.state === "ready" && detail.data && <IncidentCase detail={detail.data} language={language} session={session} refresh={() => { retryDetail(); retry() }} />}</Remote></div>
    </div>}</Remote>
  </>
}

function IncidentCase({ detail, language, session, refresh }: { detail: IncidentDetail; language: Language; session: AuthSession; refresh: () => void }) {
  const [job, setJob] = useState<Job | null>(null)
  const [actionState, setActionState] = useState<"idle" | "working" | "error">("idle")
  const [message, setMessage] = useState("")
  const canAnalyze = session.role === "engineer" || session.role === "admin"
  const [incidentRun, retryIncidentRun] = useLoad((signal) => getSimulation(detail.incident.run_id, signal), [detail.incident.run_id])
  useEffect(() => {
    if (!job || !["queued", "running"].includes(job.status)) return
    const timer = window.setInterval(() => getJob(job.job_id).then((next) => {
      setJob(next)
      if (["succeeded", "fallback_succeeded"].includes(next.status)) { window.clearInterval(timer); refresh() }
    }).catch(() => window.clearInterval(timer)), 800)
    return () => window.clearInterval(timer)
  }, [job, refresh])
  async function analyze() {
    setActionState("working"); setMessage("")
    try {
      const result = await analyzeIncident(detail.incident)
      if ("job_id" in result) { setJob(result); setMessage(bi(language, "Verified analysis queued locally.", "検証済み分析をローカル処理待ちに登録しました。")) }
      else { setMessage(bi(language, "Verified cached analysis loaded.", "検証済みキャッシュ分析を読み込みました。")); refresh() }
      setActionState("idle")
    } catch (error) { setActionState("error"); setMessage(error instanceof Error ? error.message : bi(language, "Analysis request failed.", "分析リクエストに失敗しました。")) }
  }
  function canTransition(target: IncidentSummary["status"]) {
    if (session.role === "auditor") return false
    if (session.role === "operator") return detail.incident.status === "open" && target === "acknowledged"
    return session.role === "engineer" || session.role === "admin"
  }
  async function transition(target: IncidentSummary["status"]) {
    setActionState("working"); setMessage("")
    try {
      await transitionIncident(detail.incident, target)
      setMessage(bi(language, `Incident moved to ${target}.`, `インシデントを「${stateLabel(language, target)}」へ移動しました。`)); setActionState("idle"); refresh()
    } catch (error) { setActionState("error"); setMessage(error instanceof Error ? error.message : bi(language, "Transition failed.", "状態変更に失敗しました。")) }
  }
  const analysis = detail.analysis
  return <div className="page-stack">
    <section className="panel case-header"><div><p className="section-kicker">{detail.incident.incident_id} · {bi(language, "version", "バージョン")} {detail.incident.version}</p><h2>{incidentTitle(language, detail.incident.title_key)}</h2><p>{bi(language, `${detail.incident.affected_count} fictional devices · ${detail.incident.affected_lot_ids.length} lots · sites ${detail.incident.affected_site_ids.join(", ") || "all"}`, `架空デバイス ${detail.incident.affected_count}件 · ロット ${detail.incident.affected_lot_ids.length}件 · サイト ${detail.incident.affected_site_ids.join(", ") || "すべて"}`)}</p></div><div className="case-state"><span className={`severity-badge severity-badge--${detail.incident.severity}`}>{stateLabel(language, detail.incident.severity)} / {stateLabel(language, detail.incident.status)}</span>{detail.allowed_transitions.length > 0 && <div className="transition-row" aria-label={bi(language, "Allowed incident transitions", "許可された状態変更")}>{detail.allowed_transitions.map((target) => <button key={target} disabled={!canTransition(target) || actionState === "working"} onClick={() => transition(target)}>{bi(language, `Move to ${target}`, `${stateLabel(language, target)}へ移動`)}</button>)}</div>}</div></section>
    <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Candidate-cause scoring", "原因候補スコア")}</p><h2>{bi(language, "Deterministic ranking", "決定論的ランキング")}</h2></div><span className="definition-tag">candidate-score-v1</span></div>
      <div className="candidate-list">{detail.candidates.map((candidate, index) => <article key={candidate.hypothesis}><span>0{index + 1}</span><div><strong>{pretty(candidate.hypothesis)}</strong><small>{bi(language, `${candidate.confidence_label} · ${candidate.evidence_ids.length} cited evidence records`, `${stateLabel(language, candidate.confidence_label)} · 引用エビデンス ${candidate.evidence_ids.length}件`)}</small><div className="score-track"><i style={{ width: `${candidate.score * 100}%` }} /></div></div><b>{candidate.score.toFixed(2)}</b></article>)}</div>
    </section>
    <section className="analysis-panel"><div className="analysis-panel__top"><div><p className="section-kicker">{bi(language, "Verified explanation", "検証済み説明")}</p><h2>{analysis?.render.headline ?? bi(language, "No verified explanation stored", "検証済み説明は未保存です")}</h2></div><span className={`analysis-mode analysis-mode--${analysis?.analysis_mode ?? "pending"}`}>{analysis?.analysis_mode?.replaceAll("_", " ") ?? bi(language, "not analyzed", "未分析")}</span></div>
      {analysis ? <><ul>{analysis.render.claim_sentences.map((claim) => <li key={claim}>{claim}</li>)}</ul><div className="action-list">{analysis.render.action_labels.map((action) => <span key={action}>{action}</span>)}</div><p className="analysis-boundary">{bi(language, "Verification passed", "検証合格")} · {analysis.verifier_version} · {analysis.limitation_codes.join(" · ")}</p></> : <p>{bi(language, "Deterministic evidence remains authoritative. Optional Gemini reasoning receives aggregate evidence only and is verified locally.", "決定論的エビデンスが正式な根拠です。任意のGemini推論には集約エビデンスのみを渡し、ローカルで検証します。")}</p>}
      <div className="action-row"><button className="button" disabled={!canAnalyze || actionState === "working"} onClick={analyze}>{actionState === "working" ? bi(language, "Queuing…", "登録中…") : analysis ? bi(language, "Refresh verified analysis", "検証済み分析を更新") : bi(language, "Generate verified analysis", "検証済み分析を生成")}</button>{!canAnalyze && <small>{bi(language, "Engineer or administrator role required.", "エンジニアまたは管理者権限が必要です。")}</small>}{message && <span role={actionState === "error" ? "alert" : "status"}>{message}{job ? ` Job ${job.status}.` : ""}</span>}</div>
    </section>
    <section className="decision-grid" aria-label={bi(language, "Simulated incident decisions", "架空インシデントの判断")}>
      <IncidentNoteForm detail={detail} language={language} session={session} refresh={refresh} />
      <MaintenanceRecorder detail={detail} language={language} session={session} refresh={refresh} />
      <GroundTruthPanel detail={detail} language={language} session={session} runState={incidentRun} retryRun={retryIncidentRun} />
    </section>
    <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Evidence registry", "エビデンス台帳")}</p><h2>{bi(language, "Validated aggregate evidence", "検証済み集約エビデンス")}</h2></div><span className="definition-tag">{bi(language, "NO RAW TELEMETRY SENT", "生テレメトリは送信しません")}</span></div>
      <div className="evidence-grid">{detail.evidence.map((item) => <article key={item.evidence_id}><span>{item.evidence_type}</span><strong>{pretty(item.metric_key)}</strong><p>{String(item.value)} {item.unit ?? ""}</p><small>n={item.sample_size} · {item.method_version}</small><code>{item.evidence_id}</code></article>)}</div>
    </section>
  </div>
}

function IncidentNoteForm({ detail, language, session, refresh }: { detail: IncidentDetail; language: Language; session: AuthSession; refresh: () => void }) {
  const canAddNote = session.role === "operator" || session.role === "engineer" || session.role === "admin"
  const [note, setNote] = useState("")
  const [working, setWorking] = useState(false)
  const [message, setMessage] = useState("")
  const [error, setError] = useState(false)
  const [recorded, setRecorded] = useState<IncidentNoteResult | null>(null)
  useEffect(() => { setNote(""); setMessage(""); setError(false); setRecorded(null) }, [detail.incident.incident_id])
  if (!canAddNote) return null
  const cleanNote = note.trim()
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!cleanNote || cleanNote.length > 1000 || working) return
    setWorking(true); setError(false); setMessage("")
    try {
      const result = await addIncidentNote(detail.incident, cleanNote)
      setRecorded(result); setNote("")
      setMessage(bi(language, "Simulated incident note recorded.", "架空インシデントのメモを記録しました。"))
      refresh()
    } catch (reason) {
      setError(true)
      if (reason instanceof ApiError && (reason.code === "stale_version" || reason.status === 409)) {
        setMessage(bi(language,
          "This incident changed before the simulated note was saved. Latest data has been refreshed; review the note and try again.",
          "架空メモの保存前にインシデントが更新されました。最新データを再取得したため、メモを確認して再試行してください。"))
        refresh()
      } else {
        setMessage(bi(language,
          "The simulated note could not be saved. No incident change was recorded.",
          "架空メモを保存できませんでした。インシデントへの変更は記録されていません。"))
      }
    } finally { setWorking(false) }
  }
  return <form className="decision-card incident-note-card" onSubmit={submit}>
    <p className="section-kicker">{bi(language, "Simulated operations note", "架空の運用メモ")}</p>
    <h2>{bi(language, "Add an incident note", "インシデントメモを追加")}</h2>
    <p id="incident-note-help">{bi(language,
      "Record a local, audited note about this fictional incident. This does not control equipment or prove a real-world cause.",
      "この架空インシデントに関するローカルの監査対象メモを記録します。設備を制御したり、現実の原因を証明したりするものではありません。")}</p>
    <label>{bi(language, "Simulated incident note", "架空インシデントのメモ")}
      <textarea aria-describedby="incident-note-help incident-note-count" maxLength={1000} value={note} onChange={(event) => setNote(event.target.value)} disabled={working} />
    </label>
    <div className="incident-note-actions"><small id="incident-note-count" aria-live="polite">{note.length}/1000</small><button className="button button--secondary" disabled={!cleanNote || cleanNote.length > 1000 || working}>{working ? bi(language, "Recording…", "記録中…") : bi(language, "Record simulated note", "架空メモを記録")}</button></div>
    {message && <div className={error ? "form-error" : "decision-result"} role={error ? "alert" : "status"}><span>{message}</span>{recorded && <><code>{recorded.audit_id}</code><span>{bi(language, `Incident version ${recorded.incident.version}`, `インシデント バージョン ${recorded.incident.version}`)}</span></>}</div>}
  </form>
}

const safeActions: { code: SafeActionCode; label: Record<Language, string> }[] = [
  { code: "SIM_INSPECT_ALIGNMENT_TREND", label: { en: "Inspect simulated alignment trend", ja: "架空のアライメント傾向を確認" } },
  { code: "SIM_RECALIBRATE_AND_REPLAY", label: { en: "Recalibrate and replay simulation", ja: "架空工程を再校正して再実行" } },
  { code: "SIM_ISOLATE_SITE_AND_RETEST", label: { en: "Isolate fictional site and retest", ja: "架空サイトを分離して再試験" } },
  { code: "SIM_RECORD_CONTACT_INSPECTION", label: { en: "Record fictional contact inspection", ja: "架空の接触点検を記録" } },
  { code: "SIM_VERIFY_CHAMBER_CONTROL", label: { en: "Verify simulated chamber control", ja: "架空チャンバー制御を確認" } },
  { code: "SIM_VERIFY_SOAK_DURATION", label: { en: "Verify simulated soak duration", ja: "架空の浸漬時間を確認" } },
  { code: "SIM_COLLECT_MORE_EVIDENCE", label: { en: "Collect more simulated evidence", ja: "架空エビデンスを追加収集" } },
]

function MaintenanceRecorder({ detail, language, session, refresh }: { detail: IncidentDetail; language: Language; session: AuthSession; refresh: () => void }) {
  const actions = [...new Set(detail.analysis?.recommended_actions.map((item) => item.action_code) ?? [])]
  const [open, setOpen] = useState(false)
  const [stationId, setStationId] = useState<StationId>("PKG-01")
  const [actionCode, setActionCode] = useState<SafeActionCode>(actions[0] ?? "SIM_COLLECT_MORE_EVIDENCE")
  const [notes, setNotes] = useState("")
  const [outcomeCode, setOutcomeCode] = useState("")
  const [working, setWorking] = useState(false)
  const [error, setError] = useState("")
  const [recorded, setRecorded] = useState<MaintenanceEvent | null>(null)
  const canRecord = session.role === "engineer" || session.role === "admin"
  async function submit(event: FormEvent) {
    event.preventDefault(); setWorking(true); setError("")
    try {
      const value = await recordMaintenance(detail.incident, {
        station_id: stationId, action_code: actionCode, notes: notes.trim() || null,
        outcome_code: outcomeCode || null,
      })
      setRecorded(value); setOpen(false); refresh()
    } catch (reason) { setError(reason instanceof Error ? reason.message : bi(language, "Maintenance decision could not be recorded.", "保全判断を記録できませんでした。")) }
    finally { setWorking(false) }
  }
  return <article className="decision-card">
    <p className="section-kicker">{bi(language, "Simulated maintenance", "架空の保全")}</p>
    <h2>{bi(language, "Record a decision", "判断を記録")}</h2>
    <p>{bi(language, "Write an allowlisted, audited maintenance record. This never controls equipment.", "許可済みの監査対象保全記録を書き込みます。設備を制御することはありません。")}</p>
    <button className="button button--secondary" disabled={!canRecord || !detail.analysis || actions.length === 0} onClick={() => { setActionCode(actions[0] ?? "SIM_COLLECT_MORE_EVIDENCE"); setOpen(true) }}>{bi(language, "Record simulated maintenance…", "架空の保全を記録…")}</button>
    {!canRecord && <small>{bi(language, "Engineer or administrator role required.", "エンジニアまたは管理者権限が必要です。")}</small>}
    {recorded && <div className="decision-result" role="status"><strong>{bi(language, "Simulated maintenance recorded", "架空の保全を記録しました")}</strong><code>{recorded.maintenance_id}</code><span>{bi(language, "Decision audit", "判断監査")} {recorded.audit_id}</span></div>}
    {open && <div className="confirmation-modal" role="dialog" aria-modal="true" aria-labelledby="maintenance-title"><form onSubmit={submit}>
      <div className="modal-heading"><div><p className="section-kicker">{bi(language, "Audited simulated decision", "監査対象の架空判断")}</p><h2 id="maintenance-title">{bi(language, "Record simulated maintenance", "架空の保全を記録")}</h2></div><button type="button" className="modal-close" aria-label={bi(language, "Close", "閉じる")} onClick={() => setOpen(false)}>×</button></div>
      <p className="modal-warning">{bi(language, "This creates a simulated decision audit record. It does not execute a machine command.", "架空の判断監査記録を作成します。機械コマンドは実行しません。")}</p>
      <label>{bi(language, "Fictional station", "架空ステーション")}<select value={stationId} onChange={(event) => setStationId(event.target.value as StationId)}>{(["PKG-01", "PKG-02", "TST-01", "TST-02"] as const).map((id) => <option key={id}>{id}</option>)}</select></label>
      <label>{bi(language, "Allowlisted action", "許可済みアクション")}<select value={actionCode} onChange={(event) => setActionCode(event.target.value as SafeActionCode)}>{actions.map((code) => <option value={code} key={code}>{safeActions.find((item) => item.code === code)?.label[language] ?? code}</option>)}</select></label>
      <label>{bi(language, "Outcome", "結果")}<select value={outcomeCode} onChange={(event) => setOutcomeCode(event.target.value)}><option value="">{bi(language, "Not recorded yet", "未記録")}</option><option value="SIM_CHECK_SCHEDULED">{bi(language, "Simulated check scheduled", "架空点検を予定")}</option><option value="SIM_CHECK_COMPLETED">{bi(language, "Simulated check completed", "架空点検を完了")}</option><option value="SIM_NO_CHANGE_OBSERVED">{bi(language, "No simulated change observed", "架空の変化なし")}</option></select></label>
      <label>{bi(language, "Notes (optional)", "メモ（任意）")}<textarea maxLength={1000} value={notes} onChange={(event) => setNotes(event.target.value)} /></label>
      {error && <p className="form-error" role="alert">{error}</p>}<div className="modal-actions"><button type="button" className="button button--secondary" onClick={() => setOpen(false)}>{bi(language, "Cancel", "キャンセル")}</button><button className="button" disabled={working}>{working ? bi(language, "Recording…", "記録中…") : bi(language, "Record audited decision", "監査対象判断を記録")}</button></div>
    </form></div>}
  </article>
}

function GroundTruthPanel({ detail, language, session, runState, retryRun }: { detail: IncidentDetail; language: Language; session: AuthSession; runState: LoadState<SimulationRun>; retryRun: () => void }) {
  const [open, setOpen] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState("")
  const [revealed, setRevealed] = useState<GroundTruthReveal | null>(null)
  const run = runState.state === "ready" ? runState.data : null
  const revealRole = session.role === "engineer" || session.role === "admin" || session.role === "auditor"
  const canReveal = revealRole && run?.state === "completed" && detail.analysis !== null
  async function reveal() {
    if (!canReveal || !run || !detail.analysis || !confirmed) return
    setWorking(true); setError("")
    try { setRevealed(await revealGroundTruth(run, detail.incident, detail.analysis.analysis_id)); setOpen(false); setConfirmed(false) }
    catch (reason) { setError(reason instanceof Error ? reason.message : bi(language, "Simulated truth could not be revealed.", "架空の真値を開示できませんでした。")) }
    finally { setWorking(false) }
  }
  return <article className="decision-card truth-card">
    <p className="section-kicker">{bi(language, "Evaluation boundary", "評価境界")}</p><h2>{bi(language, "Simulated ground truth", "架空の正解データ")}</h2>
    {!revealed && <><p>{bi(language, "Hidden until a verified analysis is stored and the fictional run is complete.", "検証済み分析が保存され、架空ランが完了するまで非表示です。")}</p>
      {runState.state === "error" && <button className="text-button" onClick={retryRun}>{bi(language, "Retry run status", "ラン状態を再確認")}</button>}
      <button className="button button--secondary" disabled={!canReveal} onClick={() => setOpen(true)}>{bi(language, "Reveal simulated ground truth…", "架空の正解データを開示…")}</button>
      {!revealRole && <small>{bi(language, "Engineer, administrator, or auditor role required.", "エンジニア、管理者、または監査者権限が必要です。")}</small>}
      {revealRole && run?.state !== "completed" && <small>{bi(language, "Available only after the fictional source run completes.", "架空の元ラン完了後のみ利用できます。")}</small>}</>}
    {revealed && <div className="truth-result" role="status" aria-label={bi(language, "Confirmed simulated ground truth", "確認済みの架空正解データ")}><strong>{revealed.disclaimer}</strong><h3>{pretty(revealed.exact_scenario)}</h3><dl><div><dt>{bi(language, "True simulated hypothesis", "架空の真の仮説")}</dt><dd>{revealed.true_hypothesis ? pretty(revealed.true_hypothesis) : "—"}</dd></div><div><dt>{bi(language, "Predicted vs true", "予測と真値")}</dt><dd>{revealed.prediction_matched === null ? bi(language, "Not applicable", "該当なし") : revealed.prediction_matched ? bi(language, "Matched", "一致") : bi(language, "Did not match", "不一致")}</dd></div><div><dt>{bi(language, "Affected fictional station/site", "影響した架空ステーション/サイト")}</dt><dd>{revealed.affected_station_id ?? "—"} / {revealed.affected_site_id ? `SITE-${revealed.affected_site_id}` : "—"}</dd></div></dl><code>{bi(language, "Reveal audit", "開示監査")} {revealed.audit_id}</code><p>{bi(language, "This comparison evaluates synthetic labels only; it does not prove a real-world cause.", "この比較は合成ラベルのみを評価し、現実の原因を証明するものではありません。")}</p></div>}
    {open && <div className="confirmation-modal" role="dialog" aria-modal="true" aria-labelledby="reveal-title"><div className="confirmation-modal__body"><div className="modal-heading"><div><p className="section-kicker">{bi(language, "Irreversible audited reveal", "取り消せない監査対象開示")}</p><h2 id="reveal-title">{bi(language, "Reveal fictional evaluation data?", "架空の評価データを開示しますか？")}</h2></div><button className="modal-close" aria-label={bi(language, "Close", "閉じる")} onClick={() => setOpen(false)}>×</button></div><p className="modal-warning">{bi(language, "This will reveal fictional evaluation data and will be audited. It does not prove a real-world cause.", "架空の評価データを開示し、監査記録を作成します。現実の原因を証明するものではありません。")}</p><label className="confirmation-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />{bi(language, "I understand this reveals confirmed simulated ground truth only.", "確認済みの架空正解データのみを開示することを理解しました。")}</label>{error && <p className="form-error" role="alert">{error}</p>}<div className="modal-actions"><button className="button button--secondary" onClick={() => setOpen(false)}>{bi(language, "Cancel", "キャンセル")}</button><button className="button" disabled={!confirmed || working} onClick={reveal}>{working ? bi(language, "Revealing…", "開示中…") : bi(language, "Confirm audited reveal", "監査対象開示を確定")}</button></div></div></div>}
  </article>
}

export function SimulationControl({ language, session }: { language: Language; session: AuthSession }) {
  const [state, retry] = useLoad(async (signal) => {
    const [current, completed, reset] = await Promise.all([getCurrentSimulation(signal), getSimulations("completed", signal), getSimulations("reset", signal)])
    return { current: current.run, replayable: [...completed.items, ...reset.items] }
  })
  const [notice, setNotice] = useState("")
  const [busy, setBusy] = useState(false)
  const [pendingCommand, setPendingCommand] = useState<{ jobId: string; action: string; version: number | null; status: Job["status"] } | null>(null)
  const canControl = session.role === "admin"
  async function runAction(action: "pause" | "resume" | "reset" | "inject-blinded-fault") {
    if (state.state !== "ready" || !state.data.current) return
    setBusy(true); setNotice("")
    try {
      let job = await commandSimulation(state.data.current, action)
      setPendingCommand({ jobId: job.job_id, action, version: job.command_version, status: job.status })
      setNotice(bi(language, `Requested — awaiting simulated runtime acknowledgment (${job.job_id}).`, `要求済み — シミュレーション実行環境の確認待ちです（${job.job_id}）。`))
      for (let attempt = 0; attempt < 20 && ["queued", "running"].includes(job.status); attempt += 1) {
        await delay(500)
        job = await getJob(job.job_id)
        setPendingCommand({ jobId: job.job_id, action, version: job.command_version, status: job.status })
      }
      if (["queued", "running"].includes(job.status)) {
        setNotice(bi(language, `Command status timed out; job ${job.job_id} remains ${job.status}.`, `コマンド確認がタイムアウトしました。ジョブ ${job.job_id} は${stateLabel(language, job.status)}です。`))
      } else if (job.status === "failed") {
        setNotice(bi(language, `Simulated runtime rejected the command (${job.safe_failure_code ?? "safe failure"}).`, `シミュレーション実行環境がコマンドを拒否しました（${job.safe_failure_code ?? "安全な失敗"}）。`))
      } else {
        setNotice(bi(language, `Applied by the simulated runtime as job ${job.job_id}.`, `シミュレーション実行環境がジョブ ${job.job_id} として適用しました。`))
        setPendingCommand(null)
        retry()
      }
    }
    catch (error) { setNotice(error instanceof Error ? error.message : bi(language, "Command failed.", "コマンドに失敗しました。")) }
    finally { setBusy(false) }
  }
  return <>
    <PageHeader language={language} eyebrow={bi(language, "06 / Fictional runtime", "06 / 架空の実行環境")} title={language === "ja" ? "シミュレーション制御" : "Simulation Control"}
      description={bi(language, "Create replayable local runs and issue version-checked commands to fictional equipment only.", "再現可能なローカル実行を作成し、架空設備だけにバージョン確認済みコマンドを発行します。")} />
    <Remote state={state} retry={retry} language={language}>{state.state === "ready" && <div className="simulation-layout">
      <SimulationSnapshot run={state.data.current} language={language} canControl={canControl} busy={busy} action={runAction} notice={notice} pendingCommand={pendingCommand} />
      <CreateRun language={language} canControl={canControl} active={Boolean(state.data.current)} complete={() => { setNotice(bi(language, "New deterministic run created.", "新しい決定論的実行を作成しました。")); retry() }} />
      <ReplayPanel language={language} session={session} source={state.data.replayable[0] ?? null} active={Boolean(state.data.current)} complete={retry} />
    </div>}</Remote>
  </>
}
function SimulationSnapshot({ run, language, canControl, busy, action, notice, pendingCommand }: { run: SimulationRun | null; language: Language; canControl: boolean; busy: boolean; action: (value: "pause" | "resume" | "reset" | "inject-blinded-fault") => void; notice: string; pendingCommand: { jobId: string; action: string; version: number | null; status: Job["status"] } | null }) {
  if (!run) return <section className="panel"><Empty language={language} detail={bi(language, "No active local simulation. Configure a seeded run to begin.", "実行中のローカルシミュレーションはありません。シードを指定して開始してください。")} /></section>
  const backendPending = run.pending_command_id || run.desired_state || run.last_issued_command_version > run.last_applied_command_version
  return <section className="run-console"><div className="run-console__head"><div><span>{bi(language, "ACTIVE FICTIONAL RUN", "実行中の架空ラン")}</span><h2>{run.run_token}</h2><code>{run.run_id}</code></div><span className={`state-badge state-badge--${run.state}`}>{stateLabel(language, run.state)}</span></div>
    <dl><div><dt>{bi(language, "Mode", "モード")}</dt><dd>{stateLabel(language, run.mode)}</dd></div><div><dt>{bi(language, "Seed", "シード")}</dt><dd>{run.seed}</dd></div><div><dt>{bi(language, "Scale", "規模")}</dt><dd>{run.lot_count} × {run.devices_per_lot}</dd></div><div><dt>{bi(language, "Speed", "速度")}</dt><dd>{run.speed_multiplier}×</dd></div><div><dt>{bi(language, "Applied state", "適用済み状態")}</dt><dd>{stateLabel(language, run.state)}</dd></div><div><dt>{bi(language, "Applied version", "適用バージョン")}</dt><dd>{run.last_applied_command_version}</dd></div><div><dt>{bi(language, "Health", "健全性")}</dt><dd>{stateLabel(language, run.health)}</dd></div></dl>
    {(pendingCommand || backendPending) && <div className="pending-command" role="status"><strong>{bi(language, "Requested — awaiting simulated runtime acknowledgment", "要求済み — シミュレーション実行環境の確認待ち")}</strong><span>{pendingCommand ? `${pretty(pendingCommand.action)} · ${stateLabel(language, pendingCommand.status)}` : `${run.desired_state ? stateLabel(language, run.desired_state) : bi(language, "Pending command", "保留中コマンド")} · ${run.pending_command_id ?? "—"}`}</span><code>{bi(language, "issued version", "発行バージョン")} {pendingCommand?.version ?? run.last_issued_command_version} · {pendingCommand?.jobId ?? run.pending_command_id}</code></div>}
    <div className="command-row">{run.state === "running" && <button disabled={!canControl || busy} onClick={() => action("pause")}>{bi(language, "Pause", "一時停止")}</button>}{run.state === "paused" && <button disabled={!canControl || busy} onClick={() => action("resume")}>{bi(language, "Resume", "再開")}</button>}<button disabled={!canControl || busy} onClick={() => action("reset")}>{bi(language, "Reset (retain data)", "リセット（データ保持）")}</button>{run.mode === "blinded_fault" && <button disabled={!canControl || busy} onClick={() => action("inject-blinded-fault")}>{bi(language, "Activate blinded fault", "ブラインド障害を有効化")}</button>}</div>
    {!canControl && <p className="permission-note">{bi(language, "View only: administrator role is required for simulator commands.", "閲覧のみ：シミュレータのコマンドには管理者権限が必要です。")}</p>}{notice && <p role="status" className="console-notice">{notice}</p>}
  </section>
}
function CreateRun({ language, canControl, active, complete }: { language: Language; canControl: boolean; active: boolean; complete: () => void }) {
  const [mode, setMode] = useState<"normal" | "blinded_fault">("normal")
  const [seed, setSeed] = useState(42)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent) { event.preventDefault(); setBusy(true); setError(""); try { await createSimulation({ mode, seed, speed_multiplier: 10, devices_per_lot: 20, lot_count: 1 }); complete() } catch (reason) { setError(reason instanceof Error ? reason.message : bi(language, "Run could not be created.", "実行を作成できませんでした。")) } finally { setBusy(false) } }
  return <form className="create-run panel" onSubmit={submit}><p className="section-kicker">{bi(language, "Seeded configuration", "シード設定")}</p><h2>{bi(language, "New replayable run", "新しい再現可能な実行")}</h2><p>{bi(language, "All generated lots, devices, stations, measurements, and faults are fictional.", "生成されるロット、デバイス、ステーション、測定値、障害はすべて架空です。")}</p><label>{bi(language, "Scenario visibility", "シナリオ表示")}<select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)} disabled={!canControl || active}><option value="normal">{bi(language, "Normal baseline", "正常ベースライン")}</option><option value="blinded_fault">{bi(language, "Blinded fault challenge", "ブラインド障害チャレンジ")}</option></select></label><label>{bi(language, "Seed", "シード")}<input type="number" min="0" max="4294967295" value={seed} onChange={(e) => setSeed(Number(e.target.value))} disabled={!canControl || active} /></label><div className="form-summary"><span>{bi(language, "1 lot", "1ロット")}</span><span>{bi(language, "20 devices", "20デバイス")}</span><span>{bi(language, "10× speed", "10倍速")}</span></div><button className="button" disabled={!canControl || active || busy}>{active ? bi(language, "Active run exists", "実行中のランがあります") : busy ? bi(language, "Creating…", "作成中…") : bi(language, "Create local run", "ローカル実行を作成")}</button>{error && <p role="alert">{error}</p>}</form>
}

function ReplayPanel({ language, session, source, active, complete }: { language: Language; session: AuthSession; source: SimulationRun | null; active: boolean; complete: () => void }) {
  const [open, setOpen] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [speed, setSpeed] = useState("")
  const [working, setWorking] = useState(false)
  const [error, setError] = useState("")
  const [created, setCreated] = useState<SimulationRun | null>(null)
  const canReplay = session.role === "admin" && Boolean(source && ["completed", "reset"].includes(source.state)) && !active
  const replayKind = source?.mode === "blinded_fault" ? bi(language, "blinded", "ブラインド") : bi(language, "normal", "正常")
  async function replay() {
    if (!source || !canReplay || !confirmed) return
    const speedMultiplier = speed.trim() === "" ? null : Number(speed)
    if (speedMultiplier !== null && (!Number.isFinite(speedMultiplier) || speedMultiplier < 0.1 || speedMultiplier > 100)) {
      setError(bi(language, "Speed must be between 0.1 and 100.", "速度は0.1から100の範囲で指定してください。")); return
    }
    setWorking(true); setError("")
    try { const value = await replaySimulation(source, speedMultiplier); setCreated(value); setOpen(false); setConfirmed(false); complete() }
    catch (reason) { setError(reason instanceof Error ? reason.message : bi(language, "Replay could not be created.", "再実行を作成できませんでした。")) }
    finally { setWorking(false) }
  }
  return <section className="replay-panel panel"><div><p className="section-kicker">{bi(language, "Completed/reset run replay", "完了・リセット済みランの再実行")}</p><h2>{bi(language, "Replay with new trace identities", "新しいトレースIDで再実行")}</h2><p>{bi(language, "A replay preserves the source's public normal/blinded mode while receiving a new run token and new lot/device trace IDs. Exact scenario details remain private.", "再実行は元ランの公開モード（正常/ブラインド）を保持し、新しいラントークンとロット/デバイスのトレースIDを受け取ります。正確なシナリオ詳細は非公開のままです。")}</p></div>
    {source ? <dl><div><dt>{bi(language, "Source", "元ラン")}</dt><dd><code>{source.run_token}</code></dd></div><div><dt>{bi(language, "Completed", "完了日時")}</dt><dd>{formatTime(source.completed_at, language)}</dd></div><div><dt>{bi(language, "Version", "バージョン")}</dt><dd>{source.version}</dd></div></dl> : <Empty language={language} detail={bi(language, "No completed fictional run is available to replay.", "再実行できる完了済み架空ランがありません。")} />}
    <button className="button button--secondary" disabled={!canReplay} onClick={() => setOpen(true)}>{bi(language, "Replay completed/reset run…", "完了・リセット済みランを再実行…")}</button>
    {session.role !== "admin" && <small>{bi(language, "Administrator role required.", "管理者権限が必要です。")}</small>}{active && <small>{bi(language, "Finish or reset the active fictional run first.", "先に実行中の架空ランを完了またはリセットしてください。")}</small>}
    {created && <div className="decision-result" role="status"><strong>{bi(language, `New ${replayKind} replay provisioned`, `新しい${replayKind}再実行を準備しました`)}</strong><code>{created.run_token} · {created.run_id}</code><span>{bi(language, "New trace IDs will be generated locally.", "新しいトレースIDがローカルで生成されます。")}</span></div>}
    {open && source && <div className="confirmation-modal" role="dialog" aria-modal="true" aria-labelledby="replay-title"><div className="confirmation-modal__body"><div className="modal-heading"><div><p className="section-kicker">{bi(language, "Confirmed fictional replay", "確認済みの架空再実行")}</p><h2 id="replay-title">{bi(language, `Create a new ${replayKind} replay?`, `新しい${replayKind}再実行を作成しますか？`)}</h2></div><button className="modal-close" aria-label={bi(language, "Close", "閉じる")} onClick={() => setOpen(false)}>×</button></div><p className="modal-warning">{bi(language, "This provisions a separate fictional run with new trace identities. It does not reveal or reuse private truth in the browser.", "新しいトレースIDを持つ別の架空ランを準備します。ブラウザで非公開の正解データを開示または再利用しません。")}</p><label>{bi(language, "Speed override (optional)", "速度の上書き（任意）")}<input type="number" min="0.1" max="100" step="0.1" placeholder={String(source.speed_multiplier)} value={speed} onChange={(event) => setSpeed(event.target.value)} /></label><label className="confirmation-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />{bi(language, `Create a new ${replayKind} run from ${source.state} source ${source.run_token}.`, `${source.state} 状態の元ラン ${source.run_token} から新しい${replayKind}ランを作成します。`)}</label>{error && <p className="form-error" role="alert">{error}</p>}<div className="modal-actions"><button className="button button--secondary" onClick={() => setOpen(false)}>{bi(language, "Cancel", "キャンセル")}</button><button className="button" disabled={!confirmed || working} onClick={replay}>{working ? bi(language, "Provisioning…", "準備中…") : bi(language, "Confirm new replay", "新しい再実行を確定")}</button></div></div></div>}
  </section>
}

export function AuditAbout({ language, session }: { language: Language; session: AuthSession }) {
  const canAudit = session.role === "admin" || session.role === "auditor"
  const [state, retry] = useLoad(async (signal) => canAudit ? Promise.all([getAudit(signal), getQuarantine(signal)]) : null, [canAudit])
  return <>
    <PageHeader language={language} eyebrow={bi(language, "07 / Trust boundary", "07 / 信頼境界")} title={language === "ja" ? "監査・情報" : "Audit / About"}
      description={bi(language, "Inspect decision lineage, rejected telemetry metadata, and the prototype's explicit simulation boundary.", "意思決定の履歴、拒否テレメトリのメタデータ、プロトタイプの明示的なシミュレーション境界を確認します。")} />
    <div className="page-stack">
      <section className="trust-grid"><article><span>01</span><h2>{bi(language, "HMAC validation", "HMAC検証")}</h2><p>{bi(language, "Every simulator event is authenticated before validation. Invalid signatures are quarantined and excluded from traceability.", "すべてのシミュレータイベントは検証前に認証されます。不正な署名は隔離され、トレーサビリティから除外されます。")}</p></article><article><span>02</span><h2>{bi(language, "Duplicate control", "重複制御")}</h2><p>{bi(language, "Exact replays are idempotent. Conflicting event IDs and sequence regressions are rejected safely.", "完全一致の再送は冪等です。競合するイベントIDとシーケンスの逆行は安全に拒否されます。")}</p></article><article><span>03</span><h2>{bi(language, "Decision audit", "意思決定監査")}</h2><p>{bi(language, "Versioned commands and operational decisions append allowlisted, hash-chained audit records.", "バージョン管理されたコマンドと運用判断は、許可項目だけを含むハッシュ連鎖監査記録へ追記されます。")}</p></article></section>
      {!canAudit ? <section className="restricted-state"><span aria-hidden="true">◎</span><div><h2>{bi(language, "Audit records are role restricted", "監査記録は権限で制限されています")}</h2><p>{bi(language, "Sign in as an administrator or auditor to view audit and quarantine metadata. This is a backend-enforced boundary.", "監査と隔離のメタデータを表示するには、管理者または監査担当でサインインしてください。この境界はバックエンドで強制されます。")}</p></div></section> : <Remote state={state} retry={retry} language={language}>{state.state === "ready" && state.data && <AuditData audit={state.data[0].items} quarantine={state.data[1].items} language={language} />}</Remote>}
      <section className="about-boundary"><p className="section-kicker">{bi(language, "Portfolio prototype boundary", "ポートフォリオ・プロトタイプの境界")}</p><h2>{bi(language, "Fictional by design", "設計上すべて架空")}</h2><div><p>{bi(language, "YieldBridge uses four invented station identities, deterministic synthetic measurements, and causal fault formulas. It has no real machine, PLC, factory, dataset, or company network access.", "YieldBridgeは、4つの架空ステーション、決定論的な合成測定値、因果障害式を使用します。実機、PLC、工場、データセット、企業ネットワークにはアクセスしません。")}</p><p>{bi(language, "It is vendor-neutral and is not developed for, endorsed by, integrated with, or representative of any equipment manufacturer.", "ベンダー中立であり、いかなる設備メーカー向けに開発されたものでも、推奨・統合・代表するものでもありません。")}</p></div><ul><li>{bi(language, "No GPU required", "GPU不要")}</li><li>{bi(language, "No external dataset", "外部データセット不要")}</li><li>{bi(language, "No AI key required", "AIキー不要")}</li><li>{bi(language, "No equipment control", "設備制御なし")}</li></ul></section>
    </div>
  </>
}
function AuditData({ audit, quarantine, language }: { audit: AuditEntry[]; quarantine: QuarantineEntry[]; language: Language }) {
  return <div className="audit-grid"><section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Append-only chain", "追記専用チェーン")}</p><h2>{bi(language, "Recent audit decisions", "最近の監査判断")}</h2></div><span className="definition-tag">{bi(language, `${audit.length} RECORDS`, `${audit.length}件`)}</span></div>{audit.length ? <div className="audit-list">{audit.slice(0, 20).map((entry) => <article key={entry.audit_id}><span>{pretty(entry.action)}</span><strong>{entry.resource_type} · {entry.resource_id}</strong><small>{entry.actor_role ?? bi(language, "service", "サービス")} · {formatTime(entry.occurred_at, language)}</small><code>{entry.entry_hash.slice(0, 16)}…</code></article>)}</div> : <Empty language={language} />}</section>
    <section className="panel"><div className="section-heading"><div><p className="section-kicker">{bi(language, "Excluded evidence", "除外されたエビデンス")}</p><h2>{bi(language, "Telemetry quarantine", "テレメトリ隔離")}</h2></div><span className="definition-tag">{bi(language, "REDACTED", "編集済み")}</span></div>{quarantine.length ? <div className="audit-list quarantine-list">{quarantine.slice(0, 20).map((entry) => <article key={entry.quarantine_id}><span>{pretty(entry.reason_code)}</span><strong>{entry.event_id_if_parseable ?? bi(language, "Unparseable event", "解析不能イベント")}</strong><small>{stateLabel(language, entry.resolution_status)} · {formatTime(entry.received_at, language)}</small><code>sha256 {entry.raw_sha256.slice(0, 12)}…</code></article>)}</div> : <Empty language={language} detail={bi(language, "No rejected telemetry records in the current local database.", "現在のローカルデータベースに拒否テレメトリ記録はありません。")} />}</section></div>
}
