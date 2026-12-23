# src/driftstream/analysis/essay.py
"""Essay assembly, word count and PDF build (ROADMAP T7.4, T7.8).

The source is ``essay/essay.md`` (Pandoc Markdown). Before Pandoc runs,
the build resolves two kinds of references to generated results so that
the essay always shows the current numbers:

* ``<!-- include: results/tables/<name>.md -->`` is replaced by that
  table (its title line becomes the Pandoc caption);
* ``![caption](results/figures/<name>.pdf)`` is kept if the file exists.

Anything missing becomes a visible ``[... pending]{.pending}`` span, which
``essay/filters/pending.lua`` prints in red. Pending spans are also how
the draft marks results that do not exist yet; ``build --strict`` refuses
to produce a PDF while any remain, so a placeholder can never reach the
submitted version.

The word count follows the course rule (≈ 2,500 words excluding the
references): abstract + body text + captions, without tables, display
mathematics, HTML comments, citations keys and the reference list.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import yaml

__all__ = [
    "BuildReport",
    "WordCount",
    "build",
    "count_words",
    "preprocess",
]

INCLUDE = re.compile(r"^<!--\s*include:\s*(?P<path>\S+)\s*-->[ \t]*$", re.M)
FIGURE = re.compile(
    r"!\[(?P<cap>[^\]]*)\]\((?P<path>[^)\s]+)\)(?P<attr>\{[^}]*\})?"
)
PENDING = re.compile(r"\[(?P<text>[^\[\]]*)\]\{\.pending\}")
COMMENT = re.compile(r"<!--.*?-->", re.S)
FRONT = re.compile(r"\A(?:<!--.*?-->\s*\n)?\s*---\n(?P<yaml>.*?)\n---\n", re.S)
TABLE_TITLE = re.compile(r"^Table \d+\.\s*")

WORD_TARGET = 2500
WORD_TOLERANCE = 0.10  # ±10 %, the "≈" of the course rule


@dataclass(slots=True)
class WordCount:
    """Words by part of the essay.

    Attributes:
        abstract: Words of the abstract (front matter).
        sections: Words per top-level section, in order.
        pending: Number of ``.pending`` spans still in the text.
    """

    abstract: int
    sections: dict[str, int]
    pending: int

    @property
    def total(self) -> int:
        """Abstract plus every section."""
        return self.abstract + sum(self.sections.values())

    def within_target(self) -> bool:
        """Whether the total is within ±10 % of 2,500 words."""
        lo = WORD_TARGET * (1 - WORD_TOLERANCE)
        hi = WORD_TARGET * (1 + WORD_TOLERANCE)
        return lo <= self.total <= hi


@dataclass(slots=True)
class BuildReport:
    """Outcome of :func:`build`."""

    output: Path | None
    words: WordCount
    missing: list[str] = field(default_factory=list)
    pages: int | None = None


def _split_front(text: str) -> tuple[dict[str, object], str]:
    m = FRONT.match(text)
    if not m:
        return {}, text
    meta = yaml.safe_load(m.group("yaml")) or {}
    assert isinstance(meta, dict)
    return meta, text[m.end() :]


def _words(text: str) -> int:
    text = COMMENT.sub(" ", text)
    text = re.sub(r"\$\$.*?\$\$", " ", text, flags=re.S)  # display maths
    text = re.sub(r"\$[^$\n]+\$", " X ", text)  # inline maths = one word
    text = re.sub(r"\[@[^\]]+\]", " ", text)  # citations
    text = re.sub(r"\{[#.][^}]*\}", " ", text)  # attributes
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r" \1 ", text)  # captions
    text = re.sub(r"<https?://[^>]+>", " URL ", text)
    text = PENDING.sub(r" \g<text> ", text)
    text = re.sub(r"[*_`#>|:]", " ", text)
    # Apostrophe, right quote and en dash join a word ("SOC's", year ranges).
    return len(re.findall("[A-Za-z0-9][\\w'\u2019.,%/\u2013-]*", text))


def count_words(source: str) -> WordCount:
    """Count the words of an essay source (see the module docstring).

    Args:
        source: Pandoc Markdown text with YAML front matter.

    Returns:
        Words of the abstract and of each top-level section; the
        ``References`` section and include markers count zero.
    """
    meta, body = _split_front(source)
    abstract = _words(str(meta.get("abstract", "")))
    body = INCLUDE.sub(" ", body)
    body = re.sub(r"^\|.*\|\s*$", " ", body, flags=re.M)  # pipe tables
    sections: dict[str, int] = {}
    parts = re.split(r"^# (.+)$", body, flags=re.M)
    for i in range(1, len(parts), 2):
        name = re.sub(r"\s*\{[^}]*\}\s*$", "", parts[i]).strip()
        if name.lower().startswith("references"):
            continue
        sections[name] = _words(parts[i + 1])
    pending = len(PENDING.findall(source))
    return WordCount(abstract=abstract, sections=sections, pending=pending)


def _table_block(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines and lines[0].startswith("<!--"):
        lines = lines[1:]
    caption = ""
    if lines and not lines[0].startswith("|"):
        caption = TABLE_TITLE.sub("", lines[0]).strip()
        lines = lines[1:]
    table = "\n".join(line for line in lines if line.strip())
    return f"{table}\n\n: {caption}\n" if caption else f"{table}\n"


def preprocess(source: str, root: Path) -> tuple[str, list[str]]:
    """Resolve includes and figures against ``root``.

    Args:
        source: Essay Markdown.
        root: Repository root (paths in the essay are relative to it).

    Returns:
        ``(text, missing)``: the resolved Markdown and the generated files
        that do not exist yet (each replaced by a pending span).
    """
    missing: list[str] = []

    def include(m: re.Match[str]) -> str:
        rel = m.group("path")
        path = root / rel
        if not path.is_file():
            missing.append(rel)
            return f"[Table pending: `{rel}` (run `make results`)]{{.pending}}"
        return _table_block(path)

    def figure(m: re.Match[str]) -> str:
        rel = m.group("path")
        if rel.startswith(("http://", "https://")) or (root / rel).is_file():
            return m.group(0)
        missing.append(rel)
        cap = " ".join(m.group("cap").split())
        return f"[Figure pending: `{rel}` ({cap})]{{.pending}}"

    text = INCLUDE.sub(include, source)
    text = FIGURE.sub(figure, text)
    return text, missing


def _pdf_pages(pdf: Path) -> int | None:
    info = shutil.which("pdfinfo")
    if info is None:
        return None
    out = subprocess.run(
        [info, str(pdf)], capture_output=True, text=True, check=False
    ).stdout
    m = re.search(r"^Pages:\s+(\d+)", out, flags=re.M)
    return int(m.group(1)) if m else None


def build(
    root: Path,
    *,
    fmt: str = "pdf",
    strict: bool = False,
    out_dir: Path | None = None,
) -> BuildReport:
    """Assemble and build the essay with Pandoc.

    Args:
        root: Repository root (contains ``essay/`` and ``results/``).
        fmt: ``pdf`` (xelatex) or ``docx``.
        strict: Fail if a pending span or a missing result remains.
        out_dir: Output directory (default ``essay/build``).

    Returns:
        The build report (output path, words, missing files, pages).

    Raises:
        RuntimeError: Pandoc is missing, Pandoc failed, or ``strict`` is
            set and the essay still has pending results.
    """
    root = Path(root)
    essay = root / "essay"
    source = (essay / "essay.md").read_text(encoding="utf-8")
    text, missing = preprocess(source, root)
    words = count_words(text)
    if strict and (words.pending or missing):
        raise RuntimeError(
            f"strict build refused: {words.pending} pending span(s), "
            f"missing: {', '.join(missing) or 'none'}"
        )
    pandoc = shutil.which("pandoc")
    if pandoc is None:
        raise RuntimeError("pandoc is not installed (see essay/README.md)")
    out_dir = Path(out_dir or essay / "build")
    out_dir.mkdir(parents=True, exist_ok=True)
    processed = out_dir / "essay.processed.md"
    processed.write_text(text, encoding="utf-8")
    output = out_dir / f"essay.{fmt}"
    cmd = [
        pandoc,
        str(processed),
        "--from=markdown",
        "--citeproc",
        f"--bibliography={essay / 'refs.bib'}",
        f"--csl={essay / 'csl' / 'ieee.csl'}",
        f"--lua-filter={essay / 'filters' / 'pending.lua'}",
        f"--resource-path={root}",
        "--number-sections",
        f"--output={output}",
    ]
    if fmt == "pdf":
        cmd += [
            "--pdf-engine=xelatex",
            f"--include-in-header={essay / 'template' / 'header.tex'}",
            f"--metadata-file={essay / 'template' / 'pdf.yaml'}",
        ]
    res = subprocess.run(
        cmd, cwd=root, capture_output=True, text=True, check=False
    )
    if res.returncode != 0:
        raise RuntimeError(f"pandoc failed:\n{res.stderr[-4000:]}")
    pages = _pdf_pages(output) if fmt == "pdf" else None
    return BuildReport(
        output=output, words=words, missing=missing, pages=pages
    )
