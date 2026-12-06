<!-- docs/essay_review.md -->

# Essay self-review against the course rubric (T7.6)

Draft reviewed: `essay/essay.md` as of 2026-12-04 (build: 6 pages A4, 2,065
words counted by `driftstream essay wordcount`, 9 pending spans). Re-run this
review after the E1–E6 results replace the pending spans, then once more after
the external read (T7.7).

Status: ✅ met · ◐ met in the draft, to re-check with results · ⏳ open.

| #   | Rubric item (ROADMAP §7.5)                                                                         | Status | Evidence / action                                                                                                                                              |
| --- | -------------------------------------------------------------------------------------------------- | ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | One very specific bottleneck, not a broad theme                                                    | ✅     | Verification latency as an additive floor on recovery (§3, "The gap")                                                                                          |
| 2   | No textbook definitions or history; expert reader assumed                                          | ✅     | Concept drift, ADWIN, KS, active learning are used, not defined                                                                                                |
| 3   | Sources synthesised by idea, never author by author                                                | ✅     | §2 is organised by approach family + "Evaluation validity" + "Newest direction"; Table 1 closes with a cross-study reading                                     |
| 4   | Exactly one sharp RQ, stated in §1 and answered in §5                                              | ◐      | RQ in §1; §5 answers it qualitatively and with the per-drift cost λΔεD; the quantitative share of oracle performance recovered is pending (E1/E2)              |
| 5   | Method stated in 2–3 sentences                                                                     | ✅     | "Approach" paragraph in §1 (3 sentences)                                                                                                                       |
| 6   | SotA: top 2–3 approaches + newest breakthrough (last 1–2 years) + table of 5–6 studies             | ✅     | Three families; Apruzzese 2026 and Mateen 2024 as newest; Table 1 = five studies + this work                                                                   |
| 7   | Bottleneck: explicit limits (technical, cost, legal, real-world testing) + one-paragraph gap       | ◐      | Technical (floor), cost (λΔεD errors), data/label unit (real-world testing); legal limits are in §4. Table 2 pending                                           |
| 8   | Prognosis tied to the gap; concrete dated catalysts; 3–5-year horizon; 2–3 actionable takeaways    | ◐      | NIS2 Art. 23, CRA 11.9.2026 / 11.12.2027, AI Act Annex III 2.12.2027; three falsifiable outlook items with indicators; three takeaways. E4–E6 evidence pending |
| 9   | Conclusion proposes one specific next study                                                        | ✅     | ≥ 3-month measurement of a real SOC's label-delay distribution, then re-run with the empirical delay model                                                     |
| 10  | 12–15 high-quality sources, mainly from the last 5 years                                           | ✅     | 15 sources; 12 peer-reviewed papers, 3 legal texts; 3 older than 2021 (two dataset papers + Grzenda 2020)                                                      |
| 11  | ≤ 9 pages A4, ≈ 2,500 words excl. references; title + abstract on page 1, Introduction right below | ◐      | 6 pages and 2,065 words now. With Figure 1, Table 2 and ≈ 200–350 words of results the expected total is ≈ 2,300–2,450 words and 7–8 pages. Abstract 92 words  |
| 12  | Every number traceable to a run or a cited source                                                  | ✅     | `src:` comments on every number; `docs/sources/verification.md` §4                                                                                             |

## Notes from the review

- **Length.** The draft is ≈ 400 words under the target on purpose: the pending
  spans will become one to three sentences each. If the results section grows
  past 2,700 words (risk R8), cut first the "Evaluation validity" paragraph of
  §2 (its content also sits in §3, weak spot 3).
- **Tone of the claims.** Statements about the literature are scoped to the five
  studies of Table 1 ("four of the five"), and the general claim about stream
  mining is attributed to Grzenda et al.; the essay does not claim that _all_
  NIDS work ignores delay.
- **E0 numbers.** They come from the calibration-v1 report. After the v2 re-run,
  update the four numbers in §3 and the abstract, and their `src:` comments.
- **Author and date.** The title block holds two pending spans (author name,
  submission date) that only the author can fill.
- **AI-assistance statement.** If the course asks for a declaration of AI tools
  used, add it after the Conclusion; it is not part of the word count.
