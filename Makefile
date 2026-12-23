# Makefile
# Human-friendly entry points (PROJECT_STRUCTURE.md §8). Targets for later
# phases already exist and fail loudly until their task is implemented.

UV      ?= uv
RUN     := $(UV) run
PYTEST  := $(RUN) pytest

# PyArrow's default allocator (mimalloc) keeps freed memory cached; the
# system one lowers each sweep worker's load peak from ~1.7 to ~1.4 GB.
export ARROW_DEFAULT_MEMORY_POOL ?= system

# Worker processes for sweeps and calibrations. Default: one per 2 GB of
# available memory, between 1 and 16 (a CIC/ARF worker peaks near 1.5 GB
# and ARF grows during a run; the configs' n_jobs = 16 can exhaust 32 GB).
# Override with `make all JOBS=8`; empty JOBS keeps each config's n_jobs.
JOBS ?= $(shell awk '/^MemAvailable:/ {n = int($$2 / 2097152); \
	print (n < 1 ? 1 : (n > 16 ? 16 : n))}' /proc/meminfo 2>/dev/null)
JOBS := $(JOBS)
J    := $(if $(JOBS),-j $(JOBS))
CALJ := -j $(or $(JOBS),16)

# One step at a time even under `make -j`: two sweeps, or a sweep and a
# stream experiment, at once exhaust the laptop's memory.
.NOTPARALLEL:

# The ETL writes CHECKSUMS.sha256 last, so it marks a finished dataset:
# `make data` skips an ETL whose output exists (delete the file to redo it).
CIC_DONE     := data/processed/cicids2017/CHECKSUMS.sha256
CIC_ATT_DONE := data/processed/cicids2017_att/CHECKSUMS.sha256
KYOTO_DONE   := data/processed/kyoto2006/CHECKSUMS.sha256

# Calibrations are committed and E7's is frozen with prereg-v2: an existing
# file is never recomputed (delete it to redo the calibration).
CAL := results/calibration

# A stream experiment writes its summary CSV last; an existing summary is
# not replayed again (delete it to redo the experiment).
STREAM := results/stream
E5_DONE := $(foreach e,e5_parity_cic e5_parity_kyoto e5_parity_cic_drift,$(STREAM)/$(e)/parity_summary.csv)
E6_DONE := $(STREAM)/e6_throughput/perf_summary.csv

.DEFAULT_GOAL := help
.PHONY: stream-monitoring help setup lint format typecheck test test-all coverage check e0-sensitivity e3-att \
	data bench e0 e1 e2 e3 e4 stream-up stream-down stream-status stream-smoke \
	stream-e5 stream-e5-memory stream-e6 refs-batch-oracle e7-calibrate e7 e8 e1-dense prereg-v2 aggregate analyze-e0 hypotheses sanity figures tables results essay essay-strict all clean-interim \
	prereg-v2-frozen

help: ## List the available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# ---------------------------------------------------------------- Phase 0
setup: ## Create the environment (PySpark, Kafka, MLflow) and the git hooks
	$(UV) sync --all-groups --all-extras
	@if [ -d .git ]; then $(RUN) pre-commit install; fi

lint: ## Ruff lint + format check + import contracts
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) lint-imports

format: ## Apply Ruff fixes and formatting
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

typecheck: ## mypy on the library
	$(RUN) mypy

test: ## Fast tests (no slow, no stream)
	$(PYTEST) -m "not slow and not stream"

test-all: ## Every test, including integration and slow
	$(PYTEST)

coverage: ## Fast tests with a coverage report
	$(PYTEST) -m "not slow and not stream" --cov --cov-report=term

check: lint typecheck test ## Everything CI runs

# ------------------------------------------------------- later phases
data: $(CIC_DONE) $(KYOTO_DONE) ## Download + ETL (skipped when done) + validate both datasets (Phase 2)
	$(RUN) driftstream data validate --dataset all

$(CIC_DONE):
	$(RUN) driftstream data download --dataset cic
	$(RUN) driftstream data etl --dataset cic

$(KYOTO_DONE):
	$(RUN) driftstream data download --dataset kyoto
	$(RUN) driftstream data etl --dataset kyoto --spark-master 'local[16]'

# Second CIC ETL for the E3 A-ATT ablation: attempted flows as attacks.
$(CIC_ATT_DONE): $(CIC_DONE)
	$(RUN) driftstream data etl --dataset cic dataset.attempted_policy=attack dataset.processed_dir=data/processed/cicids2017_att

bench: ## Simulator throughput benchmark (T3.12)
	$(RUN) driftstream bench

e0: $(CAL)/e0_theory.json ## E0: calibrate (seeds 100-104), oracle refs, controls, grid, analysis
	$(RUN) driftstream run experiment=e0_refs $(J)
	$(RUN) driftstream run experiment=e0_controls $(J)
	$(RUN) driftstream run experiment=e0_theory $(J)
	$(RUN) driftstream analyze e0

e0-sensitivity: ## E0 sensitivity: ADWIN delta and KS w_test (T4.7)
	$(RUN) driftstream run experiment=e0_sensitivity detector=adwin detector.delta=0.0002,0.002,0.02 $(J)
	$(RUN) driftstream run experiment=e0_sensitivity detector=ks_scores detector.w_test=500,1000,2000 $(J)

e1: $(CAL)/e1_cic_grid.json | $(CIC_DONE) ## E1 CIC-IDS2017: calibrate, refs, grid, headline seeds, log-normal
	$(RUN) driftstream run experiment=e1_refs $(J)
	$(RUN) driftstream run experiment=e1_cic_grid $(J)
	$(RUN) driftstream run experiment=e1_headline $(J)
	$(RUN) driftstream run experiment=e1_lognormal $(J)

e2: $(CAL)/e2_kyoto_grid.json | $(KYOTO_DONE) ## E2 Kyoto 2006+: calibrate, refs, grid, log-normal
	$(RUN) driftstream run experiment=e2_refs $(J)
	$(RUN) driftstream run experiment=e2_kyoto_grid $(J)
	$(RUN) driftstream run experiment=e2_lognormal $(J)

e3: $(CAL)/e3_injected.json | $(CIC_DONE) ## E3 injected drift: calibrate, refs, grid, A-FEAT ablation
	$(RUN) driftstream run experiment=e3_refs $(J)
	$(RUN) driftstream run experiment=e3_injected $(J)
	$(RUN) driftstream run experiment=e3_ablations $(J)

refs-batch-oracle: ## Only the batch_oracle references of E0-E3 (within-class, hours)
	$(RUN) driftstream run experiment=e0_refs learner=batch_oracle $(J)
	$(RUN) driftstream run experiment=e3_refs learner=batch_oracle $(J)
	$(RUN) driftstream run experiment=e1_refs learner=batch_oracle $(J)
	$(RUN) driftstream run experiment=e2_refs learner=batch_oracle $(J)

e3-att: $(CIC_ATT_DONE) ## E3 A-ATT ablation (second ETL with attempted flows as attacks)
	$(RUN) driftstream run experiment=e3_ablations_att $(J)

e4: | $(CIC_DONE) ## E4 policies, bursts (C x k x D, OD-1 b) and ODU baseline
	$(RUN) driftstream run experiment=e4_policies $(J)
	$(RUN) driftstream run experiment=e4_burst $(J)
	$(RUN) driftstream run experiment=e4_burst_baseline $(J)

# ---------------------------------------------------------------- Phase 5
e7-calibrate: $(CAL)/e7_duration.json ## E7 m_a calibration (longest window; before the prereg-v2 freeze)

# Calibration files (seeds 100-104, preregistration §4.3), made only if missing.
$(CAL)/e1_cic_grid.json $(CAL)/e3_injected.json $(CAL)/e7_duration.json: | $(CIC_DONE)
$(CAL)/e2_kyoto_grid.json: | $(KYOTO_DONE)
$(CAL)/%.json:
	$(RUN) driftstream calibrate experiment=$* --seeds 100-104 $(CALJ)

# E7's m_a comes from the longest attack window (preregistration_v2.md §3.3).
$(CAL)/e7_duration.json:
	$(RUN) driftstream calibrate experiment=e7_duration injection.duration_seconds=28800 --seeds 100-104 $(CALJ)

# H6/H7 are tested only on runs made after the freeze (preregistration_v2.md
# §7): E7 and E8 refuse to start in a git checkout without the tag. Outside
# a checkout (a release archive) the freeze cannot be checked.
prereg-v2-frozen:
	@if git rev-parse --git-dir >/dev/null 2>&1; then \
		git rev-parse -q --verify refs/tags/prereg-v2 >/dev/null || { \
			echo "E7/E8 need the prereg-v2 tag first: mechanical pilot, then freeze (docs/preregistration_v2.md §7)" >&2; \
			exit 1; }; \
	else echo "warning: not a git checkout, prereg-v2 freeze not checked" >&2; fi

e7: prereg-v2-frozen | $(CIC_DONE) ## E7 attack duration x delay (H6; after the prereg-v2 tag)
	$(RUN) driftstream run experiment=e7_refs $(J)
	$(RUN) driftstream run experiment=e7_duration $(J)

e8: prereg-v2-frozen | $(CIC_DONE) ## E8 fast verification lane (H7; after the prereg-v2 tag)
	$(RUN) driftstream run experiment=e8_fast_lane $(J)

e1-dense: | $(CIC_DONE) ## E1-dense: fine delay grid for arf (exploratory)
	$(RUN) driftstream run experiment=e1_dense $(J)

stream-up: ## Start Kafka, Spark and MLflow (docker compose, profile core)
	$(RUN) driftstream stream up

stream-monitoring: ## Start core + Prometheus/Grafana (http://127.0.0.1:3000)
	$(RUN) driftstream stream up --monitoring

stream-down: ## Stop the docker compose stack
	$(RUN) driftstream stream down

stream-status: ## Check that Kafka and MLflow answer
	$(RUN) driftstream stream status

stream-smoke: ## End-to-end smoke test on the running stack (1k flows)
	$(PYTEST) -m stream tests/e2e

stream-e5: $(E5_DONE) ## E5 parity: CIC and Kyoto slices (1/5/30 s) and a CIC slice with a promotion (1/5 s), Kafka + memory

# `stream up` waits until the stack is healthy and does nothing if it runs.
$(STREAM)/%/parity_summary.csv: | $(CIC_DONE) $(KYOTO_DONE)
	$(RUN) driftstream stream up
	$(RUN) driftstream stream run experiment=$* --transport kafka,memory

stream-e5-memory: ## E5 deterministic decomposition only (no docker needed)
	$(RUN) driftstream stream run experiment=e5_parity_cic --transport memory
	$(RUN) driftstream stream run experiment=e5_parity_kyoto --transport memory

stream-e6: $(E6_DONE) ## E6 throughput/latency: partitions x trigger x scorer variant

$(E6_DONE): | $(CIC_DONE)
	$(RUN) driftstream stream up
	$(RUN) driftstream stream run experiment=e6_throughput

aggregate: ## Per-family runs/onsets/series + stream summaries (T6.1)
	$(RUN) driftstream analyze aggregate

analyze-e0: ## E0 report (theory vs. simulation; E0 parts of H1-H4)
	$(RUN) driftstream analyze e0

hypotheses: ## Apply the pre-registered decision rules (T6.2)
	$(RUN) driftstream analyze hypotheses

sanity: ## Sanity review of the aggregated results (T6.5)
	$(RUN) driftstream analyze sanity

figures: ## Regenerate the essay figures (T6.3)
	$(RUN) driftstream analyze figures

tables: ## Regenerate the essay tables (T6.4)
	$(RUN) driftstream analyze tables

prereg-v2: ## Apply the preregistration_v2.md rules (H6, H7) and H8 tables
	$(RUN) driftstream analyze prereg-v2

results: aggregate analyze-e0 hypotheses prereg-v2 sanity figures tables ## Every analysis output from stored runs (Phase 6)

essay: ## Build the draft essay PDF (pending results shown in red)
	$(RUN) driftstream essay build --format pdf

essay-strict: ## Submission build: fails while any result is pending
	$(RUN) driftstream essay build --format pdf --strict

# The whole pipeline in order: data, tests, every simulator experiment,
# the stream experiments on the docker stack (stopped afterwards to free
# memory), then every analysis output and the essay. Completed runs, ETLs,
# calibrations and stream summaries are skipped, so a re-run only does
# what is missing; the analysis and the essay are always rebuilt. E7/E8
# stop the pipeline until the prereg-v2 tag exists (see prereg-v2-frozen).
PIPELINE := data test e0 e1 e2 e3 e3-att e4 e1-dense e7-calibrate e7 e8 \
	stream-e5 stream-e6 stream-down results essay

all: $(PIPELINE) ## Full pipeline, end to end (data -> runs -> stream -> results -> essay)

clean-interim: ## Remove temporary ETL outputs
	rm -rf data/interim/*
