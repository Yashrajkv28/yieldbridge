# Simulation assumptions and causal model

Everything in this document is a fictional, deterministic prototype assumption. Values and formulas do not represent Shibuya, TESEC, or any other real equipment, process, test program, or specification.

## Scope freeze

- Factory: `SIM-FAB-01` only.
- Route: `PKG-01` die bonder -> `PKG-02` wire bonder -> `TST-01` test handler -> `TST-02` electrical tester.
- Sites: four fictional sites; assignment is round-robin `site_id = 1 + ((global_device_ordinal - 1) mod 4)`.
- Required fault scenarios: exactly `pkg_alignment_drift`, `handler_site3_contact_degradation`, and `handler_thermal_instability`.
- A run may also be `normal`, meaning no injected fault. Test-program mismatch and every other possible fault remain out of MVP scope.
- Each run uses 1-20 lots of 1-200 devices; demo default is 2 lots of 100. Devices never branch or rework in MVP.

These exact scenario contracts are private implementation/evaluation truth. Before reveal, a user can request and observe only `mode=normal|blinded_fault`; MQTT, API, WebSocket, UI, logs, analytics, and reasoning never expose the selected scenario, cause, station/site, formula ID, or schedule. Analytical hypothesis names remain possible explanations, never run-truth fields.

## Reproducible random values

The simulator MUST not use a process-global mutable random stream whose draw order changes when telemetry is added. Each synthetic draw is addressable:

```text
key = "yb-sim-v1|{seed}|{lot_ordinal}|{global_device_ordinal}|{channel}|{draw_index}"
digest = SHA-256(UTF-8(key))
u = (unsigned_big_endian(digest[0:8]) + 0.5) / 2^64
```

Independent uniform values `u1` and `u2` use different `draw_index` values. Standard normal noise uses Box-Muller:

```text
z = sqrt(-2 * ln(u1)) * cos(2*pi*u2)
```

The run ID and wall-clock timestamp are deliberately absent from the key, so the same seed/configuration produces the same values. Generated event IDs and timestamps may differ in a new run; the domain measurement/result sequence must be value-equivalent. Replay fixtures may freeze IDs and timestamps for byte-level checks.

Arithmetic uses IEEE-754 double precision internally. Published values are rounded half-even to six decimal places; pass/fail is evaluated before display rounding. The simulator version is public run metadata; the full exact configuration is stored only in the run's private truth row.

## Normal process assumptions

Nominal distributions and broad ingestion bounds are in `data-dictionary.md`. The following latent normalized deviations connect upstream conditions to test measurements:

```text
a = clip((alignment_error_um - 6) / 18, 0, 2)              # alignment deviation
w = clip((0.50 - pull_strength_estimate_n) / 0.20, 0, 2)   # weak-bond deviation
c = clip((socket_contact_resistance_mohm - 60) / 180, 0, 2)# contact deviation
t = clip(abs(chamber_temperature_c - 25) / 10, 0, 2)       # thermal deviation
```

`clip(x,lo,hi)=min(hi,max(lo,x))`. Each `z_*` below is an independently addressed standard-normal draw.

Selected process results:

```text
alignment_error_um = clip(3.0 + 1.0*z_align + alignment_fault_addition, 0, 100)
pull_strength_estimate_n = clip(0.62 + 0.04*z_pull, 0, 5)
socket_contact_resistance_mohm = clip(35 + 6*z_contact + contact_fault_addition, 0, 1000)
chamber_temperature_c = clip(25 + 0.8*z_temp + thermal_fault_addition, -55, 200)
die_visual_score = clip(98 - 20*a + 1.5*z_visual, 0, 100)
```

Final synthetic tester measurements:

```text
breakdown_voltage_v = clip(610 - 18*a - 6*w + 12*z_breakdown, 0, 2000)
leakage_current_ua = clip(8 + 48*a + 12*w + 50*c + 28*t + (3 + 10*t)*z_leakage, 0, 10000)
on_resistance_mohm = clip(34 + 7*w + 34*c + 5*t + 2*z_onres, 0, 5000)
forward_voltage_v = clip(1.18 + 0.035*z_forward + 0.025*t, 0, 20)
thermal_resistance_c_per_w = clip(0.68 + 0.05*a + 0.48*t + 0.04*z_thermal, 0, 100)
test_duration_ms = clip(760 + 45*z_duration + 35*t, 10, 60000)
```

These equations are authoritative for generated electrical/thermal values. Downstream labels MUST be derived from the values and rules below, never sampled independently:

| Rule | Failure code |
|---|---|
| `leakage_current_ua > 65` | `LEAKAGE_HIGH` |
| `on_resistance_mohm > 65` | `ON_RESISTANCE_HIGH` |
| `breakdown_voltage_v < 560` | `BREAKDOWN_LOW` |
| `forward_voltage_v < 1.00 or > 1.36` | `FORWARD_VOLTAGE_OUT_OF_RANGE` |
| `thermal_resistance_c_per_w > 1.25` | `THERMAL_RESISTANCE_HIGH` |
| `die_visual_score < 70` | `PKG_VISUAL_LOW` |

`result=fail` when one or more measurement-limit rules fire, otherwise `pass`. Multiple codes are retained in stable table order. No operational result code identifies a cause. `CONTACT_FALSE_REJECT` is forbidden in generated events, persisted test results, evidence, reasoning, REST/WebSocket responses, and UI. A private evaluation record may note the causal mechanism as structured truth, but that value is never copied into operational results.

## Fault schedules

Defaults use global device ordinal across lots. Exact configuration is private and persisted with ground truth; public run resources expose only mode. Scenario-specific progress equations below are normative.

### Scenario A — `pkg_alignment_drift`

- True cause: `PKG_ALIGNMENT_DRIFT` at `PKG-01`.
- Private default start ordinal: 40; ramp: 60 devices; remains active through run end.
- With global ordinal `g`, `p=0` for `g<40`; otherwise `p=clip((g-40+1)/60,0,1)`. Injection is `alignment_fault_addition = 32*p` micrometres; other fault additions are zero. Thus `g=39` adds 0, `g=40` adds 0.533333, and `g=99` adds 32.
- Expected direct signature: rising `alignment_error_um`, falling `die_visual_score`, high positive EWMA/change-window signal at PKG-01.
- Causal downstream path: alignment -> `a` -> leakage/breakdown/thermal terms and visual score -> later final failures.
- Delay: no arbitrary label delay is added. The observed delay is the simulated travel time from PKG-01 to TST-02. Analysis aligns records by device and uses PKG-01 event time before the same device's test time.
- Expected segmentation: affected later-device cohort and lots that contain it; not confined to one handler site.
- Intended leading deterministic hypothesis: `PKG_ALIGNMENT_DRIFT`.

### Scenario B — `handler_site3_contact_degradation`

- True cause: `HANDLER_CONTACT_DEGRADATION` at `TST-01`, `site_id=3`.
- Site assignment is frozen as `site_id(g)=1+((g-1) mod 4)`, so site 3 receives global ordinals `3,7,11,...`.
- For a site-3 device, its one-based exposure index is `k3(g)=floor((g+1)/4)`; it is undefined for other sites. The private default first affected exposure is `k3=11`, which is global ordinal `g=43`; ramp length is 40 site-3 exposures and the fault remains active through run end.
- For site 3, `p=0` when `k3<11`; otherwise `p=clip((k3-11+1)/40,0,1)`. For all other sites, `p=0`. Injection is `contact_fault_addition=220*p` milliohms.
- Boundary examples: `g=39` is site 3 with `k3=10`, addition 0; `g=40,41,42` are sites 4,1,2, addition 0; `g=43` is site 3 with `k3=11`, addition 5.5; `g=47` has `k3=12`, addition 11; `g=199` has `k3=50`, addition 220. This removes ambiguity between global device and site-exposure progress.
- Expected direct signature: site-3 contact resistance rises; site-3 yield separates from pooled sites 1, 2, and 4 across lot boundaries.
- Causal downstream path: contact -> `c` -> observed leakage/on-resistance terms -> synthetic false rejects.
- Expected segmentation: site 3 across upstream lots; upstream alignment and wire metrics remain comparable among sites.
- Intended leading deterministic hypothesis: `HANDLER_CONTACT_DEGRADATION`.

### Scenario C — `handler_thermal_instability`

- True cause: `HANDLER_THERMAL_INSTABILITY` at `TST-01`, all sites.
- Private default start ordinal: 40; active for the rest of the run.
- Injection is 0 for `g<40`; otherwise `thermal_fault_addition=14*sin(2*pi*(g-40+1)/8)` degrees Celsius. Thus `g=39` adds 0, `g=40` adds about +9.899495, `g=41` adds +14, and the eight-device period is exact. Other additions are zero.
- Expected direct signature: chamber temperature oscillation, elevated rolling standard deviation, alternating out-of-tolerance samples, no single-site isolation.
- Causal downstream path: temperature -> `t` -> leakage mean/variance, thermal resistance, forward voltage, and duration -> multi-code instability.
- Expected segmentation: multiple sites and lots in the same time window.
- Intended leading deterministic hypothesis: `HANDLER_THERMAL_INSTABILITY`.

## Station sequence and simulated time

For every device, the required normal event order is:

```text
PKG-01 enter -> telemetry -> exit
PKG-02 enter -> telemetry -> exit
TST-01 enter -> telemetry -> exit
TST-02 enter -> test.result -> exit
```

Station sequence numbers are monotonic per `(run,station)` and independent of timestamps. Event timestamps are simulated UTC time. `speed_multiplier` changes only wall-clock publication delay; it does not change simulated timestamps, values, site assignment, event order, anomaly windows, or results. Pause freezes publication and simulated time. Reset retains records and terminates the current run; a restart uses a new run ID.

## Detection assumptions

These are initial configuration values to be validated, not achieved performance claims:

- Drift signal: 20-device baseline plus 10-device current window; emit when mean change exceeds `max(3 synthetic units, 3*baseline_standard_error)` for two windows, or measurement-specific EWMA crosses its configured limit.
- Thermal variability: 16-device rolling window; emit when chamber-temperature standard deviation exceeds 5 degC with at least 12 valid samples.
- Site yield gap: at least 20 results at the candidate site and 40 pooled comparison results; emit when absolute yield gap exceeds 0.20 and the Wilson 95% intervals do not overlap.
- Consecutive failure alarm: five failures in the latest eight completed results, used only as an incident trigger and not as cause proof.
- Incident grouping: signals in the same run whose windows overlap or are separated by no more than the maximum simulated line transit time are grouped; grouping increments incident version.

Every anomaly stores method/config version, window, sample size, observed value, threshold, and source query. Insufficient samples produce no positive signal.

## Candidate signatures

| Hypothesis | Temporal expectation | Population expectation | Required signature checks |
|---|---|---|---|
| `PKG_ALIGNMENT_DRIFT` | PKG-01 alignment signal precedes same-device downstream failures | late cohort/lots, broadly across sites | alignment EWMA/change, visual-score decline, alignment-to-leakage association |
| `HANDLER_CONTACT_DEGRADATION` | site contact signal precedes site test rejects | one site across lots | contact rise, site-yield gap, other-site stability |
| `HANDLER_THERMAL_INSTABILITY` | temperature variability overlaps/precedes unstable tests | several sites/lots in time window | temperature rolling SD, thermal-result association, absence of one-site isolation |
| `TESTER_CALIBRATION_OFFSET` | tester-wide measurement shift after tester metadata change | all sites/lots | no injectable signature in MVP; control alternative normally scores low |
| `UPSTREAM_LOT_QUALITY` | upstream quality differences precede results | one/few lots across sites | control alternative for population comparison |

Candidate scoring and confidence mapping are frozen in `api-contracts.md`. Scenario truth is never a scoring input.

## Hidden ground truth and evaluation

Private `simulation_ground_truth` stores seed, exact scenario, true hypothesis, formula/config, exact schedule, affected station/site, expected measurements, and expected segmentation. Provisioning and access rules:

1. Public create accepts only mode, seed, speed, and scale. Under the factory lock, the truth-service role uses one connection/transaction to insert the public mode-only run, private truth/config, and audit row. Exact config is stored only in private truth. Any failure rolls back everything; there is no per-run token or token hash.
2. Blinded selection is exactly: `message=UTF8("yb-scenario-v1|" + unsigned_decimal_seed)`; `digest=HMAC-SHA256(BLINDING_SECRET_VERSIONED,message)`; interpret all 32 digest bytes as unsigned big-endian `uint256`; `digest mod 3` maps `0=Scenario A`, `1=Scenario B`, `2=Scenario C`. Seed decimal has no sign/space/leading zero except `0`. Normal mode stores private normal truth. The secret is backend-only and its version ID is private.
3. Selector golden fixtures with test secret `yieldbridge-selector-fixture-secret-v1` are: seed 0 -> digest `599c0ace1b38501fdb457de58b6e588ebbf7a286345849d6931b615054163330` -> A; seed 2 -> `6bfa5c1726a9e46b02e37edcca46124c1ba6fbfd4efdb03651cedaf7e472aff1` -> B; seed 3 -> `71f2bc3e9a2ea06255941db2e51e1be82e7d654941024bd80a71effda6f42e95` -> C.
4. The separate simulator container uses env-only `SIMULATOR_SERVICE_TOKEN` to poll `POST http://api:8000/internal/v1/simulator/claims/next` on the private Compose network with instance/request IDs. API constant-time authenticates before DB access. A private-role `FOR UPDATE SKIP LOCKED` transaction leases the oldest provisioning run for 30 seconds and returns exact config only in the response.
5. Retry with the same instance/request returns the same unexpired lease/config. Simulator ACKs through `/internal/v1/simulator/claims/{lease_id}/ack`; matching unexpired ACK atomically makes the run active and repeat ACK is idempotent. Expiry permits a new generation/lease; old/wrong instance or generation is denied. Three expiries fail the run generically. Two concurrent callers cannot win the same generation.
6. The internal routes are not forwarded by the web reverse proxy. Authorization header and exact config body are fully redacted. Clear HTTP is accepted only on the laptop's isolated Docker network; production/nonlocal use requires TLS/mTLS, rotating workload identities, and network policy.
7. Lease ACK checks an exact already-acknowledged retry first, returning stored 200 before unacknowledged/expiry checks. Before a 200 ACK, simulator publishes zero lifecycle/telemetry/events. A no-response may retry identically; any received non-200 or expiry immediately zeroizes in-memory config and abandons the run. This and single-winner leasing are mandatory split-brain controls.
8. Public pause/resume/reset/blinded-inject only issue monotonic `simulation_command` versions and queued jobs; applied state stays unchanged. The acknowledged holder polls the private command endpoint, receives exactly `last_applied+1`, applies idempotently, and ACKs applied/failed. Only ACK transaction changes applied public state/version/job and emits audit/outbox. Blinded activation uses already loaded private config and discloses nothing.
9. Command retry is same version after five seconds, max three/30 seconds. Wrong instance/lease, stale cursor, out-of-order version, or conflicting ACK is rejected. Timeout/failure/silent holder fails run health, revokes holder, and quarantines late events. Pause/reset stop generation before ACK; resume/injected telemetry starts only after ACK 200.
10. The private schema is owned by the truth-service role. Ordinary application, ingestion, KPI, anomaly, candidate, reasoning, and provider roles have `USAGE/SELECT` revoked. No public/debug endpoint can query it.
11. Pre-reveal serializers reject forbidden truth keys/values and causal attribution codes. Provider inputs contain hypotheses and operational evidence only.
12. Replay locks a completed/reset source and factory, then the truth role atomically copies seed, secret-version reference, and exact private config into a new private truth row while creating a new public run ID/token/source link and audit. Replay remains blinded, uses normal leasing, creates new global lot/device IDs, and does not inherit a prior reveal.
13. After verified analysis, engineer/admin/auditor may reveal with confirmation. The private comparator evaluates the immutable pre-reveal prediction and audits it; reveal never changes historical scores/analysis.
14. Batch evaluation captures prediction first, then reads truth through the private evaluation role. A non-routed `EVALUATION_MODE=true` override can choose exact scenarios and is audited.

At least ten fixed seeds per fault scenario plus normal-run controls are required by final validation. No detection rate, leading-hypothesis rate, delay, false-alarm rate, or throughput value may be claimed before those commands are actually run and logged.

## Limitations

- Coefficients are selected to make causal paths observable in a laptop demo, not to model semiconductor physics.
- Measurements omit many real process variables and interactions.
- Four sites, sequential routing, no rework, and synthetic time simplify factory behavior.
- HMAC demonstrates message integrity but is not a substitute for production device identity, certificate management, network segmentation, or key rotation infrastructure.
- The shared simulator service token and clear HTTP private-network lease are local-development controls, not a production workload-identity or transport-security design.
- Recommendations concern the fictional simulator only. Real maintenance, electrical, mechanical, thermal, safety, and process limits require authorized equipment experts and validated documentation.
