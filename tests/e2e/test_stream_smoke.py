# tests/e2e/test_stream_smoke.py
"""End-to-end smoke test on the running stack (T5.7, marker ``stream``).

Needs ``make stream-up`` (Kafka on 127.0.0.1:9092); skipped otherwise.
1,000 flows go through the whole topology: replayer → Kafka → scorer
(Python, then Spark Structured Streaming) → selector → oracle → policy →
updater → champion store → scorer, with every topic sunk to Parquet.
Checks: every flow scored once, the same labels spent as the simulator,
the offline evaluation pairs the same flows, and ``parity.json`` exists.
Run with ``make stream-smoke``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from driftstream.cli import _compose
from driftstream.deploy.experiment import run_stream
from driftstream.deploy.metrics_sink import read_topic
from driftstream.deploy.parity import compare, evaluate_stream, write_parity
from driftstream.simulate.runner import run_config

pytestmark = [pytest.mark.stream, pytest.mark.slow]

CONFIGS = Path(__file__).resolve().parents[2] / "configs"


def _broker_up(bootstrap: str) -> bool:
    try:
        from driftstream.deploy.kafka_io import wait_for_broker  # noqa: PLC0415

        wait_for_broker(bootstrap, timeout=5)
    except Exception:
        return False
    return True


@pytest.fixture(scope="module")
def cfg() -> dict[str, object]:
    out = _compose(
        CONFIGS,
        "config",
        [
            "dataset=synth_gaussian",
            "dataset.n_samples=3000",
            "dataset.n_warm=2000",
            "dataset.t0_index=2400",
            "learner=batch",
            "detector=adwin",
            "oracle.budget=0.1",
            "oracle.delay.mean_seconds=5",
            "evaluation.window=200",
            "evaluation.sample_every=50",
            "evaluation.save_predictions=true",
            "stream.replay_speed=100",
            "stream.drain_seconds=2",
            "stream.registry=file",
        ],
    )
    st = out["stream"]
    assert isinstance(st, dict)
    if not _broker_up(str(st["bootstrap_servers"])):
        pytest.skip("Kafka is not running (make stream-up)")
    return out


@pytest.fixture(scope="module")
def sim_dir(
    cfg: dict[str, object], tmp_path_factory: pytest.TempPathFactory
) -> Path:
    sim = dict(cfg, output_root=str(tmp_path_factory.mktemp("sim")))
    return run_config(sim).run_dir


@pytest.mark.parametrize("scorer", ["python", "spark"])
def test_thousand_flows_end_to_end(
    cfg: dict[str, object], sim_dir: Path, scorer: str, tmp_path: Path
) -> None:
    if scorer == "spark":
        pytest.importorskip("pyspark")
        if shutil.which("java") is None:
            pytest.skip("Spark local mode needs a Java runtime")
    st = dict(cfg["stream"], scorer=scorer)  # type: ignore[call-overload]
    run_cfg = dict(cfg, stream=st)
    out = run_stream(run_cfg, 0, tmp_path / scorer, "kafka")
    assert out.n_flows == 1000
    assert out.scored == 1000
    scored = read_topic(out.run_dir, "flows.scored")
    assert scored["flow_id"].is_unique
    stats = json.loads((out.run_dir / "stream_stats.json").read_text())
    summary = json.loads((sim_dir / "summary.json").read_text())
    assert stats["selector"]["labels_spent"] == summary["labels_spent"]
    assert stats["label-oracle"]["unknown_requests"] == 0
    frames = evaluate_stream(run_cfg, 0, out.run_dir)
    parity = compare(frames, sim_dir)
    write_parity(out.run_dir / "parity.json", parity)
    assert parity["flows_compared"] == 1000
    assert parity["pred_disagreement"] < 0.2
