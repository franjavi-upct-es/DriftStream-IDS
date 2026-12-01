<!-- docs/decision_log.md -->
# Decision log — DriftStream-IDS

Small decisions that do not deserve an ADR. One line each, newest first.
Significant decisions go to `docs/adr/`.

| Date | Area | Decision | Reason |
|---|---|---|---|
| 2026-11-25 | Stream | E5 CIC slice set to 12:00–13:00 UTC (09:00–10:00 local, ADT = UTC−3) | Processed timestamps are UTC and the capture started 08:58 local: the old 09:00Z slice was before the capture and would have been empty |
| 2026-11-25 | Stream | Slices (`slice: {start, end}` or `{days\|hours}`) applied in `build_stream`, for the simulator and the stream mode alike | Parity pairs the same flows; empty slices fail loudly |
| 2026-11-25 | Stream | One `control.commands` message per policy decision, with the actions in order; label actions travel there too | The updater applies exactly the label sequence the policy counted (ADR-015) |
| 2026-11-25 | Stream | Drift monitor resets after a promotion when the new version first scores a flow | That is when the simulator resets (every later flow uses the new model) |
| 2026-11-25 | Stream | Champion pointer `(version, revision)`; online revisions published at most every `stream.publish_seconds` (1 s; 0 in the memory runtime) | Version numbers stay the simulator's; one MLflow model version per promotion, not per label |
| 2026-11-25 | Stream | Every run uses its own topic prefix and consumer groups, deleted afterwards (`keep_topics: false`) | Base topics are shared; runs must never read each other's messages |
| 2026-11-25 | Stream | Memory runtime processes a micro-batch at the end of its interval (labels released during it first, then scoring, then queries) | A micro-batch system fires its trigger after the interval; scoring with the model of the interval start overstated the gap |
| 2026-11-25 | Stream | Budget bursts start one flow later in the stream mode than in the simulator (documented, not fixed) | The selector has already decided the flow whose score raised the alarm; inherent to separate services |
| 2026-11-25 | Docker | MLflow server with `MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false`, 1 worker, 1 GB | Its GenAI job runner starts ≈ 9 huey consumers (≈ 1.9 GB) and was OOM-killed |
| 2026-11-25 | Docker | Single custom image `driftstream-spark` (no `Dockerfile.app`); built with `UV_NO_CACHE` and no `chown` | One image for master, worker and runner keeps driver/executor Python equal; size 6.2 → 3.7 GB |
| 2026-11-25 | Docker | Optional build secret `ca_bundle` (`DRIFTSTREAM_CA_BUNDLE`) | Image builds behind TLS-inspecting proxies (curl exit 60) |
| 2026-11-25 | Docker | Runner runs as `DRIFTSTREAM_UID:GID`, `HOME=/tmp`, mounted `src/` first on `PYTHONPATH` | Results stay owned by the user; live code in the driver |
| 2026-11-25 | Stream | E6 scorer lag = end offset of `flows.raw` − end offset of `flows.scored` | Spark keeps its offsets in the checkpoint, not in a consumer group |
| 2026-11-25 | Stream | Grafana dashboard built only on kafka-exporter metrics (topic offsets, group lag) | Throughput, lag, alarms and model updates are all offsets: no custom exporter needed |
| 2026-11-25 | E0 | Learner `batch` in E0 (and E3, E4b) | A1 needs a model whose error stays at ε₁ until it is retrained; ARF erodes Δε online and moves its scores (6 KS false alarms before t₀ in the pilot) |
| 2026-11-25 | E0 | Gaussian drift also shifts the attack mean along f₁ so the class separation (Bayes error ε₀) is kept | Without it only ≈ 0.06 of a 0.2 jump was recoverable (post-drift Bayes error ≈ 0.19) and recovery was noise-level |
| 2026-11-25 | Metrics | Recovery is searched after the first violating sample (0 if none) | Right after t₀ both windows are still pre-drift, so the old rule "recovered" every run at t₀ + 10 s |
| 2026-11-25 | Detectors | ADWIN and DDM report the maximum-likelihood split of their error bits as the change time (theory C8) | ADWIN's post-cut window started 1,500–6,600 s before t₀; ODS retrained at the alarm on pre-drift labels (prediction error 41 % → 9.5 %) |
| 2026-11-25 | E0 | Evaluation window 1,000 flows / samples every 100 in E0 | At λ = 10 the 10,000-flow window adds up to 1,000 s of lag to τ_rec |
| 2026-11-25 | E0 | Controls (SEA, stationary Gaussian) in their own experiment, SEA out of the main sweep | SEA ignores `target_delta_eps`: 2,880 of the 4,320 SEA cells would have been duplicates |
| 2026-11-25 | Data | SEA switch built from two `synth.SEA` generators; import `river.datasets.synth`; rule `x0 + x1 > θ` | `ConceptDriftStream(width=1)` overflows in River 0.27; `river.synth` does not exist in 0.27; the old rule was inverted (ε₀ = 1) — the SEA path had never run |
| 2026-11-25 | Calibration | `m_a`: smallest grid size whose candidate reaches (1 − κ) of a saturated candidate (5,000 labels) on a held-out block of 10,000 post-onset flows | Makes "oracle-level error" operational for a retrain; prereg §4.3 updated before the freeze |
| 2026-11-25 | E3 | Held-out family DoS Hulk, onset at one third of the streaming phase, exact π by thinning benign traffic | Largest streaming-phase family (158k flows); π = 20 % would otherwise exceed it at a 25 % subsample |
| 2026-11-25 | E4 | OD-1 option (b) adopted by default: C ∈ {50, 500, 5,000}; E4 split into policies / burst / burst baseline | No answer yet; (b) was the recommendation. The split avoids duplicate cells (k and C only matter for the burst) |
| 2026-11-25 | Sweeps | A single-valued CLI override removes that key from the experiment's sweep | `seed=3` on the command line was silently re-expanded by `seed: range(0,10)` |
| 2026-11-25 | Theory | OD-2 resolved: ODS, ODU and burst use label origin `CHANGE_POINT`; `collection_time` takes a `burst_start` | All detectors report the oldest observation of the triggering window as the change time (theory.md C7) |
| 2026-11-25 | Simulator | Event order at equal time: label release, then policy tick, then flow arrival | Same as River's `simulate_qa`; River parity is bit-exact at `B = 1` for `D` ∈ {0, 7.5, 60} s |
| 2026-11-25 | Simulator | Frozen-model fast path: non-online learners score the rest of a 1,024-flow chunk in one call, cached per model version | Batch/static learners went from ≈ 250 to 13–17k flows/s with identical outputs (unit-tested row-wise equality) |
| 2026-11-25 | Simulator | Promotion gate compares the candidate on the most recent held-out labels with the champion's **prequential** predictions on the same flows | An online champion has already learnt the held-out labels; re-scoring it would favour it |
| 2026-11-25 | Simulator | `run.policy_pairing: auto` maps detector kind × learner to a policy; E4 uses `explicit` and sweeps policy × detector, dropping the 10 invalid of 15 cells (`builder.pairing_error`) | Impossible cells (e.g. ODS with KS) are never run; E4 = 5 valid cells × 10 seeds |
| 2026-11-25 | Simulator | The oracle reference (`learner=oracle`) runs only with `detector=none` | It ignores detectors; other values would be duplicate cells |
| 2026-11-25 | Learners | ARF one-hot encodes string features **densely** over a warm-up vocabulary (top 32 per column) | River 0.27's native trees reject strings and treat absent keys as missing, so sparse one-hot never splits |
| 2026-11-25 | Detectors | MMD default `alpha = 0.01`, persistence 2; constructor rejects `alpha < 1/(n_permutations + 1)` | With 200 permutations the smallest p-value is ≈ 0.005, so `alpha = 0.001` could never fire |
| 2026-11-25 | Detectors | DDM keeps River defaults and is tested for parity with River, not for absence of false alarms | River's DDM (`warm_start` 30) false-alarms early on 17/30 stationary streams at 5 % error; DDM is a P1 secondary detector |
| 2026-11-25 | Sweeps | Sweep expansion composes once per config-group combination and applies value overrides with OmegaConf (keys must exist) | E0 (8,640 cells) expands in 36 s instead of > 10 min; equality with a full compose is unit-tested |
| 2026-11-25 | Bench | T3.12 throughput (2-core container, synthetic 10-D, B = 1 %): ARF+ADWIN 25.3k, ARF+KS 22.0k, ARF continuous 25.3k, batch periodic 56.6k flows/s | Recorded by `driftstream bench`; re-measure on the laptop before sizing the sweeps |
| 2026-11-25 | Data | CIC-IDS2017 source = CNS 2022 release `CICIDS2017_improved.zip` (Liu et al. 2022), not the WTMC 2021 files | The WTMC 2021 page points to it as the latest version; corrected labelling and extra features |
| 2026-11-25 | Data | Raw checksums use trust on first use: the first verified download records SHA-256 in `data/CHECKSUMS.raw` (committed); `--strict` refuses unknown files | Providers publish no checksums |
| 2026-11-25 | Data | Kyoto `Start Time` interpreted in `Asia/Tokyo` (configurable `source_tz`) until verified on the first month | Not stated in the provider documentation |
| 2026-11-25 | Data | Kyoto processed data partitioned by **UTC** month | `event_time` is UTC everywhere; local month boundaries would mix conventions |
| 2026-11-25 | Data | Kyoto numeric NaN imputed with warm-up medians, categorical NaN → `<missing>` | Same no-look-ahead rule as CIC |
| 2026-11-25 | Data | Subsampling is a load-time, seed-dependent operation (`data/subsample.py`); the ETL writes the full CIC table | Keeps one processed dataset for every subsample fraction and seed |
| 2026-11-25 | Tests | Raw fixtures generated deterministically in `tests/conftest.py`, not committed files | Keeps the first-line path rule and lets tests vary the fixture |
| 2026-11-25 | Tooling | `make setup` installs the `spark` extra | `uv sync` removes packages not requested, which would uninstall PySpark |
| 2026-11-25 | Theory | `n*` computed by a mean-field replay of River's exact ADWIN rule, not by the paper's bound | River's rule (verified by a port with identical alarms) differs from the paper; replay ≈ Monte Carlo within 5 % |
| 2026-11-25 | Theory | Recovery floor includes the bucket capacity: `D + (m_a − C)⁺/(Bλ)`; log-normal variants use the expected floor | Token bucket allows `C` saved labels; Jensen lowers the floor for heavy-tailed delays (theory.md §5.2, §5.5) |
| 2026-11-25 | Theory | `predict()` uses label origin `ALARM` for ODU until the KS change-time estimate exists (T3.6, OD-2) | ARCHITECTURE's original ODU row matched no consistent origin |
| 2026-11-25 | Tooling | Ruff `PLR0917` ignored project-wide | Model functions mirror equations with many documented parameters |
| 2026-11-25 | Theory | `theory predict` prints `null` for events that never happen | Strict JSON has no infinity |
| 2026-11-25 | Plan | Deadline 2027-02-01; target submission 2027-01-29 with a 3-day buffer; baseline plan kept, compressed plan as fallback | Confirmed deadline (Q1) is only 3 days before the old baseline end |
| 2026-11-25 | Essay | PDF only, built with Pandoc + LaTeX engine + BibTeX (`refs.bib`), IEEE CSL by default; no DOCX template | Course format confirmed (Q2) |
| 2026-11-25 | Essay | The essay cites the public repository `https://github.com/franjavi-upct-es/DriftStream-IDS` | Allowed and preferred (Q3); repository must be public by M7 |
| 2026-11-25 | Data | Kyoto MVP window stays 2007–2009, downloaded as 36 monthly archives (≈ 3.9 GB zipped); 2010–2015 is a stretch option | Archive covers 2006-11 → 2015-12 (Q6); 2010 alone is 5.2 GB zipped |
| 2026-11-25 | Compute | Sweeps run with `hydra.launcher.n_jobs=16` on the 20-core laptop, leaving headroom for the OS and Docker; GPU not used | Hardware confirmed (Q5); River and HGB are CPU-only |
| 2026-11-25 | Config | Hydra experiment files start with `# @package _global_` and carry the path comment on line 2 | Hydra parses the package directive only as the first line of a file; `tests/unit/test_repo_conventions.py` accepts exactly this exception |
| 2026-11-25 | Config | Root defaults list ends with `experiment: null`, after `_self_` | `experiment=<name>` then selects a group, and the experiment file overrides root values such as `experiment` and `seed` |
| 2026-11-25 | Config | No project copy of `configs/hydra/launcher/joblib.yaml`; the plugin's own `joblib` config is used | A same-named YAML triggers Hydra's deprecated schema matching; tune with `hydra.launcher.n_jobs=<n>` |
| 2026-11-25 | Tooling | mypy `warn_unused_configs = false` until the third-party overrides are used | The overrides for River, scikit-learn, PySpark, etc. are pre-declared |
| 2026-11-25 | CLI | Planned commands exit with code 3 and name their ROADMAP task | A missing feature is never mistaken for a silent success |
| 2026-11-25 | Conventions | Every file starts with a comment holding its relative path; enforced by a unit test | Project rule; JSON and lock files are exempt (no comment syntax / generated) |
