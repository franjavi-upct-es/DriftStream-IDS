# src/driftstream/analysis/essay_assets.py
"""Figures, tables and numbers of the revised essay (after E7 and E8).

Reads only the aggregated tables, the two hypothesis reports and, for
the attack spans, the processed CIC-IDS2017 flows. Run it from the
repository root after ``make results``::

    uv run python -m driftstream.analysis.essay_assets

Outputs:

* ``results/figures/fig6_useful_window.pdf`` (E7, H6);
* ``results/figures/fig7_delay_vs_attack_span.pdf`` (E1-dense);
* ``results/tables/tab5_median_regret.md`` and ``tab6_decisions.md``;
* ``results/aggregated/essay_numbers.json``: every number the essay
  quotes that no other report holds (exploratory unless it says H6/H7);
* ``results/aggregated/cic_attack_spans.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import matplotlib as mpl
import numpy as np
import pandas as pd

mpl.use("Agg")
import matplotlib.pyplot as plt

if TYPE_CHECKING:
    from matplotlib.typing import RcKeyType

__all__ = ["main"]

BLUE, ORANGE, GREY = "#1F5FA8", "#C2570C", "#6B6B6B"
STREAM_DAYS = ("2017-07-05", "2017-07-06", "2017-07-07")
DELAYS_E7 = (0, 300, 1800, 7200, 28800)
LABELS = {
    0: "0",
    300: "5 min",
    1800: "30 min",
    3600: "1 h",
    7200: "2 h",
    28800: "8 h",
    86400: "1 day",
    604800: "7 days",
}
RC: dict[RcKeyType, Any] = {
    "font.size": 9,
    "axes.titlesize": 9,
    "axes.labelsize": 9,
    "xtick.labelsize": 7.5,
    "ytick.labelsize": 7.5,
    "legend.fontsize": 8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "legend.frameon": False,
    "pdf.fonttype": 42,
}


def _runs(agg: Path, family: str) -> pd.DataFrame:
    return pd.read_parquet(agg / family / "runs.parquet")


def _adaptive(runs: pd.DataFrame) -> pd.DataFrame:
    keep = ~runs["oracle_reference"].astype(bool)
    return runs[keep & (runs["learner"] != "static")].copy()


def attack_spans(root: Path) -> pd.DataFrame:
    """First-to-last-flow span (minutes) of each eligible CIC family."""
    out = root / "results/aggregated/cic_attack_spans.json"
    base = root / "data/processed/cicids2017"
    parts = [
        base / f"flows.parquet/day={d}/part-0.parquet" for d in STREAM_DAYS
    ]
    if not all(p.is_file() for p in parts):
        return pd.DataFrame(json.loads(out.read_text()))
    cols = ["event_time", "family"]
    flows = pd.concat([pd.read_parquet(p, columns=cols) for p in parts])
    onsets = json.loads((base / "drift_onsets.json").read_text())
    rows = []
    for name, info in onsets["families"].items():
        if not info["eligible_per_onset"]:
            continue
        t = np.sort(flows.loc[flows["family"] == name, "event_time"])
        rows.append(
            {
                "family": name,
                "start": float(t[0]),
                "n_flows": len(t),
                "span_min": float(t[-1] - t[0]) / 60,
                "p5_p95_min": float(np.ptp(np.percentile(t, [5, 95]))) / 60,
                "in_time_30min": float(np.mean(t + 1800 <= t[-1])),
                "in_time_2h": float(np.mean(t + 7200 <= t[-1])),
            }
        )
    rows.sort(key=lambda r: r["start"])
    out.write_text(json.dumps(rows, indent=1) + "\n")
    return pd.DataFrame(rows)


def e7_gains(agg: Path, calibration: Path) -> pd.DataFrame:
    """Gain share ``g`` and its bound per E7 run (as ``prereg_v2.h6``)."""
    runs = _runs(agg, "E7")
    key = "stream_signature"
    errs = runs.set_index(key)["win_errors"]
    oracle = errs[runs["oracle_reference"].astype(bool).to_numpy()]
    static = errs[(runs["learner"] == "static").to_numpy()]
    ad = _adaptive(runs)
    e_s, e_o = ad[key].map(static), ad[key].map(oracle)
    ad["g"] = (e_s - ad["win_errors"]) / (e_s - e_o)
    m_a = {
        c["key"]["injection"]["family"]: float(
            np.median([r["m_a"] for r in c["records"]])
        )
        for c in json.loads(calibration.read_text())["cells"]
    }
    need = ad["injected_family"].map(m_a) - ad["bucket_capacity"]
    rate = ad["win_flows"] / ad["win_seconds"]
    ad["floor"] = ad["delay"] + need.clip(lower=0) / (ad["budget"] * rate)
    ad["g_max"] = (1 - ad["floor"] / ad["win_seconds"]).clip(lower=0)
    return ad


def fig_useful_window(ad: pd.DataFrame, out: Path) -> None:
    """E7: observed gain against its bound (a) and by delay (b)."""
    cell = ["injected_family", "attack_duration", "delay", "budget"]
    c = ad.groupby(cell)[["g", "g_max"]].mean().reset_index()
    fig, (a, b) = plt.subplots(1, 2, figsize=(6.3, 2.75), layout="constrained")
    a.plot([0, 1], [0, 1], color=GREY, lw=1, ls="--")
    a.text(0.30, 0.44, "bound", color=GREY, rotation=38, fontsize=8)
    for bud, col, mk in ((0.05, ORANGE, "s"), (0.2, BLUE, "o")):
        s = c[c["budget"] == bud]
        a.scatter(
            s["g_max"],
            s["g"],
            s=20,
            facecolor="none",
            edgecolor=col,
            marker=mk,
            lw=1,
            label=f"B = {bud:.0%}",
        )
    a.set_xlabel("predicted maximum share, $(A-\\mathrm{floor})^+/A$")
    a.set_ylabel("observed share of the gap")
    a.set_title("(a) observed gain against the bound", loc="left")
    a.legend(loc="lower right")
    a.set_xlim(-0.04, 1.04)
    a.set_ylim(-0.04, 1.04)
    sub = ad[ad["budget"] == 0.2]  # noqa: PLR2004
    x = np.arange(len(DELAYS_E7))
    styles = (
        (28800, "8 h", "o", "-"),
        (7200, "2 h", "s", "--"),
        (1800, "30 min", "^", "-."),
        (600, "10 min", "D", ":"),
    )
    shades = ("#0B2E59", "#1F5FA8", "#4C8FD6", "#6F9FD0")
    for (dur, name, mk, ls), col in zip(styles, shades, strict=True):
        grp = sub[sub["attack_duration"] == dur].groupby("delay")["g"]
        mid = grp.mean().loc[list(DELAYS_E7)]
        lo, hi = grp.min().loc[mid.index], grp.max().loc[mid.index]
        b.errorbar(
            x,
            mid,
            yerr=[mid - lo, hi - mid],
            color=col,
            marker=mk,
            ls=ls,
            ms=4,
            lw=1.4,
            capsize=2,
            label=name,
        )
    b.set_xticks(x, [LABELS[d] for d in DELAYS_E7])
    b.set_xlabel("verification delay $D$")
    b.set_ylim(-0.04, 1.04)
    b.set_title("(b) gain by delay, B = 20%", loc="left")
    b.legend(
        title="attack lasts",
        loc="center left",
        bbox_to_anchor=(1.0, 0.5),
        title_fontsize=8,
    )
    fig.savefig(
        out / "fig6_useful_window.pdf", metadata={"CreationDate": None}
    )
    fig.savefig(out / "fig6_useful_window.png", dpi=300)
    plt.close(fig)


def fig_delay_span(
    dense: pd.DataFrame, static: float, spans: pd.DataFrame, out: Path
) -> None:
    """E1-dense: regret by delay above the spans of the CIC attacks."""
    fig, (a, b) = plt.subplots(
        2,
        1,
        figsize=(6.3, 3.9),
        sharex=True,
        layout="constrained",
        height_ratios=[1.7, 1],
    )
    for bud, col, mk, ls in (
        (0.01, ORANGE, "s", "--"),
        (0.05, BLUE, "o", "-"),
    ):
        grp = dense[dense["budget"] == bud].groupby("delay")["regret_1000"]
        x = grp.median().index.to_numpy(float) / 60
        a.fill_between(x, grp.min(), grp.max(), color=col, alpha=0.15, lw=0)
        a.plot(
            x, grp.median(), color=col, marker=mk, ls=ls, ms=4, lw=1.5,
            label=f"B = {bud:.0%}",
        )  # fmt: skip
    a.axhline(static, color=GREY, lw=1, ls=":")
    a.text(-1, static + 10, "no adaptation", color=GREY, fontsize=8)
    a.set_ylim(0, 400)
    a.set_ylabel("regret per 1,000 flows")
    a.set_title("(a) regret of the online learner", loc="left")
    a.legend(loc="lower right")
    y = np.arange(len(spans))[::-1]
    b.barh(y, spans["span_min"], color="#8FA9C4", height=0.62)
    b.set_yticks(y, spans["family"])
    b.set_xlabel("verification delay $D$ / time since the attack began (min)")
    b.set_title("(b) how long each attack lasts", loc="left")
    b.set_xlim(-2, 123)
    b.set_xticks(range(0, 121, 15))
    fig.savefig(
        out / "fig7_delay_vs_attack_span.pdf", metadata={"CreationDate": None}
    )
    fig.savefig(out / "fig7_delay_vs_attack_span.png", dpi=300)
    plt.close(fig)


def tab_median_regret(agg: Path, out: Path) -> None:
    """Median regret by learner, delay and budget (E1, E2)."""
    lines = [
        "<!-- results/tables/tab5_median_regret.md -->",
        "Table 5. Median regret per 1,000 flows against the oracle, by "
        "learner, verification delay D and budget B (0.1, 1 and 5 %).",
        "",
        "| Data | D | ARF, 0.1 % | ARF, 1 % | ARF, 5 % "
        "| Batch, 0.1 % | Batch, 1 % | Batch, 5 % |",
        "|:---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for fam, name in (("E1", "CIC-IDS2017"), ("E2", "Kyoto 2006+")):
        runs = _runs(agg, fam)
        med = (
            _adaptive(runs)
            .groupby(["learner", "delay", "budget"])["regret_1000"]
            .median()
        )
        for d in sorted(_adaptive(runs)["delay"].unique()):
            vals = [
                f"{med[(lrn, d, b)]:.0f}"
                for lrn in ("arf", "batch")
                for b in (0.001, 0.01, 0.05)
            ]
            lines.append(f"| {name} | {LABELS[int(d)]} | "
                         + " | ".join(vals) + " |")  # fmt: skip
        ref = runs[runs["learner"] == "static"]["regret_1000"].median()
        lines.append(f"| {name} | no adaptation | " + f"{ref:.0f} | " * 6)
    (out / "tab5_median_regret.md").write_text("\n".join(lines) + "\n")


CLAIMS = {
    "H1": (
        "Supervised detection slows one-for-one with D",
        "Held on synthetic drift; on CIC the slope was not significant",
    ),
    "H2": (
        "Label-free detection ignores D and B",
        "True by construction: the test reads no label",
    ),
    "H3": (
        "At least 95 % of cases respect the floor",
        "93.3 % did; every violation was on CIC traffic",
    ),
    "H4": (
        "Regret is linear in D; burst gain does not depend on D",
        "Regret rose with D in E1 and E2, not in E3; bursts rarely acted",
    ),
    "H6": (
        "Gain is capped by the useful window",
        "No violation in 800 runs; 440 of them could have shown one",
    ),
    "H7": (
        "A 10 % fast lane recovers over half the cost of delay",
        "It recovered 30 % (95 % CI 17 to 41 %)",
    ),
}


def tab_decisions(agg: Path, out: Path) -> None:
    """Readable decision table; labels come from the two reports."""
    dec: dict[str, str] = {}
    for f in ("hypotheses.json", "hypotheses_v2.json"):
        dec |= json.loads((agg / f).read_text())["summary"]
    lines = [
        "<!-- results/tables/tab6_decisions.md -->",
        "Table 6. What the decision rules returned (H5 and H8 are "
        "exploratory and have no decision).",
        "",
        "| | Claim | Decision | Why |",
        "|:--|:-------------------|:--------|:----------------------|",
    ]
    for h, (claim, why) in CLAIMS.items():
        lines.append(f"| {h} | {claim} | {dec[h]} | {why} |")
    (out / "tab6_decisions.md").write_text("\n".join(lines) + "\n")


def _h3_counts(agg: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for fam in ("E0", "E1", "E1_lognormal", "E3"):
        o = pd.read_parquet(agg / fam / "onsets.parquet")
        o = o[o["label_dependent"].astype(bool) & o["has_oracle"].astype(bool)]
        rec = o[~o["rec_censored"].astype(bool)]
        bad = rec[rec["tau_rec"] < rec["floor"] - rec["tol"]]
        out[fam] = {
            "cases": len(o),
            "recovered": len(rec),
            "violations": len(bad),
            "share_of_recovered": len(bad) / len(rec),
            "violations_at_D0": int((bad["delay"] == 0).sum()),
            "violations_before_D": int((bad["tau_rec"] < bad["delay"]).sum()),
            "violations_m_a_censored": int(
                bad["m_a_censored"].astype(bool).sum()
            ),
        }
    n = sum(v["recovered"] for v in out.values())
    k = sum(v["violations"] for v in out.values())
    out["pooled"] = {
        "cases": sum(v["cases"] for v in out.values()),
        "recovered": n,
        "violations": k,
        "share_of_recovered": k / n,
    }
    return out


def _fast_lane(agg: Path) -> dict[str, Any]:
    wide = _adaptive(_runs(agg, "E8")).pivot_table(
        index=["delay", "policy", "seed"],
        columns="fast_share",
        values="regret_1000",
    )
    gap = (wide[0.0] - wide[1.0]).to_numpy()
    idx = np.random.default_rng(0).integers(0, gap.size, (10_000, gap.size))
    out = {}
    for phi in (0.1, 0.25, 0.5):
        rec = (wide[0.0] - wide[phi]).to_numpy()
        boot = rec[idx].mean(axis=1) / gap[idx].mean(axis=1)
        lo, hi = np.percentile(boot, [2.5, 97.5])
        out[str(phi)] = {
            "share": float(rec.mean() / gap.mean()),
            "ci_low": float(lo),
            "ci_high": float(hi),
        }
    return out


def numbers(
    agg: Path, ad: pd.DataFrame, spans: pd.DataFrame
) -> dict[str, Any]:
    """Numbers quoted in the essay that no other report holds."""
    late = ad["floor"] >= ad["win_seconds"]
    never = ad["delay"] >= ad["attack_duration"]
    use = ad[~late]
    ratio = use["g"] / use["g_max"]
    e1 = pd.read_parquet(agg / "E1/onsets.parquet")
    sup = e1[
        (e1["detector"] == "supervised") & ~e1["oracle_reference"].astype(bool)
    ]
    e3 = pd.read_parquet(agg / "E3/onsets.parquet")
    e3 = e3[~e3["rec_censored"].astype(bool)]
    gain = pd.read_parquet(agg / "E4_burst/gain.parquet")["gain"]
    dense = _adaptive(_runs(agg, "E1_dense"))
    med = dense.groupby(["budget", "delay"])["regret_1000"].median()
    drift = pd.read_parquet(agg / "stream/e5_parity.parquet")
    drift = drift[drift["experiment"] == "e5_parity_cic_drift"]
    cols = [
        "transport",
        "trigger_seconds",
        "replay_speed",
        "seed",
        "flows_compared",
        "pred_disagreement",
        "mean_abs_delta_macro_f1",
        "promotions_sim",
        "promotions_stream",
        "promotion_dt",
    ]
    return {
        "E7": {
            "runs": len(ad),
            "runs_floor_ge_A": int(late.sum()),
            "of_which_D_ge_A": int((late & never).sum()),
            "runs_informative": len(use),
            "share_of_bound_median": float(ratio.median()),
            "share_of_bound_q25": float(ratio.quantile(0.25)),
            "share_of_bound_q05": float(ratio.quantile(0.05)),
            "max_excess_over_bound": float((use["g"] - use["g_max"]).max()),
        },
        "E8_exploratory": _fast_lane(agg),
        "H3_counts": _h3_counts(agg),
        "E1_adwin_rate_by_budget": sup.groupby("budget")["detected"]
        .mean()
        .to_dict(),
        "E1_adwin_rate_by_learner": sup.groupby("learner")["detected"]
        .mean()
        .to_dict(),
        "E3_min_tau_rec_hours_by_delay": (
            e3.groupby("delay")["tau_rec"].min() / 3600
        ).to_dict(),
        "E4_burst_pairs": {
            "n": len(gain),
            "no_change": int((gain == 0).sum()),
        },
        "E1_dense_median": {
            f"{b:g}|{d:g}": v
            for b, d, v in zip(
                med.index.get_level_values("budget"),
                med.index.get_level_values("delay"),
                med,
                strict=True,
            )
        },
        "E5_drift_slice": json.loads(drift[cols].to_json(orient="records")),
        "attack_spans": spans.to_dict("records"),
    }


def main(root: Path = Path()) -> None:
    """Write every output listed in the module docstring."""
    agg = root / "results/aggregated"
    figs, tabs = root / "results/figures", root / "results/tables"
    spans = attack_spans(root)
    ad = e7_gains(agg, root / "results/calibration/e7_duration.json")
    e1 = _runs(agg, "E1")
    static = float(e1[e1["learner"] == "static"]["regret_1000"].median())
    with mpl.rc_context(RC):
        fig_useful_window(ad, figs)
        fig_delay_span(_adaptive(_runs(agg, "E1_dense")), static, spans, figs)
    tab_median_regret(agg, tabs)
    tab_decisions(agg, tabs)
    out = numbers(agg, ad, spans)
    (agg / "essay_numbers.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
