import { useEffect, useId, useRef, useState, type FormEvent, type MouseEvent as ReactMouseEvent } from "react"
import { ApiError, clearSession, login, readSession, type AuthSession } from "./api"
import {
  AuditAbout,
  FactoryOverview,
  IncidentWorkbench,
  SimulationControl,
  StationDetailPage,
  YieldAnalytics,
  type Language,
} from "./OperationalPages"
import { TraceExplorer } from "./TraceExplorer"

type Readiness = "checking" | "ready" | "unavailable"
type NavItem = { path: string; code: string; en: string; ja: string }

const navItems: NavItem[] = [
  { path: "/", code: "01", en: "Factory Overview", ja: "工場概要" },
  { path: "/traces", code: "02", en: "Trace Explorer", ja: "トレース検索" },
  { path: "/stations", code: "03", en: "Station Detail", ja: "ステーション詳細" },
  { path: "/analytics", code: "04", en: "Yield Analytics", ja: "歩留まり分析" },
  { path: "/incidents", code: "05", en: "Incident Workbench", ja: "インシデント分析" },
  { path: "/simulation", code: "06", en: "Simulation Control", ja: "シミュレーション制御" },
  { path: "/audit", code: "07", en: "Audit / About", ja: "監査・情報" },
]

const shell = {
  en: { local: "Local portfolio prototype", nav: "Primary navigation", language: "Display language", switch: "日本語", skip: "Skip to main content", logout: "Sign out", roles: { operator: "Operator", engineer: "Engineer", admin: "Administrator", auditor: "Auditor" } },
  ja: { local: "ローカル・ポートフォリオ・プロトタイプ", nav: "メインナビゲーション", language: "表示言語", switch: "English", skip: "メインコンテンツへ移動", logout: "ログアウト", roles: { operator: "オペレーター", engineer: "エンジニア", admin: "管理者", auditor: "監査者" } },
} as const

function SimulationBanner() {
  return <div className="simulation-banner" data-testid="simulation-disclaimer" role="note"><strong>SIMULATED · FICTIONAL EQUIPMENT</strong><span aria-hidden="true" /><p>Local portfolio prototype only. No real machines, factories, production data, or company integrations. / 実機・工場・生産データとの接続はありません。</p></div>
}

function HealthIndicator({ language }: { language: Language }) {
  const [status, setStatus] = useState<Readiness>("checking")
  useEffect(() => {
    const controller = new AbortController()
    fetch("/api/v1/health/ready", { headers: { Accept: "application/json" }, signal: controller.signal }).then(async (response) => {
      const payload: unknown = await response.json()
      setStatus(response.ok && typeof payload === "object" && payload !== null && "status" in payload && payload.status === "ok" ? "ready" : "unavailable")
    }).catch((error: unknown) => { if (!(error instanceof DOMException && error.name === "AbortError")) setStatus("unavailable") })
    return () => controller.abort()
  }, [])
  const copy = language === "ja" ? { checking: "APIを確認中", ready: "API準備完了", unavailable: "API利用不可" } : { checking: "Checking API", ready: "API ready", unavailable: "API unavailable" }
  return <div className={`health health--${status}`} role="status" aria-live="polite"><span className="health__dot" aria-hidden="true" /><span>{copy[status]}</span></div>
}

function LoginScreen({ language, setLanguage, onLogin }: { language: Language; setLanguage: () => void; onLogin: (session: AuthSession) => void }) {
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [working, setWorking] = useState(false)
  const [error, setError] = useState("")
  async function submit(event: FormEvent) {
    event.preventDefault(); setWorking(true); setError("")
    try { onLogin(await login(username.trim(), password)) }
    catch (reason) {
      const failure = reason instanceof ApiError ? reason : new ApiError("The local API could not be reached.")
      setError(failure.status === 401 ? "The local credentials were not accepted." : failure.status === 429 ? "Too many attempts. Wait briefly and try again." : failure.message)
    } finally { setWorking(false) }
  }
  return <div className="login-shell"><SimulationBanner /><header className="login-top"><div className="brand-block"><span className="brand-mark" aria-hidden="true">YB</span><div><strong>YieldBridge</strong><span>{shell[language].local}</span></div></div><div className="topbar__actions"><HealthIndicator language={language} /><button className="language-button" onClick={setLanguage} aria-label={`${shell[language].language}: ${shell[language].switch}`}><span aria-hidden="true">文</span>{shell[language].switch}</button></div></header>
    <main className="login-main"><section className="login-intro"><p className="section-kicker">Local manufacturing intelligence</p><h1>Trace every signal.<br /><em>Explain every shift.</em></h1><p>One deterministic thread from fictional packaging to electrical test—built for an honest, repeatable three-minute demonstration.</p><ol><li><span>01</span>Seeded production simulation</li><li><span>02</span>Accepted-event traceability</li><li><span>03</span>Evidence-cited incident analysis</li></ol></section>
      <form className="login-card" onSubmit={submit}><div className="login-card__top"><span>LOCAL ACCESS</span><i aria-hidden="true" /></div><h2>{language === "ja" ? "YieldBridgeにログイン" : "Sign in to YieldBridge"}</h2><p>{language === "ja" ? "設定済みのローカルデモアカウントを使用してください。" : "Use a configured local demo account. Credentials never leave this laptop."}</p><label>Username / ユーザー名<input autoComplete="username" required value={username} onChange={(event) => setUsername(event.target.value)} /></label><label>Password / パスワード<input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>{error && <p className="login-error" role="alert">{error}</p>}<button className="button login-submit" disabled={working}>{working ? "Signing in…" : "Sign in / ログイン"}</button><small>Bearer session · 15 minute local expiry · backend-enforced RBAC</small></form>
    </main><footer className="login-footer"><span>YB / SIM-FAB-01</span><p>Vendor-neutral · no external deployment · no real equipment control</p></footer></div>
}

function recognizedPath(pathname: string) { return navItems.some((item) => item.path === pathname) ? pathname : "/" }
function savedLanguage(): Language {
  try { return localStorage.getItem("yieldbridge.language") === "ja" ? "ja" : "en" } catch { return "en" }
}

export function App() {
  const [session, setSession] = useState<AuthSession | null>(() => readSession())
  const [language, setLanguage] = useState<Language>(savedLanguage)
  const [path, setPath] = useState(() => recognizedPath(window.location.pathname))
  const mainRef = useRef<HTMLElement>(null)
  const previousPath = useRef(path)
  const languageDescriptionId = useId()
  const text = shell[language]

  useEffect(() => {
    document.documentElement.lang = language
    try { localStorage.setItem("yieldbridge.language", language) } catch { /* Language still works in memory. */ }
  }, [language])
  useEffect(() => {
    const current = recognizedPath(window.location.pathname)
    if (window.location.pathname !== current) window.history.replaceState({}, "", current)
    const pop = () => setPath(recognizedPath(window.location.pathname))
    window.addEventListener("popstate", pop); return () => window.removeEventListener("popstate", pop)
  }, [])
  useEffect(() => {
    const expired = () => setSession(null)
    window.addEventListener("yieldbridge:unauthorized", expired)
    if (!session) return () => window.removeEventListener("yieldbridge:unauthorized", expired)
    const delay = Math.max(0, session.expiresAt - Date.now())
    const timer = window.setTimeout(() => { clearSession(); setSession(null) }, delay)
    return () => { window.clearTimeout(timer); window.removeEventListener("yieldbridge:unauthorized", expired) }
  }, [session])
  useEffect(() => { if (previousPath.current !== path) { mainRef.current?.focus(); previousPath.current = path } }, [path])

  function navigate(event: ReactMouseEvent<HTMLAnchorElement>, next: string) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault(); if (window.location.pathname === next) return
    window.history.pushState({}, "", next); setPath(next)
  }
  function logout() { clearSession(); setSession(null) }
  const toggleLanguage = () => setLanguage((current) => current === "en" ? "ja" : "en")
  if (!session) return <LoginScreen language={language} setLanguage={toggleLanguage} onLogin={setSession} />

  return <div className="app-shell"><a className="skip-link" href="#main-content">{text.skip}</a><SimulationBanner />
    <header className="topbar"><div className="brand-block"><span className="brand-mark" aria-hidden="true">YB</span><div><strong>YieldBridge</strong><span>{text.local}</span></div></div><div className="topbar__actions"><HealthIndicator language={language} /><div className="user-chip"><span>{session.username.slice(0, 1).toUpperCase()}</span><div><strong>{session.username}</strong><small>{text.roles[session.role]}</small></div></div><span id={languageDescriptionId} className="sr-only">{text.language}</span><button className="language-button" aria-describedby={languageDescriptionId} aria-label={`${text.language}: ${text.switch}`} onClick={toggleLanguage}><span aria-hidden="true">文</span>{text.switch}</button><button className="logout-button" onClick={logout}>{text.logout}</button></div></header>
    <div className="shell-body"><aside className="sidebar"><p className="sidebar__label">OPERATIONS / 01—07</p><nav aria-label={text.nav}>{navItems.map((item) => <a key={item.path} href={item.path} aria-current={path === item.path ? "page" : undefined} className={`nav-link${path === item.path ? " nav-link--active" : ""}`} onClick={(event) => navigate(event, item.path)}><span className="nav-link__code" aria-hidden="true">{item.code}</span><span>{item[language]}</span></a>)}</nav><div className="sidebar__boundary"><span className="sidebar__boundary-dot" aria-hidden="true" /><p><strong>Simulation boundary</strong>Deterministic local data only</p></div></aside>
      <main ref={mainRef} id="main-content" className="main-content" tabIndex={-1}>
        {path === "/" && <FactoryOverview language={language} />}
        {path === "/traces" && <TraceExplorer language={language} />}
        {path === "/stations" && <StationDetailPage language={language} />}
        {path === "/analytics" && <YieldAnalytics language={language} />}
        {path === "/incidents" && <IncidentWorkbench language={language} session={session} />}
        {path === "/simulation" && <SimulationControl language={language} session={session} />}
        {path === "/audit" && <AuditAbout language={language} session={session} />}
      </main>
    </div>
  </div>
}
