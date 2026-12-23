# tests/unit/test_essay.py
"""Essay assembly: includes, figures, pending spans, word count, strict."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from driftstream.analysis import essay

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]

SOURCE = """<!-- essay/essay.md -->

---
title: "T"
abstract: |
  Five words in this abstract.
---

# Intro

One two three [@key]. Value $D$ here <!-- src: x -->.

<!-- include: results/tables/tab.md -->

![A caption here](results/figures/fig.pdf){#fig:a width=100%}

[result later]{.pending}

# References {.unnumbered}

Lots of reference words that must not count.
"""


def test_count_words_excludes_comments_citations_and_references() -> None:
    wc = essay.count_words(SOURCE)
    assert wc.abstract == 5
    # One two three . Value X here . A caption here . result later
    assert wc.sections == {"Intro": 11}
    assert "References" not in wc.sections
    assert wc.pending == 1


def test_within_target_band() -> None:
    wc = essay.WordCount(abstract=100, sections={"a": 2300}, pending=0)
    assert wc.within_target()
    assert not essay.WordCount(0, {"a": 1000}, 0).within_target()


def test_preprocess_marks_missing_results(tmp_path: Path) -> None:
    text, missing = essay.preprocess(SOURCE, tmp_path)
    assert missing == ["results/tables/tab.md", "results/figures/fig.pdf"]
    assert "[Table pending: `results/tables/tab.md`" in text
    assert (
        "[Figure pending: `results/figures/fig.pdf` (A caption here)]" in text
    )
    # The include marker keeps its paragraph breaks.
    assert "(run `make results`)]{.pending}\n\n![" not in text
    assert "{.pending}\n\n[Figure pending" in text


def test_preprocess_includes_tables_with_caption(tmp_path: Path) -> None:
    tables = tmp_path / "results" / "tables"
    tables.mkdir(parents=True)
    (tables / "tab.md").write_text(
        "<!-- results/tables/tab.md -->\n"
        "Table 2. Regret by delay.\n\n"
        "| D | R |\n|---|---|\n| 0 | 1.0 |\n"
    )
    figs = tmp_path / "results" / "figures"
    figs.mkdir(parents=True)
    (figs / "fig.pdf").write_bytes(b"%PDF-1.4\n")
    text, missing = essay.preprocess(SOURCE, tmp_path)
    assert missing == []
    assert "| D | R |\n|---|---|\n| 0 | 1.0 |\n\n: Regret by delay.\n" in text
    assert "![A caption here](results/figures/fig.pdf)" in text


def test_strict_build_refuses_pending(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "essay").mkdir()
    (tmp_path / "essay" / "essay.md").write_text(SOURCE)
    out = tmp_path / "build"
    monkeypatch.setattr(shutil, "which", lambda _executable: None)
    with pytest.raises(RuntimeError, match="strict build refused") as err:
        essay.build(tmp_path, strict=True, out_dir=out)
    assert "results/tables/tab.md" in str(err.value)
    assert "results/figures/fig.pdf" in str(err.value)
    assert not out.exists()


def test_repository_essay_is_consistent() -> None:
    # Every citation key used in the essay exists in refs.bib.
    text = (REPO / "essay" / "essay.md").read_text(encoding="utf-8")
    bib = (REPO / "essay" / "refs.bib").read_text(encoding="utf-8")
    keys = set(re.findall(r"@(\w+)\{(\w+),", bib))
    defined = {k for _, k in keys}
    used = set(re.findall(r"@([a-z]+\d{4}[a-z0-9]*|nis2|cra|aiact)\b", text))
    assert used, "no citations found"
    assert used <= defined, f"undefined keys: {sorted(used - defined)}"
    assert len(defined) == 23


@pytest.mark.slow
@pytest.mark.skipif(
    shutil.which("pandoc") is None or shutil.which("xelatex") is None,
    reason="pandoc/xelatex not installed",
)
def test_draft_pdf_builds(tmp_path: Path) -> None:
    rep = essay.build(REPO, out_dir=tmp_path)
    assert rep.output is not None and rep.output.is_file()
    assert rep.output.read_bytes().startswith(b"%PDF-")
    if rep.pages is not None:
        assert 1 <= rep.pages <= 9
