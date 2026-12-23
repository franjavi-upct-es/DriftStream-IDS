<!-- docs/lab_notebook.md -->

# Lab notebook — DriftStream-IDS

Dated log of findings, anomalies, surprises and ideas. Newest entry first. Every
entry that touches a result names the run directory or commit it comes from.

Entry format:

```markdown
## YYYY-MM-DD — <short title>

- **Context:** task ID, experiment, run directory or commit
- **Observation:** what happened (numbers with units)
- **Interpretation:** what it probably means; how sure
- **Action:** what changes, if anything (task, ADR, deviation)
```

---

## 2026-12-23 — Essay audit after E7 and E8

- **Context:** `essay/essay.md` at 135a3f5 checked against the aggregated
  tables; new numbers in `results/aggregated/essay_numbers.json`
  (`python -m driftstream.analysis.essay_assets`).
- **Observation 1 (stale text):** the essay said attack duration was untested
  and that no replayed slice held a promotion. E7, E8 and `e5_parity_cic_drift`
  contradict both. The drift slice fails the 0.01 parity tolerance (mean |ΔF1|
  0.021 at 1 s, 0.093 at 5 s, Kafka, one seed).
- **Observation 2 (H6):** all 360 runs behind criterion 2 have `D ≥ A`, so its
  result holds by construction. The 440 others reach a median 98 % of the bound.
- **Observation 3 (H3):** 5,828 of 12,660 cases never recovered and pass by
  default; 12.4 % of the 6,832 recoveries beat the floor. The "37.5 % before any
  label" share mixed in log-normal runs, whose labels can arrive before the mean
  delay. With constant delays it is 159 of 578; 183 more occur at `D = 0`.
- **Observation 4 (H1):** "ARF absorbs the jump" is not supported: ADWIN fires
  on 35 % of onsets with `arf` and 41 % with `batch`, but on 10 % at `B` = 0.1 %
  and 56 % at 5 %.
- **Observation 5 (E3):** the onset is at 06:29 UTC, before the day's benign
  traffic; no run recovers in under 6.4 h at any delay, so E3 cannot show an
  effect of `D ≤ 2 h`.
- **Observation 6 (freeze):** the tag `prereg-v2` points at 66f96ec, which does
  not contain `docs/preregistration_v2.md`. The frozen files were committed in
  135a3f5, after the E7/E8 runs, whose manifests say `git_dirty: true`.
- **Action:** essay rewritten; it no longer calls H6/H7 pre-registered. Tag and
  Deviations entry left for the author to decide.

## 2026-12-06 — T6.5: the sanity review, and what the oracle bounds

- **Context:** T6.5; `analyze sanity` → `results/aggregated/sanity.json` over
  `results/runs` after the 2026-12-05 migration (one copy per run); checks as
  changed on 2026-12-06 (decision log).
- **Observation 1 (E2, oracle):** 10 of 725 E2 runs and 3 of 185 E2_lognormal
  runs have whole-stream regret below −1 error/1,000 against the `arf` oracle;
  the lowest is −6.54 (`results/runs/e2_kyoto_grid/225c4d9d/seed=2`, ≈ 9,700
  fewer errors over 1,482,431 flows). All 13 are `batch` at B = 0.05, 12 of them
  with `on_detect_sup`; no `arf` run goes below +2.25. For `batch`, B = 0.05,
  `on_detect_sup`, the median regret rises with delay: 2.05 (D = 0), 2.07 (1 h),
  3.01 (1 d), 8.49 (7 d); the negative values come from seeds 0 and 2 (E2) and 1
  and 3 (E2_lognormal). The oracle's error rate is 1.61–1.72 % across seeds. The
  budget check is clean in every family (spent ≤ B·N + C, released ≤ spent).
- **Interpretation 1:** a model-class gap, not a leak (fairly sure):
  HistGradientBoosting retrained on a 20,000-label window beats online ARF fed
  every label on Kyoto. A leak would make delay irrelevant; here regret grows
  with D and the label accounting holds. For H4 this means `batch` regret is
  measured against an `arf` oracle and carries a model-class term that can be
  negative.
- **Observation 2 (static):** adaptive runs that lose to the static model by
  more than 1 error/1,000: E1 88 of 960 (9.2 %), E4_policies 28 of 130 (21.5 %),
  E1_lognormal 1 of 180 (0.6 %); none in E2, E2_lognormal or E4_burst. On CIC the
  static model's regret is 347–349 errors/1,000. In E1, `batch` at B = 0.001
  loses by up to 36.7 (medians 18–24; worst
  `results/runs/e1_cic_grid/af31dfe3/seed=1`, periodic, D = 30 min), `batch` at
  B = 0.01 by at most 4.5 (medians 1.5–2.3), and `arf` only at D ≥ 30 min, by up
  to 63.0 (`results/runs/e1_cic_grid/d787558c/seed=3`, `on_detect_unsup`, B =
  0.001, D = 2 h). In E4_policies (B = 0.01, D = 30 min): `arf` 15 runs (median
  +3.1, max +17.1, `results/runs/e4_policies/89d320ec/seed=1`), `batch` 13
  (median +1.5, max +5.1). The E1_lognormal run is
  `results/runs/e1_lognormal/d1e98bc3/seed=1` (`batch`, periodic, B = 0.001,
  +36.8).
- **Interpretation 2 (probable, not yet checked run by run):** two mechanisms.
  (a) With a tiny budget, retraining replaces a model fitted on the whole
  warm-up with one fitted on a handful of labels, which can be worse than not
  adapting; at B = 0.01 the loss stays within a few errors/1,000 of the
  tolerance. (b) ARF fed labels 30 min–2 h late keeps learning the pre-drift
  concept after an onset. Both are findings about label-starved adaptation,
  not leaks: a leak makes adaptive runs better, not worse.
- **Action:** check 1 gates each run against the D = 0, B = 1 reference of its
  own learner: the `arf` oracle, and a new `batch_oracle` for `batch` runs
  (`regret_1000_within`); check 2 passes at ≤ 5 % (decision log 2026-12-06), so
  E1 and E4_policies still fail and stay explained here. Until the
  `batch_oracle` runs exist (`make refs-batch-oracle`), `batch` runs are only
  reported against the `arf` oracle, and check 1 does not gate E0, E3,
  E3_ablations or E4_burst, which run only `batch`. Before the essay cites (a)
  or (b), compare the macro-F1 series of the four worst runs above with their
  static and oracle runs.

## 2026-12-05 — Every simulator run existed three times

- **Context:** `analyze aggregate` failed with "runs saw different flows";
  `results/runs`, `simulate/runner.py` (`config_hash`).
- **Observation:** each of the 7,545 E0–E4 runs had three copies (written on
  2026-11-30, 12-01 and 12-05) with identical `metrics.parquet`, plus 4,320
  stale `e0_theory` pilot runs with `sample_every` 1000, whose oracles sample
  every 100 flows (the crash). The run hash included the `stream` node: Phase 5
  (Dec 1) and the Spark driver-memory setting (Dec 5) each renamed every run, so
  `skip_if_done` missed them and the suite ran again (about 6 h on Dec 5).
  `load_runs` read every copy.
- **Interpretation:** no number was wrong, but every one was counted three
  times: anything aggregated from `results/runs` before the fix had triple n,
  and the E0 CIs clustered by `config_hash` were too narrow.
- **Action:** `run_hash` (no `stream`, no null `slice`) names simulator runs;
  `load_runs` refuses duplicates; one copy per run kept, the other copies and
  the pilot deleted (decision log 2026-12-05). Outputs from `aggregate` onwards
  must be regenerated (`make results`).

## 2026-12-04 — Phase 7: the literature confirms the gap, and names it too

- **Context:** T7.1–T7.6, T7.8; `docs/sources/reading_list.md`,
  `docs/sources/sota_table.yaml`, `essay/essay.md`, draft PDF built in the
  workspace (6 pages, 2,065 words, 9 pending items).
- **Observation 1 (Table 1):** of five drift-adaptation studies read in full
  (INSOMNIA, OWAD, Chen et al., Mateen, Camarda et al.), four make a requested
  label available immediately or at the next update; INSOMNIA states it
  explicitly ("available as soon as the model needs them"). Mateen (RAID 2024)
  is the exception: it adds a latency of 1–10 batches, but only as a robustness
  test, and calls latency and error risk the two challenges of manual labelling.
- **Observation 2 (budgets vs time):** budgets range from 0.5 % (Camarda) to 70
  % (INSOMNIA) of traffic; none of the five varies label delay as a factor or
  derives a bound from it.
- **Observation 3 (newest work):** Apruzzese's ASIA CCS '26 SoK asks for
  deployment-faithful testbeds and notes daily alarm triage in its case study,
  but does not model when ground truth reaches the model.
- **Observation 4 (law):** the NIS2 24 h/72 h clocks start when the entity
  becomes aware of the incident (Art. 23(4)); a model that recovers late delays
  awareness, which is a sharper prognosis argument than "faster is better".
- **Interpretation:** the essay's claim is novel in the NIDS setting as scoped:
  the gap is acknowledged (Grzenda 2020 for streams, Mateen for NIDS) but not
  quantified as a floor.
- **Action:** essay drafted with the E0 numbers (calibration v1, to be refreshed
  after v2) and pending spans for E1–E6; `essay build --strict` keeps
  placeholders out of the submission.

## 2026-12-01 — Phase 6: calibration v2, the full E0 report and the analysis pipeline

- **Context:** T6.1–T6.5; `results/aggregated/e0_report.json` from the laptop
  (full E0, 4,320 main runs); E1 CIC calibration pilot; synthetic mini-study in
  `tests/integration/test_analysis_pipeline.py`.
- **Observation 1 (E1 calibration, v1):** on CIC the saturated candidate's
  `f1_ref` went as low as 0.31 and several cells sat at macro-F1 ≈ 0.5, the
  signature of a single-class evaluation block; the `m_a` curves were not
  monotone and `m_a` fell to 100 by default.
- **Observation 2 (E0, H1):** β_D = 0.935 [0.834, 1.036] (CI contains 1), β_B =
  11.27 (p < 0.05), detection rate 75 % (1,624 of 2,160 ADWIN runs), median
  relative error of `τ_det` 12.3 %.
- **Observation 3 (E0, H2):** the slopes of the KS arm are ≈ 1e-17: for a given
  seed `τ_det` is identical across `D` and `B`. TOST passes trivially. SEA
  control: detection rate 0. The stationary stream shows an alarm rate of 0.1
  but 0.0 false alarms per day.
- **Observation 4 (E0, H3):** 100 % of runs at or above the floor, but 1,248 of
  4,320 (29 %) are censored and count as passing; among the uncensored ones the
  share is also 100 %. Median relative error of the `τ_rec` prediction 3.3 %
  (ODS 6.1 %, ODU 2.1 %).
- **Observation 5 (E0, H4a):** R² = 0.948, β_D = 0.0074 > 0.
- **Interpretation:** (1) is a measurement artefact of calibration v1, not a
  property of CIC; v2 fixes it (random split halves, stable crossing, refusal on
  single-class samples). E0's `m_a` stays ≈ 100. (3) is structural, not a lucky
  estimate: the KS detector never reads a label and precedes any retrain, so its
  alarms cannot depend on `D` or `B`; the essay must say so instead of
  presenting the TOST as evidence of a measured effect. The stationary "alarm
  rate 0.1" counts alarms that fall inside the matching window of the
  (non-existent) onset; they are not false alarms by the §3 definition; to be
  stated in the E0 card. (4) The 29 % censoring is large: H3 holds on the
  uncensored runs too, but the essay reports the censored share next to the 100
  %.
- **Action:** prereg §4.3 v2 and the T6.2 operational rules (draft v0.4);
  `analyze e0` must be re-run after re-calibrating E0 and E1 with v2 (H4a now
  uses clustered SEs); the analysis pipeline (`make results`) is in place and
  was checked end to end on the synthetic mini-study (burst gain 0.25 × its
  bound there).

## 2026-11-25 — Phase 5: the services are the simulator, distributed

- **Context:** T5.1–T5.10; `deploy/`, `deploy/docker/`; synthetic pilots on a
  2-core, 7.8 GB container with the compose stack running (outputs in `/tmp`,
  not kept).
- **Observation 1 (equivalence):** with one flow per micro-batch the services on
  the in-memory bus give the simulator's predictions **exactly** (0 of 27,000
  decisions differ, max |Δscore| = 0) for ODS, KS/ODU, periodic + gate (5
  promotions, 3 rejections), DDM with log-normal delays, ARF + ADWIN + gate and
  the oracle reference (7,000 online revisions). The only exception is a budget
  burst, which starts one flow later (2 % decisions differ, chaotic through the
  selector's random stream).
- **Observation 2 (two bugs before any run):** forked service processes
  deadlocked in the scorer (the parent had run OpenMP and librdkafka threads),
  so processes are spawned (ADR-018); the memory runtime first froze the model
  at the _start_ of each micro-batch, which overstated the gap (3.1 % vs 0.16 %
  on Kafka at T = 5 s); a trigger fires at the _end_ of its interval.
- **Observation 3 (synthetic E5 pilot, KS/ODU, one promotion, ×60):** mean |ΔF1|
  on Kafka 0.0050 (T = 1 s) and 0.0016 (T = 5 s); memory 0.0008 (1 s), 0.031 (5
  s), 0.042 (30 s). The promotion went live 8 s late on Kafka and 175 s late in
  memory at T = 5 s: the **phase** of the batch grid relative to the promotion
  dominates single runs.
- **Observation 4 (speed):** at ×300 every flow was scored by v1 before the
  promotion arrived (8.8 % decisions differ); at ×60 v2 went live and the
  detector reset as designed (1.3 %).
- **Observation 5 (E6 pilot, 2 cores):** ≈ 1.3–1.9k flows/s; the scorer is the
  bottleneck in all four cells; `mapInPandas` is slower than driver-side scoring
  here (more serialisation, no spare cores).
- **Interpretation:** the stream deployment adds no logic, only latency, and E5
  can separate micro-batching from asynchrony. Single-run parity numbers are
  noisy because of the phase effect: E5 should be read over seeds and onsets.
- **Action:** run E5/E6 on the laptop with the real slices; report the
  memory/Kafka decomposition; keep the CIC slice at 12:00–13:00 UTC.

## 2026-11-25 — Phase 4: the E0 pilot fixed four things before the freeze

- **Context:** T4.1/T4.2 pilot on 2 cores; `/tmp` outputs, not kept; numbers in
  `docs/experiment_cards/e0.md`.
- **Observation 1 (learner):** with ARF, ADWIN detection was _faster_ at D =
  1,000 s than at D = 0 (1,916 vs 2,902 s): ARF learns online, so the error jump
  decays before detection; KS raised 6 alarms before t₀ and ODU never retrained
  (each alarm moved the change estimate forward). With the batch learner
  detection shifted by exactly D (2,237 → 3,237 s).
- **Observation 2 (generator):** the oracle's macro-F1 also fell from 0.95 to
  0.80 after the shift: the Gaussian drift increased the class overlap
  (post-drift Bayes error ≈ 0.19 for Δε = 0.2). Only ≈ 0.06 of the jump was
  recoverable, inside the noise of the windowed F1.
- **Observation 3 (metric):** every run "recovered" at t₀ + 10 s, because both
  windows are still pre-drift right after the onset.
- **Observation 4 (change estimate):** ODS retrained at the alarm in every run
  (τ_rec ≈ τ_det + 90 s instead of the predicted 5,000 s at B = 1 %). ADWIN's
  post-cut window began 1,500–6,600 s before t₀, so ≥ 500 labels "since the
  change" were already buffered, most of them pre-drift.
- **Observation 5 (SEA):** the SEA control had never run: wrong module
  (`river.synth`), `ConceptDriftStream(width=1)` overflows, and the rule
  orientation was inverted.
- **Interpretation:** (1) ARF violates A1; it stays in E1/E4 as a finding
  (relevant to the essay: an online learner that "adapts" also hides the drift
  from its own supervised detector). (2)–(4) were design or code errors that
  would have made E0 uninformative; all fixed before the freeze (decision log).
  After the fixes every E0 criterion passes on the pilot, with prediction errors
  of 2–12 %.
- **Action:** full E0 on the laptop; freeze the pre-registration if the full run
  confirms (T4.2); OD-1 (b) adopted pending confirmation.

## 2026-11-25 — Phase 3: the simulator meets River (and three silent bugs)

- **Context:** T3.1–T3.15; `simulate/`, `detectors/`, `learners/arf.py`; smoke
  runs in a scratch `results/` (not kept).
- **Observation 1 (parity):** with `B = 1`, constant `D` and continuous ARF, the
  engine's scores equal a reference loop on River's `simulate_qa` **bit for
  bit** at `D` ∈ {0, 7.5, 60} s (3,500 flows).
- **Observation 2 (theory vs. learner Δε):** on `synth_gaussian` (target Δε =
  0.20, 25,000 stream flows, `D` = 100 s, `B` = 5 %), ARF's measured error went
  6.0 % → 21.0 % (Δε ≈ 0.15, not 0.20): ODS also learns online, so ARF partly
  adapts. River's own ADWIN does not fire on that exact random-label sequence
  (299 pre, 310 post), while `predict()` fed the generator's Δε forecast an
  alarm after 758 s.
- **Observation 3 (silent bugs found by tests):** (a) River 0.27's native trees
  crash on string features, so ARF would have failed on every real CIC/Kyoto
  run; (b) the MMD detector could never fire (minimum p-value 1/201 > α =
  0.001); (c) River's DDM false-alarms early on stationary low-error streams
  (17/30 at 5 % error, 7/30 at 20 %).
- **Observation 4 (gate):** with an online champion, re-scoring the champion on
  the held-out labels made the gate reject every candidate (it had already
  learnt those labels).
- **Observation 5 (token bucket):** the random selector spends at ≈ `B` per
  flow, so the bucket stays near empty in steady state; the saved tokens
  available to a burst are ≈ `C` only right after a quiet period. Same
  conclusion as Phase 1 (gain ≤ `C/(Bλ)`), now seen in the counters.
- **Interpretation:** (2) E0 must feed `predict()` the _learner's_ measured
  ε₀/ε₁ and calibrate `m_a`, not the generator's Bayes values (`theory.json` is
  marked `provisional_m_a`); (3) all three would have biased E1–E4 without
  crashing loudly, except (a); (4) the gate must use prequential predictions for
  the champion; (5) strengthens OD-1 (b).
- **Action:** dense one-hot in ARF; MMD α = 0.01 and an α check; DDM parity
  test; prequential champion in the gate; decision-log entries; E0 analysis
  (T4.x) uses measured ε from the static/oracle runs.

## 2026-11-25 — Phase 2: what the real CIC-IDS2017 files contain

- **Context:** T2.1/T2.2; the dataset authors' labelling notebook
  (`GintsEngelen/CNS2022_Code`) and the DistriNet download pages.
- **Observation 1:** the latest release is CNS 2022 (`CICIDS2017_improved.zip`),
  with timestamps in UTC (µs precision), an `id` column,
  `"<attack> - Attempted"` labels and `Attempted Category`.
- **Observation 2:** Thursday contains **Infiltration - Portscan** with 71,767
  flows, which ARCHITECTURE did not list; the Thursday web attacks are tiny
  (13–73 effective flows) and Attempted-heavy.
- **Observation 3:** with the planned 25 % subsample, DoS Slowloris (3,859 →
  ≈ 965) and DoS Slowhttptest (1,740 → ≈ 435) fall below the 1,000-flow
  eligibility threshold of OD-4.
- **Interpretation:** the streaming phase has 7 eligible onsets on the full
  data, 5 at 25 %; the threshold should be defined on full-data counts, or the
  subsample raised, decided after the T3.12 benchmark.
- **Action:** canonical family list updated (`etl/cicids2017.py`, ARCHITECTURE
  §8, §16.3); OD-4 updated in the pre-registration.

## 2026-11-25 — Phase 1: the theory meets River

- **Context:** T1.1–T1.3; `theory/adwin_replay.py`, `theory/bounds.py`.
- **Observation 1:** a Python port of ADWIN using `cut_threshold` fires on
  exactly the same indices as River 0.27's Rust ADWIN (160/160 streams during
  development, 4 parameter sets).
- **Observation 2:** mean-field `n*` vs. River Monte Carlo mean (200 trials):
  within ≈ 5 % when uncensored (e.g. 0.05 → 0.25, `n_pre` = 5000: 92 vs. 97);
  first-order `ln(1/δ)/Δε²` = 155 (2.7× off for 0.05 → 0.15).
- **Observation 3:** with `C = 50`, `B = 1 %`, `λ = 10`, any burst saves at most
  500 s, against `m_a/(Bλ)` = 5,000 s for `m_a = 500`.
- **Observation 4:** log-normal delays (σ = 1) lower the expected floor from
  91,400 s to 34,757 s at `D` = 1 day.
- **Interpretation:** (2) the variance term matters at low error rates; (3) the
  E4 burst arm is near-null by design unless `C` varies; (4) judging log-normal
  runs against the constant floor would create false H3 violations.
- **Action:** changes C1–C6 in `docs/theory.md` §10 and ARCHITECTURE §4; OD-1
  opened in the pre-registration; log-normal floor in `predict()`.

## 2026-11-25 — Repository scaffold

- **Context:** ROADMAP Phase 0 (T0.1–T0.5).
- **Observation:** no experimental results yet.
- **Interpretation:** —
- **Action:** start Phase 1 (theory) and Phase 2 (data download) next.
