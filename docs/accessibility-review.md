# Stage 6 UI and accessibility review

Date: 2026-08-09  
Scope: the locally served YieldBridge MVP at `http://127.0.0.1:4173`  
Review level: evidence-based MVP review, not a WCAG conformance claim or assistive-technology certification.

## Evidence captured in this review

- `audit-stage6/03-overview-final-desktop.png`: clean full-page Factory Overview capture, 1264 x 1180 pixels.
- `audit-stage6/04-overview-mobile-390x844.png`: clean mobile viewport capture, 390 x 843 pixels, from the 390 x 844 browser review viewport.
- `audit-stage6/05-incident-post-timestamp-pre-title.png`: clean 1265 x 712 desktop viewport captured after the timestamp-contract repair and before the later cosmetic title mapping. It proves that the real Incident Workbench rendered its verified deterministic analysis; it is intentionally not presented as evidence of the final title wording.

The screenshots were captured from the final rebuilt local Compose stack and visually inspected. Browser DOM snapshots and layout measurements were taken in the same run.

Two raw full-page captures with sticky-region tiling are retained only as explicitly named `historical-*-tiled*.png` debugging artifacts. They are excluded from the final visual evidence and from all layout conclusions.

## Flow reviewed

1. Local login with the configured demo account.
2. Factory Overview with authoritative KPIs, four-station route, and incident pulse.
3. Trace Explorer with the complete four-station device trace.
4. Station Detail and accepted measurement context.
5. Yield Analytics and insufficient-data/available KPI states.
6. Incident Workbench with candidate scores, evidence citations, verified deterministic analysis, note/maintenance/reveal controls, and the `NO RAW TELEMETRY SENT` boundary.
7. Simulation Control during both provisioning and completed states.
8. Audit/About with role-protected audit and quarantine records.
9. English/Japanese navigation and core operational labels.

## Observed strengths

- Every authenticated screen retains a prominent simulated/fictional disclaimer and avoids real-equipment or vendor endorsement language.
- The application exposes one main landmark, semantic primary navigation, a single page heading, and a keyboard skip link.
- Interactive controls inspected through the DOM had accessible names; role-restricted actions were either absent or disabled with explanatory text.
- Loading, empty, unavailable, and insufficient-data states remain explicit rather than inventing values.
- The Incident Workbench labels its analysis mode, verification result, evidence IDs, version, limitations, and aggregate-only boundary.
- At 390 x 844, document width matched the viewport with no page-level horizontal overflow. The seven-view navigation remains reachable through its deliberate horizontal mobile strip.
- The final browser console inspection returned zero warning or error entries.

## Findings and remediation

- A high-severity contract finding initially prevented the real Incident Workbench from rendering because `analysis.created_at` contained six fractional digits. The public reasoning serializer now emits exact UTC milliseconds, a regression test covers the cache-hit API contract, the API was rebuilt, and the live workbench rendered with 25 evidence records and five candidates.
- The persisted title key `incident.deterministic_anomaly` initially displayed as punctuation-heavy fallback text in English. It now maps to the reviewed label `Deterministic simulated anomaly`; Japanese continues to render `決定論的異常`. The later mapping was verified in the served DOM and by the final 50-test frontend regression; the historical Incident screenshot above predates that cosmetic change.
- A one-off Overview contract error observed during an interleaved provisioning action could not be reproduced. A closed provisioning-response regression was added, and a new served run rendered the Overview approximately 80 ms after creation with its `Provisioning` state and honest KPI dashes.
- An independent evidence review found that the initially stored full-page captures repeated sticky interface regions and were incorrectly described as viewport captures. The final Overview evidence was replaced with the clean captures listed above, actual pixel dimensions were measured, and every cited capture now states its type and exact scope. The clean Incident viewport was renamed and explicitly classified as post-timestamp/pre-title so it cannot be mistaken for final title evidence.

## Remaining limitations

- This review does not establish formal WCAG 2.2 conformance, screen-reader interoperability, switch-control behavior, or automated color-contrast certification.
- Mobile navigation is horizontally scrollable by design; a future production UI should test discoverability with representative users and assistive technologies.
- Dense incident evidence is appropriate for the interview workbench but would benefit from filtering and progressive disclosure in a production-scale deployment.

Independent Stage 6 review concluded with zero unresolved high- or medium-severity UI/accessibility findings.
