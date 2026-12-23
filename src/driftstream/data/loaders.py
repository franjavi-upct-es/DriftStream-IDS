# src/driftstream/data/loaders.py
"""Readers for processed datasets.

``load_frame`` is the table-level reader used by validation and the EDA
notebooks; ``load_stream`` turns a processed dataset into the warm-up
slice plus a lazy, time-ordered ``Flow`` iterator for the simulator.
"""

from __future__ import annotations

import contextlib
import ctypes
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from numpy.typing import NDArray

from driftstream.core.errors import SchemaError
from driftstream.core.types import Features, Flow

__all__ = [
    "FLOWS_DIR",
    "StreamData",
    "iter_flows",
    "load_frame",
    "load_stream",
    "partition_files",
    "release_unused_memory",
]

FLOWS_DIR = "flows.parquet"


def partition_files(dataset_dir: Path) -> list[Path]:
    """Return the Parquet part files in time order.

    Partition directories are named ``day=YYYY-MM-DD`` or ``month=YYYY-MM``,
    so lexicographic order is time order.

    Args:
        dataset_dir: ``data/processed/<dataset>``.

    Raises:
        SchemaError: If there is no processed data.
    """
    root = Path(dataset_dir) / FLOWS_DIR
    files = sorted(root.glob("*=*/part-*.parquet"))
    if not files:
        raise SchemaError(f"no processed data under {root}: run the ETL")
    return files


def release_unused_memory() -> None:
    """Return freed heap memory to the operating system (best effort).

    PyArrow's allocator and glibc keep freed blocks for reuse, so a
    process that has loaded and dropped a large table stays at its peak
    RSS. One CIC worker held about 1.7 GB that way, which 16 sweep
    workers cannot afford. Where ``malloc_trim`` is unavailable (not
    glibc), only the Arrow pool is released.
    """
    pa.default_memory_pool().release_unused()
    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)


def load_frame(
    dataset_dir: Path,
    columns: Sequence[str] | None = None,
    *,
    keep: Callable[[NDArray[np.int64]], NDArray[np.bool_]] | None = None,
) -> pd.DataFrame:
    """Load a processed dataset as one time-ordered frame.

    Args:
        dataset_dir: ``data/processed/<dataset>``.
        columns: Optional subset of columns (with ``keep``: must include
            ``flow_id``).
        keep: Optional ``flow_id`` → keep mask, applied to each part
            before the parts are joined, so the unsampled table is never
            in memory at once. The mask is per key, so the rows and
            their order are those of filtering the whole frame.

    Returns:
        The concatenated partitions, in time order.
    """
    cols = list(columns) if columns is not None else None
    tables = []
    for path in partition_files(dataset_dir):
        table = pq.read_table(path, columns=cols)
        if keep is not None:
            ids = table.column("flow_id").to_numpy()
            table = table.filter(pa.array(keep(ids)))
        tables.append(table)
    frame: pd.DataFrame = pa.concat_tables(tables).to_pandas()
    del tables
    release_unused_memory()
    return frame


# --------------------------------------------------------------------------
# Streams for the simulator (Phase 3)
# --------------------------------------------------------------------------
@dataclass
class StreamData:
    """Everything the engine needs from a dataset.

    Attributes:
        name: Dataset name.
        warm_x: Warm-up feature dicts (fully labelled, offline).
        warm_y: Warm-up labels.
        flows: Time-ordered iterator of streaming-phase flows.
        numeric: Numeric feature names.
        categorical: Categorical feature names.
        onsets: Known drift onsets ``(name, t0)`` in the streaming phase.
        meta: Dataset facts (rate, true error jump, ...).
    """

    name: str
    warm_x: list[Features]
    warm_y: list[int]
    flows: Iterator[Flow]
    numeric: tuple[str, ...]
    categorical: tuple[str, ...] = ()
    onsets: list[tuple[str, float]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


def _records(frame: pd.DataFrame, cols: Sequence[str]) -> list[Features]:
    sub = frame[list(cols)]
    num = [c for c in cols if c.startswith("f_")]
    if num:
        sub = sub.astype({c: "float64" for c in num})
    recs: list[Features] = sub.to_dict("records")  # type: ignore[assignment]
    return recs


def iter_flows(
    frame: pd.DataFrame, cols: Sequence[str], chunk: int = 50_000
) -> Iterator[Flow]:
    """Yield ``Flow`` objects lazily, ``chunk`` rows at a time.

    Args:
        frame: Processed rows in time order.
        cols: Feature columns to put in ``Flow.x``.
        chunk: Rows converted to dicts at once (bounds memory).
    """
    ids = frame["flow_id"].to_numpy()
    times = frame["event_time"].to_numpy()
    ys = frame["y"].to_numpy()
    fams = frame["family"].to_numpy()
    for start in range(0, len(frame), chunk):
        stop = min(start + chunk, len(frame))
        xs = _records(frame.iloc[start:stop], cols)
        for j, x in enumerate(xs):
            i = start + j
            yield Flow(
                int(ids[i]), float(times[i]), x, int(ys[i]), str(fams[i])
            )


def load_stream(
    dataset_dir: Path,
    *,
    name: str,
    warmup_mask_fn: Callable[[NDArray[np.float64]], NDArray[np.bool_]],
    numeric: Sequence[str],
    categorical: Sequence[str] = (),
    keep: Callable[[NDArray[np.int64]], NDArray[np.bool_]] | None = None,
    onsets: Sequence[tuple[str, float]] = (),
    transform: Callable[..., Any] | None = None,
) -> StreamData:
    """Load a processed dataset as warm-up data plus a flow iterator.

    Args:
        dataset_dir: ``data/processed/<dataset>``.
        name: Dataset name.
        warmup_mask_fn: Event times → warm-up mask.
        numeric: Numeric features of the chosen profile.
        categorical: Categorical features of the chosen profile.
        keep: Optional ``flow_id`` → keep mask (load-time subsample).
        onsets: Known onsets in the streaming phase.
        transform: Optional ``(warm, stream) -> (warm, stream, onsets,
            meta)`` applied after the split (E3 injection,
            :mod:`driftstream.data.injection`); its onsets replace
            ``onsets``.

    Returns:
        The stream; the flow iterator is lazy.
    """
    cols = [*numeric, *categorical]
    frame = load_frame(
        dataset_dir, ["flow_id", "event_time", "y", "family", *cols], keep=keep
    )
    warm = warmup_mask_fn(frame["event_time"].to_numpy())
    warm_df, stream_df = (
        frame.loc[warm],
        frame.loc[~warm].reset_index(drop=True),
    )
    del frame  # both halves are copies; free the whole before the dicts
    extra: dict[str, Any] = {}
    if transform is not None:
        warm_df, stream_df, new_onsets, extra = transform(warm_df, stream_df)
        onsets = new_onsets
    span = float(
        stream_df["event_time"].iloc[-1] - stream_df["event_time"].iloc[0]
    )
    return StreamData(
        name=name,
        warm_x=_records(warm_df, cols),
        warm_y=[int(v) for v in warm_df["y"]],
        flows=iter_flows(stream_df, cols),
        numeric=tuple(numeric),
        categorical=tuple(categorical),
        onsets=list(onsets),
        meta={
            "n_warm": len(warm_df),
            "n_stream": len(stream_df),
            "rate": len(stream_df) / span if span > 0 else float("nan"),
            "stream_start": float(stream_df["event_time"].iloc[0]),
            "stream_end": float(stream_df["event_time"].iloc[-1]),
            **extra,
        },
    )
