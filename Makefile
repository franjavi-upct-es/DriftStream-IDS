# Makefile
# Human-friendly entry points (PROJECT_STRUCTURE.md §8). Targets for later
# phases already exist and fail loudly until their task is implemented.

UV      ?= uv
RUN     := $(UV) run
PYTEST  := $(RUN) pytest

.DEFAULT_GOAL := help
.PHONY: stream-monitoring help setup lint format typecheck test test-all coverage check e0-sensitivity e3-att \
	data bench e0 e1 e2 e3 e4 stream-up stream-down stream-status stream-smoke \
	stream-e5 stream-e5-memory stream-e6 refs-batch-oracle aggregate analyze-e0 hypotheses sanity figures tables results essay essay-strict wordcount all clean-interim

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
data: ## Download + ETL + validate both datasets (Phase 2)
	$(RUN) driftstream data download --dataset all
	$(RUN) driftstream data etl --dataset cic
	$(RUN) driftstream data etl --dataset kyoto --spark-master 'local[16]'
	$(RUN) driftstream data validate --dataset all

bench: ## Simulator throughput benchmark (T3.12)
	$(RUN) driftstream bench

e0: ## E0: calibrate (seeds 100-104), oracle refs, controls, grid, analysis
	$(RUN) driftstream calibrate experiment=e0_theory --seeds 100-104 -j 16
	$(RUN) driftstream run experiment=e0_refs
	$(RUN) driftstream run experiment=e0_controls
	$(RUN) driftstream run experiment=e0_theory
	$(RUN) driftstream analyze e0

e0-sensitivity: ## E0 sensitivity: ADWIN delta and KS w_test (T4.7)
	$(RUN) driftstream run experiment=e0_sensitivity detector=adwin detector.delta=0.0002,0.002,0.02
	$(RUN) driftstream run experiment=e0_sensitivity detector=ks_scores detector.w_test=500,1000,2000

e1: ## E1 CIC-IDS2017: calibrate, refs, grid, headline seeds, log-normal
	$(RUN) driftstream calibrate experiment=e1_cic_grid --seeds 100-104 -j 16
	$(RUN) driftstream run experiment=e1_refs
	$(RUN) driftstream run experiment=e1_cic_grid
	$(RUN) driftstream run experiment=e1_headline
	$(RUN) driftstream run experiment=e1_lognormal

e2: ## E2 Kyoto 2006+: calibrate, refs, grid, log-normal
	$(RUN) driftstream calibrate experiment=e2_kyoto_grid --seeds 100-104 -j 16
	$(RUN) driftstream run experiment=e2_refs
	$(RUN) driftstream run experiment=e2_kyoto_grid
	$(RUN) driftstream run experiment=e2_lognormal

e3: ## E3 injected drift: calibrate, refs, grid, A-FEAT ablation
	$(RUN) driftstream calibrate experiment=e3_injected --seeds 100-104 -j 16
	$(RUN) driftstream run experiment=e3_refs
	$(RUN) driftstream run experiment=e3_injected
	$(RUN) driftstream run experiment=e3_ablations

refs-batch-oracle: ## Only the batch_oracle references of E0-E3 (within-class, hours)
	$(RUN) driftstream run experiment=e0_refs learner=batch_oracle
	$(RUN) driftstream run experiment=e3_refs learner=batch_oracle
	$(RUN) driftstream run experiment=e1_refs learner=batch_oracle
	$(RUN) driftstream run experiment=e2_refs learner=batch_oracle

e3-att: ## E3 A-ATT ablation (second ETL with attempted flows as attacks)
	$(RUN) driftstream data etl --dataset cic dataset.attempted_policy=attack dataset.processed_dir=data/processed/cicids2017_att
	$(RUN) driftstream run experiment=e3_ablations_att

e4: ## E4 policies, bursts (C x k x D, OD-1 b) and ODU baseline
	$(RUN) driftstream run experiment=e4_policies
	$(RUN) driftstream run experiment=e4_burst
	$(RUN) driftstream run experiment=e4_burst_baseline

# ---------------------------------------------------------------- Phase 5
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

stream-e5: ## E5 parity: CIC and Kyoto slices, triggers 1/5/30 s, Kafka + memory
	$(RUN) driftstream stream run experiment=e5_parity_cic --transport kafka,memory
	$(RUN) driftstream stream run experiment=e5_parity_kyoto --transport kafka,memory

stream-e5-memory: ## E5 deterministic decomposition only (no docker needed)
	$(RUN) driftstream stream run experiment=e5_parity_cic --transport memory
	$(RUN) driftstream stream run experiment=e5_parity_kyoto --transport memory

stream-e6: ## E6 throughput/latency: partitions x trigger x scorer variant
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

results: aggregate analyze-e0 hypotheses sanity figures tables ## Every analysis output from stored runs (Phase 6)

essay: ## Build the draft essay PDF (pending results shown in red)
	$(RUN) driftstream essay build --format pdf

essay-strict: ## Submission build: fails while any result is pending
	$(RUN) driftstream essay build --format pdf --strict

wordcount: ## Essay words per section (target 2,500 +/- 10 %)
	$(RUN) driftstream essay wordcount

all: data test e0 e1 e2 e3 e4 stream-e5 stream-e6 \
	results essay ## Full pipeline

clean-interim: ## Remove temporary ETL outputs
	rm -rf data/interim/*
