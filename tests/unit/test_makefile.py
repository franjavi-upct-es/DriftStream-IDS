# tests/unit/test_makefile.py
"""`make all` runs the whole pipeline: every experiment, then the results.

`make -n -B all` prints every recipe of the pipeline as if nothing had been
done yet, without running any of them; the tests read that listing.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(shutil.which("make") is None, reason="needs make"),
]

ROOT = Path(__file__).resolve().parents[2]

#: Experiment configs that `make all` leaves out on purpose.
NOT_IN_ALL = {
    # Exploratory sensitivity runs (preregistration §8): no analysis
    # reads them; `make e0-sensitivity` runs them on request.
    "e0_sensitivity",
}


def _dry_run() -> str:
    out = subprocess.run(
        ["make", "-n", "-B", "all"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout


@pytest.fixture(scope="module")
def listing() -> str:
    return _dry_run()


def _experiments(listing: str) -> set[str]:
    return set(re.findall(r"\brun experiment=(\w+)", listing))


def test_every_experiment_config_is_run(listing: str) -> None:
    configs = {p.stem for p in (ROOT / "configs/experiment").glob("*.yaml")}
    missing = configs - NOT_IN_ALL - _experiments(listing)
    assert not missing, f"not run by `make all`: {sorted(missing)}"


def test_every_analysis_family_has_its_runs(listing: str) -> None:
    families = yaml.safe_load(
        (ROOT / "configs" / "analysis" / "families.yaml").read_text()
    )["families"]
    needed = {
        exp
        for fam in families.values()
        for key in ("runs", "refs", "controls")
        for exp in fam.get(key, [])
    }
    calibrated = set(re.findall(r"\bcalibrate experiment=(\w+)", listing))
    missing = needed - _experiments(listing)
    assert not missing, f"families without runs in `make all`: {missing}"
    for fam in families.values():
        cal = Path(fam["calibration"]).stem
        assert cal in calibrated, f"calibration {cal} not made by `make all`"


def test_order_runs_before_analysis_and_freeze_before_e7(
    listing: str,
) -> None:
    lines = listing.splitlines()

    def first(pattern: str) -> int:
        return next(i for i, s in enumerate(lines) if re.search(pattern, s))

    def last(pattern: str) -> int:
        return max(i for i, s in enumerate(lines) if re.search(pattern, s))

    assert first(r"data etl --dataset cic") < first(r"run experiment=")
    assert last(r"run experiment=") < first(r"analyze aggregate")
    assert first(r"analyze tables") < first(r"essay build")
    # E7's calibration precedes the freeze check, which precedes E7/E8.
    guard = first(r"refs/tags/prereg-v2")
    assert first(r"calibrate experiment=e7_duration") < guard
    assert guard < first(r"run experiment=e7_refs")
    assert guard < first(r"run experiment=e8_fast_lane")
    # Every simulator sweep ends before the first stream experiment.
    sweep = r"driftstream run experiment="
    assert last(sweep) < first(r"driftstream stream run experiment=")


def test_make_is_serial() -> None:
    text = (ROOT / "Makefile").read_text()
    assert re.search(r"^\.NOTPARALLEL:", text, flags=re.M)
