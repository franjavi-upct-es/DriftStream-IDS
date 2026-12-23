# src/driftstream/cli.py
"""Command-line interface for DriftStream-IDS (PROJECT_STRUCTURE.md §6).

Every command exists from Phase 0 so the interface is stable. Commands
that are not implemented yet exit with :data:`EXIT_NOT_IMPLEMENTED` and
name the ROADMAP task that will implement them, so a missing feature is
never mistaken for a silent success.
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from rich.console import Console

from driftstream import __version__

#: Exit code returned by commands that are planned but not implemented.
EXIT_NOT_IMPLEMENTED = 3

_err = Console(stderr=True)

app = typer.Typer(
    name="driftstream",
    help="Verification latency and labelling budgets in streaming NIDS.",
    no_args_is_help=True,
    add_completion=False,
)
data_app = typer.Typer(
    help="Download, ETL and validation of the datasets.",
    no_args_is_help=True,
)
theory_app = typer.Typer(
    help="Analytic predictions (ARCHITECTURE.md §4).",
    no_args_is_help=True,
)
analyze_app = typer.Typer(
    help="Aggregation, hypothesis tests, figures and tables.",
    no_args_is_help=True,
)
stream_app = typer.Typer(
    help="Kafka-Spark stream mode (docker compose lifecycle and runs).",
    no_args_is_help=True,
)
essay_app = typer.Typer(
    help="Essay build.",
    no_args_is_help=True,
)

app.add_typer(data_app, name="data")
app.add_typer(theory_app, name="theory")
app.add_typer(analyze_app, name="analyze")
app.add_typer(stream_app, name="stream")
app.add_typer(essay_app, name="essay")


class DatasetChoice(StrEnum):
    """Datasets accepted by the data commands."""

    CIC = "cic"
    KYOTO = "kyoto"
    ALL = "all"


class EssayFormat(StrEnum):
    """Output formats of the essay build."""

    PDF = "pdf"
    DOCX = "docx"


def _not_implemented(command: str, task: str) -> NoReturn:
    """Report a planned command and exit with a dedicated code.

    Args:
        command: Name of the command as typed by the user.
        task: ROADMAP task ID that will implement the command.

    Raises:
        typer.Exit: Always, with code :data:`EXIT_NOT_IMPLEMENTED`.
    """
    _err.print(
        f"[yellow]`driftstream {command}` is not implemented yet[/yellow] "
        f"(planned in ROADMAP task {task})."
    )
    raise typer.Exit(code=EXIT_NOT_IMPLEMENTED)


# --------------------------------------------------------------------------
# Top-level commands
# --------------------------------------------------------------------------
@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo(__version__)


def _compose(
    config_dir: Path,
    config_name: str,
    overrides: list[str],
    *,
    hydra: bool = False,
) -> dict[str, object]:
    """Compose a config with the Hydra compose API as a plain dict."""
    from hydra import compose, initialize_config_dir  # noqa: PLC0415
    from omegaconf import OmegaConf  # noqa: PLC0415

    with initialize_config_dir(
        config_dir=str(config_dir.resolve()), version_base="1.3"
    ):
        cfg = compose(
            config_name=config_name,
            overrides=overrides,
            return_hydra_config=hydra,
        )
    plain = OmegaConf.to_container(cfg, resolve=not hydra)
    assert isinstance(plain, dict)
    return {str(k): v for k, v in plain.items()}


def _is_sweep(override: str) -> bool:
    _, _, value = override.partition("=")
    return "," in value or value.strip().startswith("range(")


def _parse_value(text: str) -> object:
    """Parse a plain override value (``0.01``, ``null``, ``abc``) as YAML."""
    import yaml  # noqa: PLC0415

    return yaml.safe_load(text) if text.strip() else ""


def _sweep_configs(
    overrides: list[str], config_dir: Path, config_name: str
) -> tuple[list[dict[str, object]], int, int]:
    """Expand an experiment sweep into resolved configs.

    Hydra composes once per distinct combination of *config group*
    choices (``dataset=``, ``detector=``, ...); value overrides
    (``oracle.budget=0.05``, ``seed=3``) are then applied with OmegaConf,
    after checking that each key exists (as Hydra would). This keeps the
    8,640-cell E0 expansion to seconds instead of re-initialising Hydra for
    every cell.

    Returns:
        The valid configs, the number of dropped invalid cells, and the
        ``hydra.launcher.n_jobs`` of the experiment (1 if unset).
    """
    from hydra import compose, initialize_config_dir  # noqa: PLC0415
    from omegaconf import OmegaConf  # noqa: PLC0415

    from driftstream.core.errors import ConfigError  # noqa: PLC0415
    from driftstream.simulate.builder import pairing_error  # noqa: PLC0415
    from driftstream.simulate.runner import expand_sweep  # noqa: PLC0415

    groups = {p.name for p in config_dir.iterdir() if p.is_dir()}

    def is_group(override: str) -> bool:
        key = override.split("=", 1)[0].lstrip("+~")
        return key in groups or key.startswith("hydra/")

    fixed = [o for o in overrides if not _is_sweep(o)]
    user_sweep = dict(o.split("=", 1) for o in overrides if _is_sweep(o))
    missing = object()
    cfgs: list[dict[str, object]] = []
    dropped = 0
    with initialize_config_dir(
        config_dir=str(config_dir.resolve()), version_base="1.3"
    ):
        base = compose(config_name, overrides=fixed, return_hydra_config=True)
        params = dict(OmegaConf.select(base, "hydra.sweeper.params") or {})
        # A single-valued override on the command line fixes that factor:
        # it must not be re-expanded by the experiment's sweep.
        for ovr in fixed:
            params.pop(ovr.split("=", 1)[0].lstrip("+~"), None)
        params.update(user_sweep)
        n_jobs = int(OmegaConf.select(base, "hydra.launcher.n_jobs") or 1)
        cache: dict[tuple[str, ...], Any] = {}
        for combo in expand_sweep(params):
            group_ovr = tuple(o for o in combo if is_group(o))
            if group_ovr not in cache:
                cache[group_ovr] = compose(
                    config_name, overrides=[*fixed, *group_ovr]
                )
            cfg = copy.deepcopy(cache[group_ovr])
            for ovr in combo:
                if is_group(ovr):
                    continue
                key, _, raw = ovr.partition("=")
                if OmegaConf.select(cfg, key, default=missing) is missing:
                    raise ConfigError(
                        f"sweep key {key!r} is not in the config"
                    )
                OmegaConf.update(cfg, key, _parse_value(raw), merge=False)
            plain = OmegaConf.to_container(cfg, resolve=True)
            assert isinstance(plain, dict)
            out = {str(k): v for k, v in plain.items() if k != "hydra"}
            if pairing_error(out) is None:
                cfgs.append(out)
            else:
                dropped += 1
    return cfgs, dropped, n_jobs


@app.command()
def run(
    overrides: Annotated[
        list[str] | None,
        typer.Argument(help="Hydra overrides, e.g. experiment=e1_cic_grid."),
    ] = None,
    jobs: Annotated[
        int | None,
        typer.Option(
            "--jobs", "-j", help="Worker processes (default: config)."
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option(help="Re-run cells that already completed.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option(help="Only print how many cells would run.")
    ] = False,
    config_dir: Annotated[
        Path, typer.Option(help="Hydra config directory.")
    ] = Path("configs"),
    config_name: Annotated[
        str, typer.Option(help="Hydra config name.")
    ] = "config",
) -> None:
    """Run one config, or a sweep through experiment=... or a,b lists.

    Sweep values come from the experiment's ``hydra.sweeper.params`` plus
    any override whose value is a comma list or ``range(a,b)``. Invalid
    policy/detector cells are dropped; completed cells are skipped.
    """
    from driftstream.simulate.runner import (  # noqa: PLC0415
        run_many,
        summary_line,
    )

    cfgs, dropped, cfg_jobs = _sweep_configs(
        overrides or [], config_dir, config_name
    )
    n_jobs = jobs if jobs is not None else (cfg_jobs if len(cfgs) > 1 else 1)
    _err.print(
        f"{len(cfgs)} cell(s) to run, {dropped} invalid cell(s) dropped, "
        f"n_jobs={n_jobs}"
    )
    if dry_run or not cfgs:
        return
    results = run_many(cfgs, n_jobs=n_jobs, force=force)
    failed = [(d, e) for status, d, e in results if status == "failed"]
    for run_dir, error in failed:
        _err.print(f"[red]failed[/red] {run_dir}: {error}")
    typer.echo(summary_line(results))
    if failed:
        raise typer.Exit(code=1)


@app.command()
def bench(
    overrides: Annotated[
        list[str] | None,
        typer.Argument(help="Hydra overrides of the benchmarked config."),
    ] = None,
    n_samples: Annotated[
        int, typer.Option(help="Synthetic samples (warm-up included).")
    ] = 120_000,
    max_flows: Annotated[
        int | None,
        typer.Option(help="Stop after this many stream flows (real data)."),
    ] = None,
    config_dir: Annotated[
        Path, typer.Option(help="Hydra config directory.")
    ] = Path("configs"),
    out: Annotated[
        Path | None, typer.Option(help="Also write the JSON to this file.")
    ] = None,
) -> None:
    """Measure simulator throughput in flows per second (ROADMAP T3.12).

    Runs the main components on the synthetic Gaussian stream, or on a
    processed dataset when an override selects one (``dataset=cicids2017``),
    without writing a run directory, and prints flows/s per combination.
    """
    import itertools  # noqa: PLC0415

    from driftstream.simulate.builder import build  # noqa: PLC0415

    combos = [
        ("arf+adwin+ods", ["learner=arf", "detector=adwin"]),
        ("arf+ks+odu", ["learner=arf", "detector=ks_scores"]),
        ("arf+none+continuous", ["learner=arf", "detector=none"]),
        ("batch+none+periodic", ["learner=batch", "detector=none"]),
    ]
    user = overrides or []
    real = any(
        o.startswith("dataset=") and not o.startswith("dataset=synth")
        for o in user
    )
    n_warm = min(20_000, n_samples // 6)
    synthetic = [
        "dataset=synth_gaussian",
        f"dataset.n_samples={n_samples}",
        f"dataset.n_warm={n_warm}",
        f"dataset.t0_index={(n_samples + n_warm) // 2}",
    ]
    base = [*([] if real else synthetic), *user]
    rows: dict[str, dict[str, float]] = {}
    for name, extra in combos:
        cfg = _compose(config_dir, "config", [*base, *extra])
        built = build(cfg, int(cfg["seed"]))  # type: ignore[call-overload]
        flows = itertools.islice(built.stream.flows, max_flows)
        res = built.engine.run(flows)
        rows[name] = {
            "flows": float(res.n_flows),
            "seconds": round(res.wall_seconds, 3),
            "flows_per_second": round(res.flows_per_second, 1),
        }
        _err.print(f"{name}: {rows[name]['flows_per_second']:.0f} flows/s")
    text = json.dumps(rows, indent=2)
    typer.echo(text)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")


def _parse_seeds(text: str) -> list[int]:
    """``"100-104"`` or ``"100,101"`` → a list of seeds."""
    out: list[int] = []
    for part in text.split(","):
        a, _, b = part.strip().partition("-")
        out.extend(range(int(a), int(b) + 1) if b else [int(a)])
    return out


def _calibrate_one(
    cfg: dict[str, object], seed: int
) -> list[dict[str, object]]:
    from driftstream.simulate.calibration import calibrate  # noqa: PLC0415

    return [r.to_dict() for r in calibrate(cfg, seed)]


@app.command("calibrate")
def calibrate_cmd(
    overrides: Annotated[
        list[str] | None,
        typer.Argument(help="Hydra overrides, e.g. experiment=e0_theory."),
    ] = None,
    seeds: Annotated[
        str, typer.Option(help="Calibration seeds (pre-registration §4.3).")
    ] = "100-104",
    out: Annotated[
        Path | None,
        typer.Option(
            help="Output JSON (default results/calibration/<exp>.json)."
        ),
    ] = None,
    jobs: Annotated[int, typer.Option("--jobs", "-j")] = 1,
    config_dir: Annotated[Path, typer.Option()] = Path("configs"),
) -> None:
    """Measure eps0, eps1, KS distance and m_a on held-out seeds (T4.1).

    One calibration per distinct (dataset, Δε, features, learner) cell of
    the experiment's sweep; delay, budget, selector, detector and policy
    do not affect it.
    """
    from driftstream.evaluation.calibration import cell_key  # noqa: PLC0415

    cfgs, _, _ = _sweep_configs(overrides or [], config_dir, "config")
    cells: dict[str, dict[str, object]] = {}
    for cfg in cfgs:
        key = json.dumps(cell_key(cfg), sort_keys=True)
        cells.setdefault(key, cfg)
    seed_list = _parse_seeds(seeds)
    tasks = [(k, c, s) for k, c in cells.items() for s in seed_list]
    _err.print(f"{len(cells)} cell(s) x {len(seed_list)} seed(s)")
    if jobs == 1:
        results = [_calibrate_one(c, s) for _, c, s in tasks]
    else:
        from joblib import Parallel, delayed  # noqa: PLC0415

        results = Parallel(n_jobs=jobs)(
            delayed(_calibrate_one)(c, s) for _, c, s in tasks
        )
    by_cell: dict[str, list[dict[str, object]]] = {k: [] for k in cells}
    for (k, _, _), recs in zip(tasks, results, strict=True):
        by_cell[k].extend(recs)
    exp = str(next(iter(cells.values()))["experiment"]) if cells else "adhoc"
    from driftstream.simulate.calibration import (  # noqa: PLC0415
        PROCEDURE_VERSION,
    )

    payload = {
        "experiment": exp,
        "procedure_version": PROCEDURE_VERSION,
        "seeds": seed_list,
        "cells": [
            {"key": json.loads(k), "records": v} for k, v in by_cell.items()
        ],
    }
    path = out or Path("results/calibration") / f"{exp}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, allow_nan=True) + "\n")
    typer.echo(str(path))


# --------------------------------------------------------------------------
# data
# --------------------------------------------------------------------------
_DATASET_CONFIG = {
    DatasetChoice.CIC: "cicids2017",
    DatasetChoice.KYOTO: "kyoto2006",
}


def _selected(dataset: DatasetChoice) -> list[DatasetChoice]:
    if dataset is DatasetChoice.ALL:
        return [DatasetChoice.CIC, DatasetChoice.KYOTO]
    return [dataset]


def _dataset_cfg(
    dataset: DatasetChoice, config_dir: Path, overrides: list[str] | None
) -> dict[str, object]:
    """Compose the Hydra config and return the ``dataset`` node."""
    from hydra import compose, initialize_config_dir  # noqa: PLC0415
    from omegaconf import OmegaConf  # noqa: PLC0415

    name = _DATASET_CONFIG[dataset]
    with initialize_config_dir(
        config_dir=str(config_dir.resolve()), version_base="1.3"
    ):
        cfg = compose(
            config_name="config",
            overrides=[f"dataset={name}", *(overrides or [])],
        )
    node = OmegaConf.to_container(cfg.dataset, resolve=True)
    assert isinstance(node, dict)
    return {str(k): v for k, v in node.items()}


ConfigDir = Annotated[Path, typer.Option(help="Hydra config directory.")]
DataRoot = Annotated[Path, typer.Option(help="The data/ directory.")]
Overrides = Annotated[
    list[str] | None,
    typer.Argument(
        help="Hydra overrides, e.g. dataset.window.end=2007-03-31."
    ),
]


@data_app.command("download")
def data_download(
    dataset: Annotated[
        DatasetChoice, typer.Option(help="Dataset to download.")
    ] = DatasetChoice.ALL,
    strict: Annotated[
        bool, typer.Option(help="Refuse files without a recorded checksum.")
    ] = False,
    extract: Annotated[bool, typer.Option(help="Unzip archives.")] = True,
    data_root: DataRoot = Path("data"),
    config_dir: ConfigDir = Path("configs"),
    overrides: Overrides = None,
) -> None:
    """Download raw data and verify it against data/CHECKSUMS.raw.

    The first download of a file records its SHA-256 (trust on first use;
    commit data/CHECKSUMS.raw afterwards); later downloads must match.
    """
    from driftstream.data.download import (  # noqa: PLC0415
        Checksums,
        cic_files,
        kyoto_files,
        sync,
    )

    sums = Checksums(data_root / "CHECKSUMS.raw")
    for ds in _selected(dataset):
        cfg = _dataset_cfg(ds, config_dir, overrides)
        if ds is DatasetChoice.CIC:
            files = cic_files()
        else:
            window = cfg["window"]
            assert isinstance(window, dict)
            files = kyoto_files(str(window["start"]), str(window["end"]))
        for res in sync(
            files, data_root, sums, strict=strict, extract=extract
        ):
            got = "downloaded" if res.downloaded else "present"
            typer.echo(
                f"{res.file.target}: {got}, checksum {res.status}, "
                f"{res.extracted} files extracted"
            )


@data_app.command("etl")
def data_etl(
    dataset: Annotated[
        DatasetChoice, typer.Option(help="Dataset to process.")
    ],
    spark_master: Annotated[
        str, typer.Option(help="Spark master URL (Kyoto ETL only).")
    ] = "local[*]",
    config_dir: ConfigDir = Path("configs"),
    overrides: Overrides = None,
) -> None:
    """Run the raw-to-processed ETL for one dataset."""
    from driftstream.data.splits import WarmupSpec  # noqa: PLC0415

    for ds in _selected(dataset):
        cfg = _dataset_cfg(ds, config_dir, overrides)
        warmup = WarmupSpec.from_config(cfg["warmup"])  # type: ignore[arg-type]
        raw, out = Path(str(cfg["raw_dir"])), Path(str(cfg["processed_dir"]))
        if ds is DatasetChoice.CIC:
            from driftstream.etl.cicids2017 import run_cic_etl  # noqa: PLC0415

            report: object = run_cic_etl(
                raw,
                out,
                warmup=warmup,
                attempted_policy=cfg["attempted_policy"],  # type: ignore[arg-type]
                dedup=bool(cfg["dedup"]),
                min_family_flows=int(cfg["min_family_flows"]),  # type: ignore[call-overload]
            )
        else:
            from driftstream.etl.spark_kyoto_etl import (  # noqa: PLC0415
                run_kyoto_etl,
            )

            window = cfg["window"]
            assert isinstance(window, dict)
            report = run_kyoto_etl(
                raw,
                out,
                start=str(window["start"]),
                end=str(window["end"]),
                warmup=warmup,
                target_sessions=int(cfg["target_sessions"]),  # type: ignore[call-overload]
                sample_seed=int(cfg["sample_seed"]),  # type: ignore[call-overload]
                source_tz=str(cfg["source_tz"]),
                master=spark_master,
            )
        rows = getattr(report, "rows_written", "?")
        typer.echo(f"{cfg['name']}: {rows} rows written to {out}")


@data_app.command("validate")
def data_validate(
    dataset: Annotated[
        DatasetChoice, typer.Option(help="Dataset to validate.")
    ],
    config_dir: ConfigDir = Path("configs"),
    overrides: Overrides = None,
) -> None:
    """Run the post-ETL checks; exit with code 1 if any fails."""
    from driftstream.data.splits import WarmupSpec  # noqa: PLC0415
    from driftstream.etl.validate import validate_dataset  # noqa: PLC0415

    failed = False
    for ds in _selected(dataset):
        cfg = _dataset_cfg(ds, config_dir, overrides)
        report = validate_dataset(
            str(cfg["name"]),
            Path(str(cfg["processed_dir"])),
            warmup=WarmupSpec.from_config(cfg["warmup"]),  # type: ignore[arg-type]
        )
        typer.echo(
            f"{report.dataset}: {report.n_rows} rows, "
            f"{len(report.passed)} checks passed, "
            f"{len(report.failures)} failed"
        )
        for name, msg in report.failures.items():
            _err.print(f"  [red]FAIL[/red] {name}: {msg}")
        failed = failed or not report.ok
    if failed:
        raise typer.Exit(code=1)


# --------------------------------------------------------------------------
# theory
# --------------------------------------------------------------------------
def _json_safe(value: object) -> object:
    """Replace non-finite floats by ``None`` (never happens / censored)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    return value


@theory_app.command("predict")
def theory_predict(
    rate: Annotated[float, typer.Option(help="Arrival rate, flows/s.")],
    eps0: Annotated[float, typer.Option(help="Pre-drift error rate.")],
    eps1: Annotated[float, typer.Option(help="Post-drift error rate.")],
    m_a: Annotated[
        float,
        typer.Option("--m-a", help="Post-drift labels the learner needs."),
    ],
    n_pre_flows: Annotated[
        int, typer.Option(help="Flows seen by the detector before the drift.")
    ],
    overrides: Annotated[
        list[str] | None,
        typer.Argument(help="Hydra overrides, e.g. oracle.budget=0.05."),
    ] = None,
    ks_distance: Annotated[
        float | None,
        typer.Option(help="KS distance between pre/post score CDFs."),
    ] = None,
    n_flows: Annotated[
        int, typer.Option(help="Flows in the streaming phase.")
    ] = 1,
    config_dir: Annotated[
        Path, typer.Option(help="Hydra config directory.")
    ] = Path("configs"),
    config_name: Annotated[
        str, typer.Option(help="Hydra config name.")
    ] = "config",
    out: Annotated[
        Path | None, typer.Option(help="Also write the JSON to this file.")
    ] = None,
) -> None:
    """Print the analytic predictions (seconds after onset) as JSON.

    Design factors (D, B, rho, C, detector and policy parameters) come from
    the Hydra config; measured stream quantities come from the options.
    ``null`` means the event never happens under the model.
    """
    from hydra import compose, initialize_config_dir  # noqa: PLC0415
    from omegaconf import OmegaConf  # noqa: PLC0415

    from driftstream.theory.bounds import predict  # noqa: PLC0415
    from driftstream.theory.from_config import (  # noqa: PLC0415
        StreamQuantities,
        inputs_from_config,
    )

    with initialize_config_dir(
        config_dir=str(config_dir.resolve()), version_base="1.3"
    ):
        cfg = compose(config_name=config_name, overrides=overrides or [])
    plain = OmegaConf.to_container(cfg, resolve=True)
    assert isinstance(plain, dict)
    cfg_map = {str(k): v for k, v in plain.items()}
    stream = StreamQuantities(
        rate=rate,
        eps0=eps0,
        eps1=eps1,
        m_a=m_a,
        n_pre_flows=n_pre_flows,
        ks_distance=ks_distance,
        n_flows=n_flows,
    )
    inputs = inputs_from_config(cfg_map, stream)
    payload = {
        "inputs": _json_safe(asdict(inputs)),
        "prediction": _json_safe(predict(inputs).to_dict()),
    }
    text = json.dumps(payload, indent=2)
    typer.echo(text)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# analyze
# --------------------------------------------------------------------------
_FAMILIES = Path("configs/analysis/families.yaml")


@analyze_app.command("aggregate")
def analyze_aggregate(
    family: Annotated[
        list[str] | None,
        typer.Option(help="Family(ies) of the mapping (default: all)."),
    ] = None,
    experiment: Annotated[
        list[str] | None,
        typer.Option(help="Also write <exp>_summary.parquet for these."),
    ] = None,
    families_file: Annotated[Path, typer.Option()] = _FAMILIES,
    runs_root: Annotated[Path, typer.Option()] = Path("results/runs"),
    stream_root: Annotated[Path, typer.Option()] = Path("results/stream"),
    out_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
) -> None:
    """Aggregate runs per family: runs, per-onset outcomes, series (T6.1).

    Writes ``<out_dir>/<family>/{runs,onsets,series}.parquet`` for every
    family of ``configs/analysis/families.yaml`` that has completed runs,
    and ``<out_dir>/stream/{e5_parity,e6_perf}.parquet`` from the stream
    summaries.
    """
    from driftstream.analysis.aggregate import (  # noqa: PLC0415
        aggregate_stream,
        load_runs,
    )
    from driftstream.analysis.outcomes import (  # noqa: PLC0415
        aggregate_family,
        iter_families,
        load_families,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    for exp in experiment or []:
        frame = load_runs(runs_root, [exp])
        path = out_dir / f"{exp}_summary.parquet"
        frame.to_parquet(path, index=False)
        typer.echo(f"{path}: {len(frame)} run(s)")
    fams = load_families(families_file)
    for fam in iter_families(fams, family):
        counts = aggregate_family(runs_root, fam, out_dir)
        typer.echo(f"{fam.name}: {counts}")
    typer.echo(f"stream: {aggregate_stream(stream_root, out_dir)}")


@analyze_app.command("e0")
def analyze_e0(
    runs_root: Annotated[Path, typer.Option()] = Path("results/runs"),
    calibration: Annotated[Path, typer.Option()] = Path(
        "results/calibration/e0_theory.json"
    ),
    out_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
) -> None:
    """Theory vs. simulation on E0 and the E0 parts of H1-H4 (T4.1)."""
    from driftstream.analysis.aggregate import load_runs  # noqa: PLC0415
    from driftstream.analysis.e0 import e0_frame, e0_report  # noqa: PLC0415

    frame = e0_frame(runs_root, calibration)
    controls = load_runs(runs_root, ["e0_controls"])
    report = e0_report(frame, controls)
    out_dir.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out_dir / "e0_runs.parquet", index=False)
    text = json.dumps(report, indent=2, default=float)
    (out_dir / "e0_report.json").write_text(text + "\n")
    typer.echo(text)


@analyze_app.command("hypotheses")
def analyze_hypotheses(
    agg_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
) -> None:
    """Apply the pre-registered H1-H4 rules and the H5 summary (T6.2)."""
    from driftstream.analysis.hypotheses import decide  # noqa: PLC0415

    report = decide(agg_dir)
    path = agg_dir / "hypotheses.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    typer.echo(json.dumps(report["summary"], indent=2))
    typer.echo(f"written: {path}")


@analyze_app.command("prereg-v2")
def analyze_prereg_v2(
    agg_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
) -> None:
    """Apply the preregistration_v2.md rules (H6, H7) and the H8 tables."""
    import pandas as pd  # noqa: PLC0415

    from driftstream.analysis import prereg_v2  # noqa: PLC0415
    from driftstream.analysis.hypotheses import load_family  # noqa: PLC0415

    e7_runs, e7_on = load_family(agg_dir, "E7")
    e8_runs, _ = load_family(agg_dir, "E8")
    e1 = [load_family(agg_dir, f)[1] for f in ("E1", "E1_lognormal")]
    _, e3_on = load_family(agg_dir, "E3")
    report = {
        "H6": prereg_v2.h6(e7_runs, e7_on),
        "H7": prereg_v2.h7(e8_runs),
        "H8": prereg_v2.h8(pd.concat(e1, ignore_index=True), e3_on),
    }
    report["summary"] = {k: v["decision"] for k, v in report.items()}
    path = agg_dir / "hypotheses_v2.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    typer.echo(json.dumps(report["summary"], indent=2))
    typer.echo(f"written: {path}")


@analyze_app.command("sanity")
def analyze_sanity(
    agg_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
    families_file: Annotated[Path, typer.Option()] = _FAMILIES,
    tol_regret: Annotated[float, typer.Option()] = 1.0,
    max_share_worse: Annotated[
        float,
        typer.Option(help="Largest share of runs allowed to lose to static."),
    ] = 0.05,
) -> None:
    """Sanity review of the aggregated results (T6.5)."""
    from driftstream.analysis.outcomes import load_families  # noqa: PLC0415
    from driftstream.analysis.sanity import sanity_report  # noqa: PLC0415

    report = sanity_report(
        agg_dir,
        load_families(families_file),
        tol_regret=tol_regret,
        max_share_worse=max_share_worse,
    )
    path = agg_dir / "sanity.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    typer.echo(f"all_ok: {report['all_ok']}  ({path})")


@analyze_app.command("figures")
def analyze_figures(
    agg_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
    out_dir: Annotated[Path, typer.Option()] = Path("results/figures"),
    only: Annotated[
        list[str] | None, typer.Option(help="fig1 ... fig5 (default: all).")
    ] = None,
) -> None:
    """Regenerate the essay figures (T6.3)."""
    from driftstream.analysis.figures import make_figures  # noqa: PLC0415

    for name, res in make_figures(agg_dir, out_dir, only).items():
        typer.echo(f"{name}: {res}")


@analyze_app.command("tables")
def analyze_tables(
    agg_dir: Annotated[Path, typer.Option()] = Path("results/aggregated"),
    out_dir: Annotated[Path, typer.Option()] = Path("results/tables"),
    sota: Annotated[Path, typer.Option()] = Path(
        "docs/sources/sota_table.yaml"
    ),
) -> None:
    """Regenerate the essay tables (T6.4)."""
    from driftstream.analysis.tables import make_tables  # noqa: PLC0415

    for name, res in make_tables(agg_dir, out_dir, sota).items():
        typer.echo(f"{name}: {res}")


# --------------------------------------------------------------------------
# stream
# --------------------------------------------------------------------------
_COMPOSE = Path("deploy/docker/docker-compose.yml")


def _compose_cmd(*args: str) -> list[str]:
    return ["docker", "compose", "-f", str(_COMPOSE), *args]


def _docker(cmd: list[str]) -> None:
    import subprocess  # noqa: PLC0415

    _err.print(" ".join(cmd))
    try:
        result = subprocess.run(cmd, check=False)
    except FileNotFoundError as err:
        _err.print("[red]docker is not installed[/red]")
        raise typer.Exit(code=1) from err
    if result.returncode:
        raise typer.Exit(code=result.returncode)


@stream_app.command("up")
def stream_up(
    monitoring: Annotated[
        bool, typer.Option(help="Also start Prometheus + Grafana.")
    ] = False,
    build: Annotated[
        bool, typer.Option(help="Build the Spark image if needed.")
    ] = True,
) -> None:
    """Start the docker compose core profile and wait until healthy."""
    profiles = ["--profile", "core"]
    if monitoring:
        profiles += ["--profile", "monitoring"]
    extra = ["--build"] if build else []
    _docker(_compose_cmd(*profiles, "up", "-d", *extra, "--wait"))


@stream_app.command("down")
def stream_down(
    volumes: Annotated[
        bool, typer.Option(help="Also delete the Kafka and MLflow volumes.")
    ] = False,
) -> None:
    """Stop every profile of the docker compose stack."""
    profiles = [
        arg for p in ("core", "monitoring", "apps") for arg in ("--profile", p)
    ]
    _docker(_compose_cmd(*profiles, "down", *(["-v"] if volumes else [])))


@stream_app.command("status")
def stream_status(
    config_dir: Annotated[
        Path, typer.Option(help="Hydra config directory.")
    ] = Path("configs"),
) -> None:
    """Check that Kafka and MLflow answer (exit 1 otherwise)."""
    import os  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    from driftstream.deploy.kafka_io import wait_for_broker  # noqa: PLC0415

    st = _compose(config_dir, "config", [])["stream"]
    assert isinstance(st, dict)
    bootstrap = os.environ.get(
        "DRIFTSTREAM_BOOTSTRAP", str(st["bootstrap_servers"])
    )
    mlflow = os.environ.get("DRIFTSTREAM_MLFLOW_URI", str(st["mlflow_uri"]))
    ok = True
    try:
        wait_for_broker(bootstrap, timeout=10)
        typer.echo(f"kafka  {bootstrap}: ok")
    except RuntimeError as err:
        ok = False
        typer.echo(f"kafka  {bootstrap}: DOWN ({err})")
    try:
        with urllib.request.urlopen(f"{mlflow}/health", timeout=5):
            typer.echo(f"mlflow {mlflow}: ok")
    except OSError as err:
        ok = False
        typer.echo(f"mlflow {mlflow}: DOWN ({err})")
    if not ok:
        raise typer.Exit(code=1)


def _floats(text: str) -> list[float]:
    return [float(v) for v in text.split(",") if v.strip()]


@stream_app.command("run")
def stream_run(
    overrides: Annotated[
        list[str] | None,
        typer.Argument(help="Hydra overrides, e.g. experiment=e5_parity_cic."),
    ] = None,
    transport: Annotated[
        str,
        typer.Option(help="kafka, memory, or both (comma list)."),
    ] = "kafka",
    seeds: Annotated[
        str, typer.Option(help="Seeds, e.g. 0 or 0-2 or 0,3.")
    ] = "0",
    triggers: Annotated[
        str | None,
        typer.Option(help="Triggers in seconds (default: the experiment's)."),
    ] = None,
    force: Annotated[
        bool, typer.Option(help="Re-run the simulator references.")
    ] = False,
    config_dir: Annotated[
        Path, typer.Option(help="Hydra config directory.")
    ] = Path("configs"),
) -> None:
    """Run E5 (parity vs. the simulator) or E6 (throughput) in stream mode.

    An experiment with ``partitions_levels`` is run as E6 on Kafka (every
    partitions x trigger x scorer-variant cell); otherwise every trigger
    is run on each transport and compared with the simulator.
    """
    from driftstream.deploy.experiment import (  # noqa: PLC0415
        perf_table,
        run_parity,
        run_perf,
    )

    cfg = _compose(config_dir, "config", overrides or [])
    trig = _floats(triggers) if triggers else cfg.get("triggers_seconds")
    if not trig:
        st = cfg["stream"]
        assert isinstance(st, dict)
        trig = [float(st["trigger_seconds"])]
    assert isinstance(trig, list)
    seed_list = _parse_seeds(seeds)
    if cfg.get("partitions_levels"):
        parts = cfg["partitions_levels"]
        variants = cfg.get("scorer_variants") or ["foreach_batch"]
        assert isinstance(parts, list)
        assert isinstance(variants, list)
        frame = run_perf(
            cfg,
            seed=seed_list[0],
            partitions=[int(p) for p in parts],
            triggers=[float(t) for t in trig],
            variants=[str(v) for v in variants],
        )
        out = Path("results/tables")
        out.mkdir(parents=True, exist_ok=True)
        (out / "tab3_stream_perf.md").write_text(perf_table(frame))
        typer.echo(
            f"{len(frame)} E6 run(s); table: {out / 'tab3_stream_perf.md'}"
        )
        return
    frame = run_parity(
        cfg,
        seeds=seed_list,
        triggers=[float(t) for t in trig],
        transports=[t.strip() for t in transport.split(",") if t.strip()],
        force=force,
    )
    cols = [
        "seed",
        "transport",
        "trigger_seconds",
        "mean_abs_delta_macro_f1",
        "pred_disagreement",
        "delta_errors",
        "accepted",
    ]
    typer.echo(frame[cols].to_string(index=False))


@stream_app.command("compare")
def stream_compare(
    run_dir: Annotated[
        Path, typer.Option("--run", help="Stream run directory.")
    ],
    sim_dir: Annotated[
        Path, typer.Option("--sim", help="Simulator run directory.")
    ],
) -> None:
    """Evaluate a stream run offline and compare it with a simulator run."""
    import yaml  # noqa: PLC0415

    from driftstream.deploy.parity import (  # noqa: PLC0415
        compare,
        evaluate_stream,
        write_parity,
    )

    cfg = yaml.safe_load((run_dir / "config.yaml").read_text())
    frames = evaluate_stream(cfg, int(cfg["seed"]), run_dir)
    parity = compare(frames, sim_dir)
    write_parity(run_dir / "parity.json", parity)
    typer.echo(json.dumps(_json_safe(parity), indent=2, sort_keys=True))


# --------------------------------------------------------------------------
# essay
# --------------------------------------------------------------------------
@essay_app.command("build")
def essay_build(
    fmt: Annotated[
        EssayFormat, typer.Option("--format", help="Output format.")
    ] = EssayFormat.PDF,
    strict: Annotated[
        bool,
        typer.Option(help="Fail while results are pending (submission)."),
    ] = False,
    root: Annotated[Path, typer.Option(help="Repository root.")] = Path(),
) -> None:
    """Build the essay with Pandoc (T7.8).

    Generated tables and figures are pulled from ``results/``; missing
    ones and ``[...]{.pending}`` spans are printed in red. Use
    ``--strict`` for the submitted version.
    """
    from driftstream.analysis.essay import build  # noqa: PLC0415

    try:
        rep = build(root, fmt=fmt.value, strict=strict)
    except RuntimeError as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(code=1) from err
    typer.echo(f"output: {rep.output}")
    if rep.pages is not None:
        typer.echo(f"pages: {rep.pages}")
    typer.echo(f"words: {rep.words.total} (target 2,500 ± 10 %)")
    typer.echo(f"pending spans: {rep.words.pending}")
    for rel in rep.missing:
        typer.echo(f"missing result: {rel}")


if __name__ == "__main__":  # pragma: no cover
    app()
