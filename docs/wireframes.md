# Stage 0 essential wireframes

These implementation wireframes optimize a reliable three-minute laptop demo. They are information architecture, not final visual styling. Every view keeps a persistent `SIMULATED / シミュレーション` badge and a non-affiliation link to **About this prototype**.

## Shared shell

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ YieldBridge   [SIMULATED / シミュレーション]   SIM-FAB-01   EN | 日本語  User⌄│
├───────────────┬──────────────────────────────────────────────────────────────┤
│ Overview      │ Page title                                Live ● / Degraded ○│
│ Trace         │                                                              │
│ Stations      │                 PAGE CONTENT                                 │
│ Yield         │                                                              │
│ Incidents (2) │                                                              │
│ Simulation    │                                                              │
│ Audit         │                                                              │
│ About         │                                                              │
├───────────────┴──────────────────────────────────────────────────────────────┤
│ All equipment, measurements, faults, and results are fictional and simulated.│
└──────────────────────────────────────────────────────────────────────────────┘
```

- Desktop target: 1366x768 and larger. Below 900 px, navigation becomes a drawer; KPI cards wrap to two columns; tables become stacked labeled rows.
- Color is never the only status cue. State always has icon/text. Keyboard focus is visible; all controls have accessible names.
- Language toggle switches reviewed static navigation, KPI, incident-state, and action labels. Diagnostic prose may remain English with a visible language note.
- WebSocket state is explicit. On disconnect, show `Live updates paused—displaying last stored data` and keep REST navigation functional.

## Factory Overview

Primary demo goal: establish normal operation and then make an injected fault/incident immediately visible without implying real control.

```text
┌ Factory Overview ───────────────────────────────────── Last stored 10:36:02 ┐
│ [SIMULATED] Run run_…  Seed 23017  Mode: Blinded fault           ×10 speed │
│                                                                              │
│ ┌ Yield ─────┐ ┌ First-pass ┐ ┌ Throughput ┐ ┌ Active incidents ──────────┐ │
│ │ 91.4%      │ │ 91.4%      │ │ 482 sim/h │ │ 2  [1 warning, 1 info]     │ │
│ │ 160/175    │ │ 160/175    │ │ kpi-v1   │ │ [Open workbench]            │ │
│ └────────────┘ └─────────────┘ └────────────┘ └────────────────────────────┘ │
│                                                                              │
│ PRODUCTION FLOW                                                              │
│ ┌──────────────┐   ┌──────────────┐   ┌──────────────┐   ┌───────────────┐  │
│ │ 1  PKG-01   │ → │ 2  PKG-02   │ → │ 3  TST-01   │ → │ 4  TST-02    │  │
│ │ RUNNING ●    │   │ RUNNING ●    │   │ WARNING ▲   │   │ RUNNING ●     │  │
│ │ Align 4.2 um │   │ Pull 0.62 N  │   │ Site 3 210mΩ│   │ Yield 91.4%   │  │
│ │ [Details]    │   │ [Details]    │   │ [Details]    │   │ [Details]     │  │
│ └──────────────┘   └──────────────┘   └──────────────┘   └───────────────┘  │
│                                                                              │
│ ┌ Yield trend, 5-min simulated buckets ───────┐ ┌ Recent incidents ───────┐ │
│ │ 100 ─────────╲__                              │ │ WARNING Site 3 rejects │ │
│ │  80            ╲___  incident-window marker  │ │ 10:34  48 devices      │ │
│ │     10:25  10:30  10:35                      │ │ [Investigate]          │ │
│ └───────────────────────────────────────────────┘ └─────────────────────────┘ │
│                                                                              │
│ SIMULATION CONTROL (admin only; controls the fictional simulator)            │
│ [Pause] [Open simulation control]  Others see: Read-only run status          │
└──────────────────────────────────────────────────────────────────────────────┘
```

Behavior:

- KPI cards include numerator/denominator and definition version in details; no denominator renders `— Insufficient data`, never `0%`.
- Station cards link to detail; the displayed measurement is station-appropriate and includes units.
- Before reveal, the header/lifecycle/API show only `Normal` or `Blinded fault`; exact scenario, cause, station/site selection, formula, and schedule are never present. A generic incident-window marker may be derived from detected operational data, but no private injection marker/timestamp is rendered.
- Admin controls use confirmation and backend authorization. Creation offers only `Normal` or `Blinded fault`; blinded injection is a generic action and never offers exact fault type/schedule. Controls start/pause/reset only the local fictional simulation and never expose a generic station-command interface.
- Pause/resume/reset/blinded activation show `Requested — awaiting simulated runtime acknowledgment` after the API's 202 response. The header/station flow continues to show the last applied state, with a separate pending command/version badge; it changes to applied only after command ACK WebSocket/REST refresh. Timeout/failed jobs show degraded/failed health and never imply the action took effect.
- Exact scenario/formula/schedule/config is stored only in private truth and never embedded in page state, browser storage, public run responses, or WebSocket summaries. Replay shows a new blinded run and new trace IDs even if its source was previously revealed.
- Loading: stable skeletons. Empty run: explanation plus admin `Start simulated run`; other roles see `No simulation run yet`. Error: retain last stored snapshot with timestamp.

## Trace Explorer

Primary demo goal: prove one device has a coherent packaging-to-test digital thread.

```text
┌ Trace Explorer ──────────────────────────────────────────────────────────────┐
│ Search [ DEV-01K1ABCD-0001-0042______________ ] [Device⌄] [Search]          │
│ Recent: DEV-…0041  DEV-…0040                         [Search by lot instead] │
├──────────────────────────────────────────────────────────────────────────────┤
│ [SIMULATED] DEV-01K1ABCD-0001-0042  Lot LOT-01K1ABCD-0001  Run run_…       │
│ Site 3   FINAL: FAIL ▲                                                       │
│ Route complete ✓  4/4 stations     Failure: ON_RESISTANCE_HIGH              │
│ Related: [INC-0042 Site-specific rejects]                                   │
│                                                                              │
│ TIMELINE                                                                     │
│ 10:30:00     10:30:04       10:30:09        10:30:13                       │
│ ●──────────────●───────────────●────────────────●                            │
│ PKG-01          PKG-02          TST-01 / Site 3   TST-02                    │
│ Completed ✓     Completed ✓     Warning ▲          Failed ▲                  │
│                                                                              │
│ ┌ Selected: TST-01 Test Handler ───────────────────────────────────────────┐ │
│ │ Enter 10:30:08.100Z  Exit 10:30:09.010Z  sequence 1092-1094             │ │
│ │ Chamber temperature        25.4 degC       Valid                         │ │
│ │ Contact resistance        210.3 mohm       Anomalous vs stored baseline │ │
│ │ Position error             11.0 um         Valid                         │ │
│ │ Soak time                  30.2 s           Valid                         │ │
│ │ Config version       handler-config-1      [View source event IDs]       │ │
│ └───────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│ [Previous device] [Next device]  [Copy trace ID]   Quarantined data excluded │
└──────────────────────────────────────────────────────────────────────────────┘
```

Behavior:

- Exact match first; no unbounded free-text database search. Input length and allowed ID characters are validated.
- Timeline is route-ordered and keyboard-selectable. Entry/exit details and source event IDs are expandable; raw signed bodies are not needed in normal operator view.
- A missing station shows `Trace incomplete` with the missing step and data-quality warning. The UI does not synthesize an event.
- Final result lists all stored failure codes and test measurements with units. Ground truth never appears here before audited reveal.
- Lot/device IDs embed the unique run token, so searches and routes are globally unambiguous. Responses and headers still show the full run ID. Lot search opens a summary and paged device table; selecting a device returns to the same device layout.
- Not found: preserve query and offer format examples. API error: show request ID. Loading: timeline skeleton without fake values.

## Incident Workbench

Primary demo goal: show evidence-backed diagnosis, an alternative, safe simulated checks, verification, and post-analysis truth comparison.

```text
┌ Incident Workbench / INC-0042 ──────────────────────────────────────────────┐
│ [SIMULATED] WARNING  Site-specific electrical rejects  OPEN  Version 4      │
│ 10:30-10:36 sim time | 48 devices | Lots 017,018 | Site 3 | [Acknowledge]   │
│ Data quality: 96% complete, signature valid, one sequence gap               │
├───────────────────────────────┬──────────────────────────────────────────────┤
│ EVIDENCE TIMELINE             │ RANKED HYPOTHESES                            │
│ 10:30 contact EWMA ↑ [E-104]  │ 1 Handler contact degradation   0.86         │
│ 10:32 site-3 yield gap [E-109]│   STRONGLY SUPPORTED                         │
│ 10:33 other sites stable[E-117]│   temporal 1.00 | population 1.00           │
│ [Open evidence details]       │   association .80 | signature .75 | DQ .90  │
│                               │   Evidence: E-104 E-109 E-117                │
│ AFFECTED POPULATION           │ 2 Upstream lot quality          0.32         │
│ Site 3   ███████ 24 rejects   │   Lower: effect spans lots, one site only   │
│ Sites 1/2/4 ██ 5 rejects      │                                              │
│ Lots 017, 018                 │ [Score method: candidate-score-v1]           │
├───────────────────────────────┴──────────────────────────────────────────────┤
│ VERIFIED ANALYSIS                                                            │
│ Analysis mode: Deterministic fallback  ✓ Verifier passed  10:36:12           │
│ Local render: Site 3 rejects rose after contact evidence increased.           │
│ Recommended simulated checks:                                                │
│  1. Isolate simulated site 3 and retest a controlled sample. [E-109]         │
│  2. Record a fictional contactor inspection. [E-104]                         │
│ [Run analysis]* [Record simulated maintenance]*                              │
│                                                                              │
│ GROUND TRUTH: Hidden until analysis is stored                                │
│ [Reveal simulated ground truth…]**                                           │
└──────────────────────────────────────────────────────────────────────────────┘
* engineer/admin   ** engineer/admin/auditor; confirmation + audit required
```

Behavior:

- Providers return structured claims/action codes only. After the verifier checks candidate/component equality and evidence ownership/version/type/value/unit, versioned local templates render the headline, claim sentences, and action labels. Provider prose is never displayed or persisted as the final explanation.
- Each rendered claim/action links to allowlisted evidence. Evidence detail shows method, window, sample size, source query definition, data quality, and source IDs—not model-generated measurements.
- Score components are always visible; confidence language follows score rules. No pre-reveal UI uses `confirmed`.
- Analysis button sends `expected_version`. A stale version prompts refetch; it never analyzes an old evidence set silently.
- The analysis-mode badge distinguishes `Gemini assisted`, `Deterministic`, and `Deterministic fallback`. Fallback is a complete result, not an error. Provider/model metadata is accessible without exposing prompts or secrets.
- Invalid provider output shows that local verification rejected the attempt and fallback was used. Invented IDs are never rendered as evidence.
- Reveal requires a modal: `This will reveal fictional evaluation data and will be audited. It does not prove a real-world cause.` After confirmation, show predicted-vs-true match beside—not inside—the immutable analysis.
- Before that reveal, forbidden-field/value allowlists apply to events, REST, WebSocket, logs, prompts, and cached resources; the UI cannot reconstruct exact private truth from a run object.
- Operator may acknowledge and note; engineer/admin may analyze and record allowlisted simulated maintenance; auditor is read-only but may reveal for evaluation. Backend enforces all permissions.
- Empty incident: evidence still computing and a refetch hint. Insufficient evidence: show that label and missing sample/data-quality reasons; disable truth-like language. Error states retain stored evidence and request ID.

## Core static label set (EN / JA)

These are intentionally limited, reviewable operational labels; a fluent reviewer should validate Japanese before final release.

| Key | English | Japanese |
|---|---|---|
| `badge.simulated` | Simulated | シミュレーション |
| `nav.overview` | Factory Overview | 工場概要 |
| `nav.trace` | Trace Explorer | トレース検索 |
| `nav.incidents` | Incident Workbench | インシデント分析 |
| `state.running` | Running | 稼働中 |
| `state.warning` | Warning | 警告 |
| `action.acknowledge` | Acknowledge | 確認 |
| `action.run_analysis` | Run analysis | 分析を実行 |
| `analysis.deterministic_fallback` | Deterministic fallback | 決定論的フォールバック |
| `ground_truth.reveal` | Reveal simulated ground truth | シミュレーション正解を表示 |
| `data.insufficient` | Insufficient data | データ不足 |

The full-screen disclaimer must be reviewed separately; do not use live machine translation at runtime.
