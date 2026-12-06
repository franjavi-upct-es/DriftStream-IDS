<!-- essay/README.md -->
# Essay workspace

The essay is written in Pandoc Markdown (`essay.md`) and built into an
A4 PDF with XeLaTeX. Tables and figures are not pasted in: the build
pulls them from `results/` so the PDF always shows the current results.

## Build

```bash
make tables            # at least tab1 (needs only docs/sources/sota_table.yaml)
make essay             # draft PDF: essay/build/essay.pdf (pending items in red)
make essay-strict      # submission build: fails while anything is pending
make wordcount         # words per section (target 2,500 ± 10 %)
```

Requirements (Ubuntu): `sudo apt install pandoc texlive-xetex
texlive-latex-extra texlive-fonts-recommended fonts-texgyre poppler-utils`
(Pandoc ≥ 3.1; `pdfinfo` from poppler reports the page count).

## Conventions

| Item | Rule |
|---|---|
| Generated table | a line `<!-- include: results/tables/<name>.md -->` |
| Generated figure | `![caption](results/figures/<name>.pdf){#fig:id width=100%}` |
| Result not available yet | `[what will go here]{.pending}` (red in the PDF) |
| Number from a run | followed by `<!-- src: <file>#<key> -->` |
| Citation | `[@bibkey]`, keys in `refs.bib` and `docs/sources/reading_list.md` |

Files: `refs.bib` (15 sources), `csl/ieee.csl` (unmodified CSL style),
`filters/pending.lua`, `template/header.tex` and `template/pdf.yaml`
(A4, 11 pt TeX Gyre Termes, 2.5 cm margins). `build/` is ignored by git.
