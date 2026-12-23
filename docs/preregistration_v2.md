<!-- docs/preregistration_v2.md -->

# Pre-registration v2 — the useful window of a verified label

| Field        | Value                                                                                                                                |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------ |
| Status       | **DRAFT v2.0** (2026-12-08) — not frozen                                                                                             |
| Freeze point | Git tag `prereg-v2`, after the mechanical pilot (§7) and **before** any E7 or E8 run with seeds 0–4                                  |
| Frozen with  | This file, `src/driftstream/analysis/prereg_v2.py` (the decision code), `configs/experiment/{e7_duration,e7_refs,e8_fast_lane}.yaml` |
| Relation     | Adds H6–H8 to `docs/preregistration.md` (H1–H4, rules tag `rules-v1`). H1–H4 and their decisions are not changed or re-tested here   |

> **Rule:** once `prereg-v2` is tagged, §1–§6 are not edited. Any change is
> recorded under **Deviations** with a date, a reason and its expected effect.
> `git log prereg-v2..HEAD -- <frozen files>` lists every change after the
> freeze.

## 1. Where these hypotheses come from (stated honestly)

H6–H8 were formulated on **2026-12-08, after looking at E1–E4**. They are
therefore not tested on those data. They are tested only on **new runs** (E7,
E8) whose configurations, decision rules and analysis code are frozen first. The
observations that motivated them (exploratory; lab notebook, 2026-12-08):

1. With `arf` on CIC-IDS2017, regret at `D` = 5 min and `B` = 5 % (median 137
   errors/1,000) is no lower than at `D` = 0 and `B` = 0.1 % (134). For `D` ≥ 30
   min the budget stops mattering (239–306; static 348).
2. The CIC attack families are active for 10–20 min (DoS, DDoS) to 30–90 min
   (Portscan): with `D` ≥ 30 min an attack's labels arrive after it ends.
3. In E3 the injected attack lasts until the end of the stream (≈ 2 days ≫ `D`),
   and regret is flat in `D` (≈ 44 at every delay).
4. On Kyoto 2006+, whose regimes last weeks, `D` ≤ 1 day costs nothing and `D` =
   7 days doubles regret.
5. The H3 violations concentrate on attack families similar to earlier ones.

**Account to be tested.** The recovery floor of H3,
`floor = D + (m_a − C)⁺/(Bλ)`, says when label-driven adaptation can recover at
the earliest. Whether that recovery is worth anything depends on how long the
drift episode lasts. For an episode of duration `A`, a model that is no better
than static until `floor` and at best as good as the oracle after it recovers at
most the share

```text
g_max = (A − floor)⁺ / A
```

of the static-to-oracle gap inside the episode. A verified label only helps
while the attack it describes is still running.

## 2. Confirmatory hypotheses and decision rules

Significance level 0.05. Bootstrap intervals are BCa, 10,000 resamples, over
seeds within a cell (`stats.py`).

### H6 — Gain from label-driven adaptation is bounded by the useful window

- **Data:** E7 (§3), `arf` arms (`continuous`, `on_detect_sup`), seeds 0–4.
- **Unit:** one run (one injected onset at `t0`, attack window `[t0, t0 + A]`).
- **Window errors:** `E_x` = errors of run `x` on the flows of the window, from
  `series.parquet` (`cum_errors` at the last sample ≤ `t0 + A` minus at the last
  sample < `t0`), for the run, the static reference and the oracle reference of
  the same stream (same `stream_signature`).
- **Observed gain share:** `g = (E_static − E_run) / (E_static − E_oracle)`.
  Streams where `E_static − E_oracle ≤ 10` errors are excluded and counted (no
  gap to recover).
- **Floor:** `floor = D + (m_a − C)⁺/(Bλ)` with `m_a` the median over the E7
  calibration seeds (100–104, §3.3) for the run's family, `C` the bucket
  capacity and `λ` the arrival rate of the run inside the window (flows in the
  window / `A`). If the calibration censors `m_a`, `floor = D`.
- **Predicted bound:** `g_max = (A − floor)⁺ / A`.
- **Decision (supported if all hold):**
    1. **Bound:** ≥ 95 % of runs satisfy `g ≤ g_max + 0.05`;
    2. **Crossover:** over the runs with `floor ≥ A` (`g_max = 0`), the mean `g`
       is equivalent to 0 by TOST with margins ±0.10;
    3. **Shape:** over cells (family, `A`, `D`, `B`, policy), the Spearman
       correlation between the cell mean of `floor/A` and the cell mean of `g`
       is negative (one-sided p < 0.05).
- **Refuted** if (1) or (2) fails. **Inconclusive** if only (3) fails. Each run
  that violates (1) is inspected for label leaks before interpretation.

### H7 — A small fast lane recovers most of the cost of slow verification

- **Data:** E8 (§3), `arf` arms (`continuous`, `on_detect_sup`), seeds 0–4,
  natural CIC-IDS2017 stream, `B` = 1 %, fast lane `D_f` = 5 min.
- **Unit:** a pair (regular delay `D_s`, policy, seed); `R(φ)` is the run's
  `regret_1000` against the oracle (`e1_refs`, same seed), with fast share `φ`.
- **Gap:** `Δ = R(0) − R(1)`. **Recovered:** `r = R(0) − R(0.1)`.
- **Decision:**
    1. **Precondition:** the mean `Δ` > 0 (paired, one-sided p < 0.05). If it
       fails, H7 is `inconclusive` (no cost of slow verification to recover);
    2. **Supported** if the mean of `r − 0.5·Δ` > 0 (paired t-test over the 20
       pairs, one-sided p < 0.05): `φ` = 0.1 recovers more than half the gap;
    3. **Not supported** otherwise.
- Reported either way: the share `r/Δ` with a BCa CI, and `R(φ)` for every `φ`.

### H8 — Exploratory: the floor holds for novel attacks, not for recurrences

No confirmatory claim. On the E1 and E1_lognormal onsets (data already seen),
H3's violations are tabulated by whether the family, or a family of the same
group, appeared earlier in the stream (groups: DoS = {Slowloris, Slowhttptest,
Hulk, GoldenEye, DDoS}; scans = {Infiltration – Portscan, Portscan}). Also
reported: the share of violating onsets that recover before any post-onset label
could have arrived (`τ_rec < D`), and in E3 the share of violations whose `m_a`
is censored. In E7 every attack is novel by construction (removed from warm-up),
so (1) of H6 is the confirmatory version of this account.

## 3. Experiments

### 3.1 E7 — attack duration × verification delay (`e7_duration.yaml`)

E3's injection (`data/injection.py`) with a finite attack window: the held-out
family is spliced in at `t0` with prevalence 0.3 **inside** `[t0, t0 + A]`, and
the traffic after the window is benign again. `t0` is Thursday 12:00 UTC
(`t0_fraction` 0.432), when the lab's daily traffic starts: benign flows arrive
only between 12:00 and 20:00 UTC (about 2.5 flows/s after the 25 % subsample),
so the 8 h window covers one working day. At E3's fraction (1/3), `t0` falls at
night and a 10-min window holds no benign flow (found by the mechanical pilot).
With 0.3 no window needs more flows than the family has after the subsample (≈
31k for 8 h), so no benign flow is thinned. Grid: family ∈ {DoS Hulk, Portscan}
× `A` ∈ {10 min, 30 min, 2 h, 8 h} × `D` ∈ {0, 5 min, 30 min, 2 h, 8 h} × `B` ∈
{5 %, 20 %} × detector ∈ {none → `continuous`, adwin → `on_detect_sup`} × seeds
0–4 = 800 runs. `arf`, random selection, `C` = 50, errors sampled every 100
flows.

### 3.2 References (`e7_refs.yaml`)

Per stream (family, `A`, seed): the oracle (`arf`, `D` = 0, `B` = 1) and the
static model. 80 runs.

### 3.3 Calibration of `m_a`

`driftstream calibrate experiment=e7_duration injection.duration_seconds=28800 --seeds 100-104`:
`m_a` is a property of the family, its prevalence and the learner, calibrated
once on the longest window (the calibration key excludes `A`,
`evaluation/calibration.py`). The calibration runs before the freeze. Its output
(`results/calibration/e7_duration.json`) is committed with the tag, so the
predicted bound of every cell is fixed in advance.

### 3.4 E8 — fast lane (`e8_fast_lane.yaml`)

Natural CIC-IDS2017 (same stream and seeds as E1). `B` = 1 %. Each queried label
independently takes the fast lane (`D_f` = 5 min) with probability `φ` and the
regular lane (`D_s`) otherwise (`TwoTierDelay`). Grid: `φ` ∈ {0, 0.1, 0.25, 0.5,
1} × `D_s` ∈ {2 h, 24 h} × detector ∈ {none, adwin} × seeds 0–4 = 100 runs.
References: `e1_refs`.

### 3.5 E1-dense — exploratory (`e1_dense.yaml`)

`arf`, `continuous`, random selection, `B` ∈ {1 %, 5 %}, `D` ∈ {0, 1, 2, 5, 10,
15, 20, 30, 60, 120 min}, seeds 0–4. Descriptive only: the regret curve in `D`,
plotted against the active durations of the CIC attack families. Not frozen, not
part of any decision.

## 4. Exclusions and failures

- A run that fails is re-run once with the same seed. If it fails again it is
  reported as missing, never replaced.
- No run is excluded for its result. The only exclusion is the one in H6
  (streams with no static-to-oracle gap), and it is counted.
- E7/E8 runs are not added to the H1–H4 families:
  `configs/analysis/families.yaml` gains E7, E8 and E1_dense, which
  `hypotheses.py` does not read.

## 5. Outputs

`driftstream analyze prereg-v2` writes `results/aggregated/hypotheses_v2.json`
with one label per hypothesis (`supported`, `refuted` / `not supported`,
`inconclusive`, `pending`), as in `preregistration.md` §2.

## 6. What would change the essay

- **H6 supported:** the essay's central claim becomes "a label is only worth
  something while the attack lasts", with E7 as the confirmatory test.
- **H6 refuted:** the useful-window account is wrong. The essay reports it, and
  E1's saturation stays an unexplained observation.
- **H7 supported:** the prognosis recommends a fast triage lane over larger
  budgets. **Not supported:** it reports that budget split alone does not help.

## 7. Mechanical pilot (before the freeze)

Seed 99 only, written outside `results/runs` and deleted afterwards. It checks
only mechanics: runs complete, references pair by stream, the window holds the
expected number of attack flows, and `analyze aggregate` runs on the pilot runs.
No H6/H7 quantity is computed on the pilot: the decision code is tested on
synthetic data with known answers (unit tests).

## Deviations

_None yet. Entries are added only after the freeze._
