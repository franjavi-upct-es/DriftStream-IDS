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
