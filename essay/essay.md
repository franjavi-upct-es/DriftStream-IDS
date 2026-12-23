<!-- essay/essay.md -->

<!-- prettier-ignore-start -->

---
title: "Late Labels, Slow Recovery: Verification Latency as the Hidden Floor of Drift Adaptation in Streaming Network Intrusion Detection"
author: "Francisco Javier Mercader Martínez"
abstract: |
  Drift-adaptation methods for machine-learning network intrusion
  detection are evaluated as if analysts labelled traffic as soon as a
  model asks. Security operations centres verify late (delay $D$) and
  little (budget $B$). This essay argues that the delay, not the
  detector, bounds recovery: any label-dependent adaptation needs at
  least $D + (m_a - C)^+/(B\lambda)$ to recover. On controlled drift the
  bound held in all 4,320 runs and supervised detection slowed by 0.94 s
  per second of delay. On CIC-IDS2017 a five-minute delay cancelled a
  fifty-fold budget increase, and from 30 minutes on, when labels
  arrive after the attacks have ended, adaptation came close to no
  adaptation at all. New EU reporting deadlines make verification time a
  security metric.
lang: en-GB
link-citations: true
---

<!-- prettier-ignore-end -->

# Introduction and Approach

Machine-learning network intrusion detection systems (ML-NIDS) degrade when
traffic and attacks drift, so the literature pairs detectors with drift
adaptation: incremental learning, drift detectors that trigger retraining, and
active learning that spends a labelling budget on the most informative flows.
These methods are tested on streams in which the ground truth of a queried flow
is available as soon as it is requested. In a security operations centre (SOC)
it is not. A label is the outcome of an analyst validating an alert, a manual
task that practitioners describe as tedious and dominated by false positives
[@alahmadi2022falsepositives]; in Apruzzese's case study analysts triage alarms
daily, not per flow [@apruzzese2026sok]. Labels therefore arrive late, after a
verification delay $D$, and for a small fraction $B$ of the traffic.

The question is timely because detection time is becoming a legal deadline. NIS2
requires an early warning within 24 hours and a notification within 72 hours of
becoming aware of a significant incident [@nis2]; the Cyber Resilience Act's
reporting duties have applied since 11 September 2026 [@cra]; and stand-alone
high-risk AI systems, which can include safety components of critical digital
infrastructure, must meet the AI Act's accuracy and robustness requirements from
2 December 2027 [@aiact].

**Research question.** _How much post-drift detection performance can a
streaming flow-based NIDS recover when labels arrive with realistic delays and
under a fixed analyst budget, compared with the immediate-label assumption of
most drift-adaptation studies?_

**Approach.** Sources were filtered to peer-reviewed work from 2021–2026 on
drift in security ML, plus the EU legal texts, and synthesised by idea. The
claim is then derived analytically and tested, with decision rules fixed before
the analysis, on synthetic streams, CIC-IDS2017 (corrected release)
[@sharafaldin2018cicids; @liu2022error] and Kyoto 2006+ [@song2011kyoto],
replayed through a Kafka–Spark pipeline. Code, data cards and every run are
public at <https://github.com/franjavi-upct-es/DriftStream-IDS>.

# State of the Art

**Supervised detection and incremental learning.** The most direct family
watches the error rate on newly labelled traffic and retrains when it rises.
Camarda et al. [@camarda2025managing] run an incremental random forest whose
detector compares predictions with the labels of an actively selected 0.5 % of
each batch. They state that detection and adaptation "assume that ground truth
labels become available after a certain interval", yet in their loop the
expert's answer is consumed in the same step, and they list an unsupervised
trigger as future work. INSOMNIA [@andresini2021insomnia] avoids repeated human
labelling altogether: after a labelled warm-up it pseudo-labels the most
uncertain traces with a nearest-centroid oracle and fine-tunes per window. Its
runtime analysis explicitly assumes that human labels "are available as soon as
the model needs them", and when it pseudo-labels too much (70 % of a window) its
own errors poison the model. In this family, labels drive _both_ detection and
adaptation, so any delay is paid twice.

**Unsupervised shift detection with few labels.** A second family detects drift
without labels and asks for them only to adapt. OWAD [@han2023owad] tests
calibrated anomaly scores with a permutation test and retrains on a small,
explained subset; on Kyoto 2006+ it labels about 10 % of a validation set,
roughly 5,000 flows, once a year, and leaves the timing of detection and data
collection to future work. Mateen [@alotaibi2024mateen] applies a
Kolmogorov–Smirnov test to autoencoder errors and labels 1 % of a shifted batch;
its authors note that manual labelling brings "two key challenges: latency and
error risk". Both decouple _detection_ from labels, which is exactly the
property this essay finds decisive.

**Continual and active learning under budgets.** The closest neighbouring
evidence comes from malware detection. Chen et al. [@chen2023continuous] report
an F1 drop from 0.99 to 0.76 within six months without updates, and recover to
about 89 % with 50 analyst labels per month. The labels are simulated from
ground truth available at the next monthly update, and the authors flag that
continuous learning opens a poisoning channel through the labels themselves.

**Evaluation validity.** Every result above rests on benchmark streams whose
quality is itself contested. A study of 30 top-venue security papers found
pitfalls such as sampling bias, data snooping and lab-only evaluation to be
widespread [@arp2022dos], and the two most used flow datasets, CIC-IDS2017 and
its 2018 successor, contain errors in attack orchestration, feature generation
and labelling that challenge published findings [@liu2022error]. INSOMNIA and
Mateen respond by using corrected or time-ordered splits; none of the five
studies, however, treats the timing of ground truth as part of validity.

**Newest direction.** Two recent works move evaluation toward deployment. Mateen
is the only NIDS adaptation study in Table 1 that delays labels at all, by one
to ten batches, as a robustness check. Apruzzese's 2026 systematisation goes
further: a NIDS testbed must reflect the real characteristics of the envisioned
deployment, and TPR and FPR alone can misstate practical utility
[@apruzzese2026sok]. It does not, however, model when ground truth reaches the
model.

<!-- include: results/tables/tab1_sota.md -->

Read by idea rather than by author, Table 1 shows one pattern. Budgets are
modelled carefully, from 0.5 % to 70 % of traffic, but _time to label_ is not:
four of the five studies make a requested label available immediately or at the
next update, and the fifth treats delay as a stress test, not as a factor. The
stream-learning literature has named this gap for years: a large share of
classification studies rely on labels arriving immediately after prediction, and
evaluation must change when they do not [@grzenda2020delayed]. Security adds two
aggravating factors: analyst time is the scarcest input of a SOC, and every
label spent on adaptation is an alert not triaged. What the field lacks is not
another adaptation method but a statement of what late labels make impossible.

# The Bottleneck

**Weak spot 1: an evaluation assumption hides a hard limit.** If labels are free
and instantaneous, recovery speed looks like a property of the detector or the
learner. It is not. After an abrupt drift at $t_0$, no post-drift label exists
before $t_0 + D$, and a token-bucket budget allows at most $B\lambda s + C$
queries in any $s$ seconds ($\lambda$ flows/s, $C$ saved tokens). A model that
needs $m_a$ post-drift labels to regain oracle-level error therefore cannot
recover sooner than

$$\tau_{rec} \;\ge\; D + \frac{(m_a - C)^+}{B\lambda}.$$

<!-- prettier-ignore -->
Better detectors shorten detection, larger budgets shrink the second
term, and a budget burst can spend only the $C$ labels saved before the
drift, gaining at most $C/(B\lambda)$ seconds. None of them touches $D$.
Detection itself splits the same way: a supervised detector needs $n^*$
post-drift labels from its random share $\rho B$, so its delay is about
$D + n^*/(\rho B\lambda)$, while a label-free test on model scores is
independent of $D$ and $B$ but blind to drift that leaves the scores
unchanged. The cost follows directly: while the model waits, it errs at
the post-drift rate, so each abrupt drift that outlasts the delay costs
about $\lambda\,\Delta\varepsilon\,D$ more errors than under immediate
labels, where $\Delta\varepsilon$ is the error jump the drift causes. At
10 flows/s, a 5-point jump and a one-hour delay, that is about 1,800
missed or false decisions per drift that no tuning can recover.

<!-- prettier-ignore-start -->

**Weak spot 2: the floor is measurable on controlled drift.** On
controlled Gaussian drift (4,320 runs) the supervised detector's delay
grew by 0.94 s per second of verification delay (95 % CI 0.83–1.04), as
the model predicts, with a median prediction error of 12 %.
<!-- src: results/aggregated/e0_report.json#H1 (calibration v2) -->
The label-free KS detector's delay was identical across all delays and
budgets, and it never fired on a pure concept change that it cannot see.
<!-- src: e0_report.json#H2 --> Every label-dependent recovery stayed at
or above the floor, and the predicted recovery time was within a median
3.3 % of the observed one (Figure 1).
<!-- src: e0_report.json#H3; 29 % of runs censored, counted as passing -->
Regret grew linearly with $D$ ($R^2 = 0.95$).
<!-- src: e0_report.json#H4a -->

<!-- prettier-ignore-end -->

![Predicted vs. observed detection delay (a) and recovery time (b) on
controlled drift (E0).](results/figures/fig1_theory_vs_empirical.pdf){#fig:theory
width=100%}

<!-- prettier-ignore-start -->

**Weak spot 3: on real traffic, late labels arrive after the attack.**
On CIC-IDS2017 the delay acts less like a slope than a cliff (Table 2,
Figure 2). Batch retraining at $B \le 1$ % barely adapts (median regret
348 per 1,000 flows, as the static model), so the online ARF learner
shows the effect best. With immediate labels and a 0.1 % budget its
median regret was 128; with a five-minute delay and a 5 % budget, 137:
the delay cancelled a fifty-fold budget increase.
<!-- src: results/aggregated/E1/runs.parquet (learner arf, e1_cic_grid + e1_headline; median regret_1000 by D and B; batch medians likewise) -->
From 30 minutes on, regret stayed at 250–345 whatever the budget,
against 348 without adaptation.
<!-- src: E1/runs.parquet (arf, D >= 1800 s; static = e1_refs median) -->
The eligible attacks last 9–37 minutes,
<!-- src: data/processed/cicids2017/flows.parquet, p5–p95 of event_time per eligible family -->
so at these delays most of their labels arrive after they have ended
(Figure 3). The other streams bracket this result. Under E3's injected
attack, which persists for 1.6 days, regret was 43–44 per 1,000 flows
at every delay up to two hours;
<!-- src: hypotheses.json#H4.E3a.regret_by_delay; E3/runs.parquet (stream_end − t0) -->
on Kyoto 2006+ one day of delay cost little, and seven days raised
ARF's median regret from 5.5 to 58 at $B = 5$ %.
<!-- src: E2/runs.parquet (arf, B = 0.05; median regret_1000 by D) -->
The floor says when labels can help; the duration of the drift says
whether that help still matters. This reading is exploratory: no
experiment here varied attack duration.

<!-- prettier-ignore-end -->

<!-- include: results/tables/tab2_regret_DxB.md -->

![Regret per 1,000 flows by delay and budget, mean over learners,
policies and seeds: (a) CIC-IDS2017 (E1), (b) Kyoto 2006+
(E2).](results/figures/fig2_regret_heatmap.pdf){#fig:regret width=100%}

![Windowed macro-F1 on CIC-IDS2017 for the oracle, supervised batch
retraining on labels 30 min late ($B$ = 1 %) and the static model;
vertical lines mark attack onsets.](results/figures/fig3_cic_timeline.pdf){#fig:timeline
width=100%}

<!-- prettier-ignore-start -->

**What the decision rules found.** The hypotheses were judged by rules
fixed before the analysis, though after some runs had started
(Table 3). H2 holds, but by construction: the KS detector never reads a
label. H1 is inconclusive: on CIC, supervised detection slowed by only
0.24 s per second of delay (95 % CI −0.06 to 0.54) and ADWIN fired on
38 % of onsets, probably because ARF absorbs the error jump first.
<!-- src: hypotheses.json#H1.E1_direction --> H3 is refuted: 93.3 % of
12,660 recoveries respected the floor, short of the 95 % required; on
CIC 8.6 % beat it. <!-- src: hypotheses.json#H3.pooled, H3.families.E1 -->
Exploratory checks suggest labels did not cause these early recoveries:
37.5 % came before any post-drift label could arrive, and they were
more frequent after attacks resembling an earlier one (10.3 % against
6.9 %). <!-- src: hypotheses_v2.json#H8 --> H4 is not supported: regret
grew with $D$ on CIC and Kyoto but not under E3's persistent attack, and
the burst gain, though never above its bound, was too noisy to show
independence of $D$. <!-- src: hypotheses.json#H4 --> Kyoto has no
onset under the registered rule, so it does not enter H3.

<!-- prettier-ignore-end -->

<!-- include: results/tables/tab4_hypotheses.md -->

**Weak spot 4: the data and the label unit flatter the models.** The benchmark
datasets themselves contain labelling and construction errors [@liu2022error],
and SOCs label _alerts_, not individual flows [@alahmadi2022falsepositives].
Flow-level labels after a delay are thus an optimistic proxy: real verification
is slower and noisier than simulated here, so the floor measured in this study
is a lower bound on the operational one.

**The gap.** No adaptation strategy that waits for labels can learn from a drift
before the verification pipeline labels it, and a label that arrives after the
attack has ended is worth almost nothing; current evaluations, by granting
labels on request, can show neither.

# Future Prognosis

**Drivers.** Three dated catalysts tie the gap to obligations. NIS2's 24-hour
clock starts at awareness [@nis2], so a model that needs $D$ hours to recover
from a drift postpones awareness of the attacks that caused it. CRA reporting of
actively exploited vulnerabilities has applied since 11 September 2026, with the
full regime from 11 December 2027 [@cra]. Under the AI Act as amended by the
Digital Omnibus, an ML-NIDS used as a safety component of critical digital
infrastructure may be high-risk (Annex III, point 2), which would make
documented accuracy, robustness and post-market monitoring mandatory from 2
December 2027 [@aiact]; whether a given NIDS falls in scope must be argued case
by case, not assumed. Behind all three lies the same scarce input: analyst time,
already consumed by false positives [@alahmadi2022falsepositives], is what sets
both $D$ and $B$.

**Outlook, 3–5 years.** Three developments follow from the gap, each with an
observable indicator.

<!-- prettier-ignore-start -->

1. _Delay- and budget-aware evaluation becomes expected._ By 2030, NIDS
   adaptation papers at top venues will report performance as a
   function of $(D, B)$ rather than with labels on request, as
   Apruzzese's deployment-faithful testbeds demand; the indicator is the
   share of such papers whose evaluation sections or artefacts vary
   label delay.
2. _Label-free detection plus validated promotion becomes the default
   MLOps pattern_, because only detection can escape $D$, while
   adaptation still pays it. The indicator is whether NIDS products
   document drift monitoring and model-change approval as part of AI Act
   and ISO/IEC 42001 conformity. In this study ($D$ = 30 min, $B$ = 1 %),
   a promotion gate never hurt ARF and cut its regret by 46–57 per 1,000
   flows under periodic and supervised retraining, yet no policy came
   closer to the oracle than 293, against 348 without adaptation; bursts
   never exceeded their bound and gained nothing in the median
   (Figure 4).
   <!-- src: results/aggregated/E4_policies/runs.parquet (mean regret_1000 by policy, learner, gate); hypotheses.json#H4.E4b.median_ratio_to_bound -->
3. _LLM-assisted triage shortens $D$ but adds label noise_, turning the
   delay–noise trade-off into the next evaluation axis; the indicator is
   reported label-error rates next to triage times.

<!-- prettier-ignore-end -->

![Retraining policies at $D$ = 30 min and $B$ = 1 % with and without a
promotion gate (a), and budget-burst gain relative to its bound (b)
(E4).](results/figures/fig4_policies_burst.pdf){#fig:policies width=100%}

<!-- prettier-ignore-start -->

Deployment adds its own latency on top of $D$: models in production are
updated in micro-batches. The Kafka–Spark replay reproduced the
simulator: none of 10,570 CIC decisions changed at 1, 5 or 30 s
triggers, and at most 0.023 % of 21,781 Kyoto decisions did (Figure 5).
<!-- src: results/aggregated/stream/e5_parity.parquet#pred_disagreement, max_abs_delta_macro_f1 <= 0.0003 -->
The testbed scored 7,500–11,600 flows/s at an end-to-end p95 latency of
7–13 s, limited by the scorer (Table 4):
<!-- src: results/aggregated/stream/e6_perf.parquet --> seconds, against
verification delays of minutes to days. The replayed slices held no
alarm or promotion, however, so the time a retrained model takes to go
live remains unmeasured.

<!-- prettier-ignore-end -->

![Macro-F1 difference between the Kafka–Spark replay and the simulator
by micro-batch trigger (E5).](results/figures/fig5_stream_parity.pdf){#fig:parity
width=60%}

<!-- include: results/tables/tab3_stream_perf.md -->

**Actionable takeaways.** First, report detection performance as a function of
verification delay and budget, in research and in vendor evaluations, never as a
single score. Second, treat analyst verification time as a security KPI and
compare it with how long attacks last: on CIC-IDS2017, labels that arrived after
an attack had ended were worth almost nothing, whatever the budget. Third,
invest in label-free drift detection and gated promotion, and do not count on
saved budget: bursts never turned it into a measurable gain.

# Conclusion

<!-- prettier-ignore-start -->

Recovery is bounded by verification, not by learning. No
label-dependent adaptation recovers in less than
$D + (m_a - C)^+/(B\lambda)$, so the verification delay acts as an
additive floor that better detectors, larger budgets and budget bursts
cannot remove; only label-free detection and shorter verification can.
Compared with the immediate-label assumption, the difference is not a
small correction. On controlled drift the bound held in every run, and
supervised detection slowed almost one-for-one with the delay. On
CIC-IDS2017, ARF with labels five minutes late kept 63–72 % of the
improvement over no adaptation that immediate labels give, and with
30 minutes to two hours only 1–45 %;
<!-- src: E1/runs.parquet (arf; (R_static − R)/(R_static − R_{D=0}) per B, medians) -->
on Kyoto 2006+ it kept at least 97 % up to one day and 74–94 % at
seven days. <!-- src: E2/runs.parquet (same computation) --> Where an
attack is shorter than the delay, published evaluations credit
adaptation with a benefit that a SOC would never see.

<!-- prettier-ignore-end -->

The evidence has limits. The controlled streams are synthetic, the real datasets
are dated laboratory and honeypot traffic, and flow-level labels are kinder than
alert-level verification, so the measured floor is optimistic. These limits
point in one direction: in a real SOC the delay term can only be larger. The
method adds two caveats: the decision rules were fixed after some runs had
started, so they are no pre-registration, and the role of attack duration is
still untested on new runs.

The next study should therefore measure the label-delay distribution of a real
SOC, from alert to confirmed ground truth, together with the duration of the
attacks it confirms, for at least three months, and re-run this grid with that
empirical distribution instead of constant and log-normal delays.

# References {.unnumbered}

<!-- prettier-ignore -->
::: {#refs}
:::
