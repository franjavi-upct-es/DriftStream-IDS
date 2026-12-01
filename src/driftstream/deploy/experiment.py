# src/driftstream/deploy/experiment.py
"""E5 parity and E6 throughput drivers (T5.8, T5.9; ARCHITECTURE §11.7).

**E5.** For each seed the simulator runs once (with per-flow predictions)
and the stream topology runs once per trigger, on Kafka and/or on the
in-memory bus. Each stream run is evaluated offline and compared with
the simulator (``parity.json``); ``parity_summary.csv`` collects every
comparison. The memory transport isolates the micro-batch part of the
deployment gap (deterministic, zero network latency); the Kafka run adds
real asynchrony on top.

**E6.** The Kafka topology replays as fast as possible for every
combination of scoring-path partitions, trigger and scorer variant;
``perf.json`` holds throughput, end-to-end latency percentiles, maximum
consumer lag and CPU per service; the service with the largest lag is
reported as the bottleneck. ``tab3_stream_perf.md`` is the table.
"""

from __future__ import annotations

import copy
import itertools
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from driftstream.deploy.metrics_sink import read_topic
from driftstream.deploy.parity import compare, evaluate_stream, write_parity
from driftstream.deploy.runtime import StreamOutcome, batch_window, run_memory
from driftstream.deploy.topics import FLOWS_SCORED
from driftstream.simulate.runner import config_hash, run_config

__all__ = [
    "perf_metrics",
    "perf_table",
    "run_parity",
    "run_perf",
    "run_stream",
]


def _with(cfg: Mapping[str, Any], **stream: Any) -> dict[str, Any]:
    out = copy.deepcopy(dict(cfg))
    out["stream"] = {**out.get("stream", {}), **stream}
    return out


def _root(cfg: Mapping[str, Any], seed: int) -> Path:
    st = cfg.get("stream") or {}
    return (
        Path(str(st.get("output_root", "results/stream")))
        / str(cfg["experiment"])
        / config_hash(cfg)
        / f"seed={seed}"
    )


def run_stream(
    cfg: Mapping[str, Any], seed: int, out_dir: Path, transport: str
) -> StreamOutcome:
    """One stream run on ``transport`` (``memory`` or ``kafka``)."""
    st = cfg["stream"]
    out_dir = Path(out_dir)
    if transport == "memory":
        window = batch_window(
            float(st.get("trigger_seconds", 1.0)), st.get("replay_speed", 60)
        )
        outcome = run_memory(cfg, seed, out_dir, window=window)
    elif transport == "kafka":
        from driftstream.deploy.kafka_runtime import run_kafka  # noqa: PLC0415

        outcome = run_kafka(cfg, seed, out_dir)
    else:
        raise ValueError(f"unknown transport {transport!r}")
    (out_dir / "config.yaml").write_text(
        yaml.safe_dump({**dict(cfg), "seed": seed}, sort_keys=True)
    )
    _manifest(cfg, seed, out_dir, transport, outcome)
    (out_dir / "_DONE").write_text("")
    return outcome


def _manifest(
    cfg: Mapping[str, Any],
    seed: int,
    out_dir: Path,
    transport: str,
    outcome: StreamOutcome,
) -> None:
    """Provenance of a stream run (ARCHITECTURE.md §15.3, stream fields)."""
    import hashlib  # noqa: PLC0415
    import platform  # noqa: PLC0415
    import sys  # noqa: PLC0415

    from driftstream.simulate.runner import _git  # noqa: PLC0415

    lock = Path("deploy/docker/IMAGES.lock")
    images = {}
    if lock.is_file():
        for line in lock.read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                name, ref = line.split()
                images[name] = ref
    uv_lock = Path("uv.lock")
    sha, dirty = _git()
    manifest = {
        "run_id": f"{cfg['experiment']}/{config_hash(cfg)}/seed={seed}",
        "config_hash": config_hash(cfg),
        "seed": seed,
        "transport": transport,
        "stream": dict(cfg.get("stream") or {}),
        "git_sha": sha,
        "git_dirty": dirty,
        "uv_lock_sha256": "sha256:"
        + hashlib.sha256(uv_lock.read_bytes()).hexdigest()
        if uv_lock.is_file()
        else None,
        "images": images if transport == "kafka" else {},
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "n_flows": outcome.n_flows,
        "scored": outcome.scored,
        "wall_seconds": outcome.wall_seconds,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True, default=str)
    )


# --------------------------------------------------------------------- E5
def run_parity(
    cfg: Mapping[str, Any],
    *,
    seeds: Sequence[int],
    triggers: Sequence[float],
    transports: Sequence[str] = ("kafka",),
    force: bool = False,
) -> pd.DataFrame:
    """Run E5 and return one row per (seed, transport, trigger).

    Args:
        cfg: Resolved E5 config (dataset slice, stream settings).
        seeds: Run seeds.
        triggers: Micro-batch triggers, wall seconds.
        transports: ``kafka`` and/or ``memory``.
        force: Re-run completed simulator references.
    """
    rows: list[dict[str, Any]] = []
    for seed in seeds:
        root = _root(cfg, seed)
        sim_cfg = copy.deepcopy(dict(cfg))
        sim_cfg["seed"] = seed
        sim_cfg["output_root"] = str(root / "sim")
        sim_cfg["evaluation"] = {
            **sim_cfg["evaluation"],
            "save_predictions": True,
        }
        sim_dir = run_config(sim_cfg, force=force).run_dir
        for transport, trig in itertools.product(transports, triggers):
            run_cfg = _with(cfg, trigger_seconds=float(trig))
            run_cfg["seed"] = seed
            out = root / transport / f"trigger={float(trig):g}s"
            outcome = run_stream(run_cfg, seed, out, transport)
            frames = evaluate_stream(run_cfg, seed, out)
            parity = compare(frames, sim_dir)
            st = run_cfg["stream"]
            parity.update(
                seed=seed,
                transport=transport,
                trigger_seconds=float(trig),
                replay_speed=st.get("replay_speed"),
                window_seconds=batch_window(
                    float(trig), st.get("replay_speed")
                ),
                scorer=st.get("scorer") if transport == "kafka" else "python",
                stream_wall_seconds=outcome.wall_seconds,
                run_dir=str(out),
                sim_dir=str(sim_dir),
            )
            write_parity(out / "parity.json", parity)
            rows.append(parity)
    frame = pd.DataFrame(rows)
    _write_summary(cfg, frame, "parity_summary.csv")
    return frame


def _write_summary(
    cfg: Mapping[str, Any], frame: pd.DataFrame, name: str
) -> None:
    st = cfg.get("stream") or {}
    root = Path(str(st.get("output_root", "results/stream"))) / str(
        cfg["experiment"]
    )
    root.mkdir(parents=True, exist_ok=True)
    flat = frame.copy()
    for col in flat.columns:
        if flat[col].map(lambda v: isinstance(v, list | dict)).any():
            flat[col] = flat[col].map(json.dumps)
    flat.to_csv(root / name, index=False)


# --------------------------------------------------------------------- E6
def perf_metrics(run_dir: Path) -> dict[str, Any]:
    """Throughput, latency, lag and CPU of one Kafka run."""
    run_dir = Path(run_dir)
    stats = json.loads((run_dir / "stream_stats.json").read_text())
    scored = read_topic(run_dir, FLOWS_SCORED)
    out: dict[str, Any] = {
        "n_flows": len(scored),
        "wall_seconds": float(stats.get("wall_seconds", np.nan)),
    }
    out["throughput_flows_per_s"] = (
        out["n_flows"] / out["wall_seconds"] if out["wall_seconds"] else np.nan
    )
    if not scored.empty:
        score_lat = scored["scored_wall_ms"] - scored["emitted_wall_ms"]
        e2e = scored["sink_wall_ms"] - scored["emitted_wall_ms"]
        for q in (50, 95, 99):
            out[f"score_latency_p{q}_ms"] = float(np.percentile(score_lat, q))
            out[f"e2e_latency_p{q}_ms"] = float(np.percentile(e2e, q))
    samples_path = run_dir / "perf_samples.parquet"
    if samples_path.is_file():
        samples = pd.read_parquet(samples_path)
        lags = {
            c[4:]: float(samples[c].max())
            for c in samples.columns
            if c.startswith("lag_")
        }
        cpu = {
            c[4:]: float(samples[c].mean())
            for c in samples.columns
            if c.startswith("cpu_")
        }
        rss = {
            c[7:]: float(samples[c].max())
            for c in samples.columns
            if c.startswith("rss_mb_")
        }
        out.update(max_lag=lags, mean_cpu_percent=cpu, max_rss_mb=rss)
        out["bottleneck"] = max(lags, key=lambda k: lags[k]) if lags else None
    return out


def run_perf(
    cfg: Mapping[str, Any],
    *,
    seed: int,
    partitions: Sequence[int],
    triggers: Sequence[float],
    variants: Sequence[str],
) -> pd.DataFrame:
    """Run E6 and return one row per configuration."""
    rows: list[dict[str, Any]] = []
    root = _root(cfg, seed)
    for parts, trig, variant in itertools.product(
        partitions, triggers, variants
    ):
        run_cfg = _with(
            cfg,
            partitions=int(parts),
            trigger_seconds=float(trig),
            scorer_variant=str(variant),
        )
        out = root / f"p={parts}" / f"trigger={float(trig):g}s" / str(variant)
        run_stream(run_cfg, seed, out, "kafka")
        perf = perf_metrics(out)
        perf.update(
            partitions=int(parts),
            trigger_seconds=float(trig),
            scorer_variant=str(variant),
            run_dir=str(out),
        )
        (out / "perf.json").write_text(
            json.dumps(perf, indent=2, sort_keys=True, default=str)
        )
        rows.append(perf)
    frame = pd.DataFrame(rows)
    _write_summary(cfg, frame, "perf_summary.csv")
    return frame


def perf_table(frame: pd.DataFrame) -> str:
    """``tab3_stream_perf.md``: one row per E6 configuration."""
    head = (
        "| Partitions | Trigger (s) | Scorer | Flows/s | "
        "Score p50 / p95 / p99 (ms) | E2E p95 (ms) | Bottleneck |\n"
        "|---:|---:|---|---:|---|---:|---|\n"
    )
    lines = []
    for _, r in frame.iterrows():
        lines.append(
            f"| {int(r['partitions'])} | {r['trigger_seconds']:g} | "
            f"{r['scorer_variant']} | {r['throughput_flows_per_s']:.0f} | "
            f"{r.get('score_latency_p50_ms', np.nan):.0f} / "
            f"{r.get('score_latency_p95_ms', np.nan):.0f} / "
            f"{r.get('score_latency_p99_ms', np.nan):.0f} | "
            f"{r.get('e2e_latency_p95_ms', np.nan):.0f} | "
            f"{r.get('bottleneck') or '—'} |"
        )
    return (
        "<!-- results/tables/tab3_stream_perf.md -->\n"
        "Table 3. Stream testbed throughput and latency (E6).\n\n"
        + head
        + "\n".join(lines)
        + "\n"
    )
