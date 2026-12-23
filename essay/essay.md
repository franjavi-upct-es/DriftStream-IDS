<!-- essay/essay.md -->

<!-- prettier-ignore-start -->

---

title: "Late Labels, Slow Recovery: Verification Latency as the Hidden Floor of Drift Adaptation in Streaming Network Intrusion Detection"
author: "Francisco Javier Mercader Martínez"
abstract: |
  Drift-adaptation methods for machine-learning network intrusion
  detection are evaluated as if analysts labelled traffic as soon as a
  model asks. Security operations centres verify late (delay $D$) and
  little (budget $B$). This essay derives when label-driven recovery can
  start, $D + (m_a - C)^+/(B\lambda)$ after a drift, and how much of an
  attack is then left to save. In 800 runs with injected attacks no gain
  exceeded that share; where labels could arrive in time, the median run
  reached 98 % of it. On CIC-IDS2017, where five of seven attacks last
  under 22 minutes, most of the benefit of online adaptation was gone
  once labels came 20 minutes late. Verifying a tenth of the labels fast
  won back 30 % of the loss, less than predicted. A label is worth
  something while the attack it describes is still running.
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
[@alahmadi2022falsepositives]. In one measured SOC, tools raised 24,000 to
134,000 alerts a day, about 0.01 % of them tied to true attacks, and post-attack
investigations took 53 days on average [@yang2024true]. Labels therefore arrive
late, after a verification delay $D$, and for a small fraction $B$ of the
traffic.

Detection time is also becoming a legal matter. NIS2 requires an early warning
within 24 hours and a notification within 72 hours of becoming aware of a
significant incident [@nis2]; the Cyber Resilience Act's reporting duties have
applied since 11 September 2026 [@cra]; and stand-alone high-risk AI systems,
which can include safety components of critical digital infrastructure, must
meet the AI Act's accuracy and robustness requirements from 2 December 2027
[@aiact].

**Research question.** _How much post-drift detection performance can a
streaming flow-based NIDS recover when labels arrive with realistic delays and
under a fixed analyst budget, compared with the immediate-label assumption of
most drift-adaptation studies?_

**Approach.** The literature is mostly peer-reviewed work from 2021–2026 on
drift and label delay, with older dataset and foundational papers and the EU
legal texts, synthesised by idea. The claim is derived analytically and then
tested in simulation on synthetic streams, CIC-IDS2017 (corrected release)
[@sharafaldin2018cicids; @liu2022error] and Kyoto 2006+ [@song2011kyoto], with
written decision rules. Short slices are replayed through a Kafka–Spark pipeline
to check the simulator. Code, data cards and aggregated results are public at
<https://github.com/franjavi-upct-es/DriftStream-IDS>.

# State of the Art

**Supervised detection and incremental learning.** The most direct family
watches the error rate on newly labelled traffic and retrains when it rises.
Camarda et al. [@camarda2025managing] run an incremental random forest whose
detector compares predictions with the labels of an actively selected 0.5 % of
each batch. They state that detection and adaptation "assume that ground truth
labels become available after a certain interval", yet in their loop the
expert's answer is consumed in the same step, and they list an unsupervised
trigger as future work. Here labels drive _both_ detection and adaptation, so
one delay holds back the two at once. INSOMNIA [@andresini2021insomnia] avoids
repeated human labelling: after a labelled warm-up it pseudo-labels the most
uncertain traces with a nearest-centroid oracle and fine-tunes per window. Its
runtime analysis assumes that human labels "are available as soon as the model
needs them", and when it pseudo-labels too much (70 % of a window) its own
errors poison the model.

**Unsupervised shift detection with few labels.** A second family detects drift
without labels and asks for them only to adapt. OWAD [@han2023owad] tests
calibrated anomaly scores with a permutation test and retrains on a small,
explained subset; on Kyoto 2006+ it labels about 10 % of a validation set,
roughly 5,000 flows, once a year, and leaves the timing of detection and data
collection to future work. Mateen [@alotaibi2024mateen] applies a
Kolmogorov–Smirnov (KS) test to autoencoder errors and labels 1 % of a shifted
batch; its authors note that manual labelling brings "two key challenges:
latency and error risk". Both free _detection_ from labels. Neither frees
adaptation.

**Continual and active learning under budgets.** In malware detection, Chen et
al. [@chen2023continuous] report an F1 drop from 0.99 to 0.76 within six months
without updates, and recover to about 89 % with 50 analyst labels per month. The
labels are simulated from ground truth available at the next monthly update, and
the authors flag that continuous learning opens a poisoning channel through the
labels themselves.

**Label delay outside NIDS.** That late labels hurt is well established
elsewhere, and this essay claims no novelty for it. Grzenda et al.
[@grzenda2020delayed] note that a large share of stream-classification studies
rely on labels arriving right after prediction. In continual learning on images,
performance falls as the delay grows, and extra computation does not repair it
[@csaba2024label]. Active-learning strategies lose accuracy under verification
latency because they judge a label by data that is stale when it arrives
[@pham2022stream]; spending more of a fixed budget just after a detected drift
helps [@castellani2022stream]. Theory for delayed feedback bounds cumulative
regret, with a matching worst-case lower bound in non-stationary settings
[@wan2024nonstationary], but models neither a labelling budget nor recovery
time. Security has two close precedents. In card fraud, Dal Pozzolo et al.
[@dalpozzolo2018credit] train one classifier on investigators' quick feedback
and another on complete labels that come a week or more later and may already be
obsolete. In malware pipelines, limited analysis queues delay labels enough to
raise the attacker's opportunity by up to 75 % [@botacin2025realistic].

**Evaluation validity.** A study of 30 top-venue security papers found pitfalls
such as sampling bias, data snooping and lab-only evaluation to be widespread
[@arp2022dos], and the two most used flow datasets, CIC-IDS2017 and its 2018
successor, contain errors in attack orchestration, feature generation and
labelling that challenge published findings [@liu2022error]. Apruzzese's 2026
systematisation asks that a NIDS testbed reflect the real characteristics of the
envisioned deployment, and warns that TPR and FPR alone can misstate practical
utility [@apruzzese2026sok]. It does not model when ground truth reaches the
model.

<!-- include: results/tables/tab1_sota.md -->

Read by idea rather than by author, Table 1 shows one pattern. Every study
states how many labels it uses. _Time to label_ gets less care: three of the
five make a requested label available immediately or at the next update,
INSOMNIA replaces it with a pseudo-label, and Mateen alone delays labels, by one
to ten batches, as a robustness check. None varies delay and budget together,
and none asks how long the attack lasts. That last question decides the answer.

# The Bottleneck

**Weak spot 1: an evaluation assumption hides a limit.** If labels are free and
instantaneous, recovery speed looks like a property of the learner. After an
abrupt drift at $t_0$, however, no post-drift label exists before $t_0 + D$, and
a token-bucket budget allows at most $B\lambda s + C$ queries in any $s$ seconds
($\lambda$ flows/s, $C$ saved tokens). A model that needs $m_a$ post-drift
labels to regain oracle-level error therefore cannot recover sooner than

$$\tau_{rec} \;\ge\; F = D + \frac{(m_a - C)^+}{B\lambda}.$$

This is label-arrival accounting, not a deep theorem, and it binds only a model
that really needs those $m_a$ labels. One that already knows a similar attack
needs fewer. Within that scope, better detectors do not touch $F$, larger
budgets shrink only its second term, and a budget burst can spend only the $C$
labels saved before the drift. A label-free detector raises its alarm without
waiting for $D$, but retraining still waits. Only faster verification, or
adaptation that needs no labels, moves the first term.

An attack also ends. If it lasts $A$ seconds, a model that is no better than the
unadapted one until $F$ and matches the oracle afterwards recovers at most

$$g_{max} = \frac{(A - F)^+}{A}$$

of the gap between the two during the attack, when attack traffic is spread
evenly. Call $A - F$ the useful window of a verified label. When verification
takes longer than the attack, the window is empty and no budget can open it. The
literature searched for this essay contains neither bound, though that search
did not cover all work on delayed feedback.

<!-- prettier-ignore-start -->

**Weak spot 2: the floor holds on controlled drift.** On synthetic
Gaussian drift (4,320 runs) the supervised detector's delay grew by
0.94 s per second of verification delay (95 % CI 0.83–1.04), with a
median prediction error of 12 %.
<!-- src: results/aggregated/e0_report.json#H1 (calibration v2) -->
Of these runs, 3,072 recovered, all at or above the floor, and the
predicted recovery time was within a median 3.3 % of the observed one
(Figure 1). The other 1,248 had not recovered when the stream ended, so
they cannot test the bound.
<!-- src: e0_report.json#H3; essay_numbers.json#H3_counts.E0 -->
Regret, the excess errors over an oracle with immediate and complete
labels, grew linearly with $D$ ($R^2 = 0.95$).
<!-- src: e0_report.json#H4a -->

<!-- prettier-ignore-end -->

![Predicted vs. observed detection delay (a) and recovery time (b) on
controlled drift (E0).](results/figures/fig1_theory_vs_empirical.pdf){#fig:theory
width=100%}

<!-- prettier-ignore-start -->

**Weak spot 3: a late label is worth what is left of the attack.** A
separate experiment (E7) tested the useful window directly. It injected
an attack the model had never seen (DoS Hulk or Portscan) into real
benign CIC-IDS2017 traffic and varied how long it lasted, from 10
minutes to 8 hours, against $D$ from zero to 8 hours. The learner was an
online adaptive random forest (ARF). None of the 800 runs gained more
than the bound allows, within the 0.05 tolerance set beforehand.
<!-- src: results/aggregated/hypotheses_v2.json#H6 -->
That count flatters the test. In 360 runs the delay was at least as long
as the attack, so no post-drift label could arrive during it and a gain
of zero was guaranteed. The informative part is the other 440. There the
median run reached 98 % of its bound and three quarters reached at least
95 %; short attacks with small budgets fell furthest short (Figure 2). The bound is
therefore close to a forecast, at least for two attacks this easy to
learn: calibration put $m_a$ at about 100 labels for both.
<!-- src: results/aggregated/essay_numbers.json#E7; results/calibration/e7_duration.json -->

<!-- prettier-ignore-end -->

![Share of the gap between no adaptation and the oracle recovered during an
injected attack (E7). (a) Each point averages the runs of one attack, duration,
delay and budget. (b) Mean over both attacks; bars span the lowest and highest
run.](results/figures/fig6_useful_window.pdf){#fig:window
width=100%}

<!-- prettier-ignore-start -->

The natural stream agrees. Five of the seven CIC-IDS2017 attacks analysed
last 10 to 21 minutes from first to last flow; the two port scans last 88
and 106. <!-- src: results/aggregated/cic_attack_spans.json -->
With $B = 5$ %, ARF's median regret rose from 9 errors per 1,000 flows
with immediate labels to 128 at five minutes and 232 at twenty, then
barely moved up to two hours (Figure 3). Without adaptation it is 348.
<!-- src: essay_numbers.json#E1_dense_median (exploratory grid, 5 seeds) -->
At a delay of 30 minutes every label from the five short attacks comes
too late, against roughly two thirds of those from the scans. At two
hours all do. <!-- src: cic_attack_spans.json#in_time_30min -->

<!-- prettier-ignore-end -->

![CIC-IDS2017: (a) median regret of ARF by verification delay, with the range
over five seeds shaded; (b) time from first to last flow of each
attack.](results/figures/fig7_delay_vs_attack_span.pdf){#fig:delay
width=100%}

<!-- prettier-ignore-start -->

Budget buys little of this back. In the main grid (Table 2), ARF with
$B = 5$ % and labels five minutes late did no better than with
$B = 0.1$ % and immediate ones (137 against 128). At 30 minutes and
two hours the smallest budget even had the lowest median regret. Stale labels that teach an attack already over are one possible
reason; no experiment here isolates it. Batch retraining is worse placed:
with $B \le 1$ % it stayed at the unadapted level even with immediate
labels. <!-- src: E1/runs.parquet via tab5_median_regret.md -->

Kyoto 2006+, a honeypot stream covering three years, shows the other
side. ARF lost little with labels up to a day late. At seven days its
regret reached 33–58 against 207 without adaptation, while batch
retraining lost nearly all of its benefit at every budget.
<!-- src: E2/runs.parquet via tab5_median_regret.md -->

<!-- prettier-ignore-end -->

<!-- include: results/tables/tab5_median_regret.md -->

<!-- prettier-ignore-start -->

**What the decision rules found.** Table 3 lists every verdict, including
three against the original predictions. H3, the floor itself, is refuted
by its rule: 93.3 % of 12,660 cases respected it, short of 95 %. The
figure is kinder than it looks, because 5,828 of those cases never
recovered and pass by default. Among the 6,832 that did, 12.4 % beat the
floor: none on synthetic drift, 20 % in the main CIC grid.
<!-- src: hypotheses.json#H3.pooled; essay_numbers.json#H3_counts -->
The arithmetic cannot fail, but its input can. Of the 578 violations in
that grid, 183 occurred with no delay, where only the calibrated $m_a$
can be at fault. Another 159 recovered before any post-drift label could
arrive, so labels did not cause them. All 159 were in Portscan and DDoS,
which follow related attacks; a model that already half-knows an attack
is the likely explanation, though a dip in the oracle's own score would
look the same.
<!-- src: essay_numbers.json#H3_counts.E1 (constant delays only) -->

H1 is inconclusive on CIC: detection slowed by 0.24 s per second of delay
(95 % CI −0.06 to 0.54) and the ADWIN detector fired on 38 % of onsets.
Scarce labels explain part of that. It fired on 10 % of onsets at
$B = 0.1$ % and 56 % at 5 %, with little difference between learners.
<!-- src: hypotheses.json#H1.E1_direction; essay_numbers.json#E1_adwin_rate_by_budget, _by_learner -->
H4 fails because regret did not grow with $D$ under E3, an injected
attack lasting 1.6 days. That experiment turned out to be a poor test.
Its attack began at 06:29 UTC, hours before the day's benign traffic, and
no run recovered in under 6.4 hours at any delay, which hides
differences of two hours or less.
<!-- src: hypotheses.json#H4.E3a; essay_numbers.json#E3_min_tau_rec_hours_by_delay -->

<!-- prettier-ignore-end -->

<!-- include: results/tables/tab6_decisions.md -->

**Weak spot 4: the data and the label unit flatter the models.** The benchmark
datasets contain labelling and construction errors [@liu2022error], and SOCs
label _alerts_, not individual flows [@alahmadi2022falsepositives]. Flow-level
labels that are late but always correct are an optimistic proxy.

**The gap.** A strategy that waits for labels cannot learn from an attack before
the verification pipeline has labelled it, and what it learns after the attack
has ended does nothing for that attack. Evaluations that grant labels on request
can show neither effect.

# Future Prognosis

**Drivers.** Three dates tie the gap to obligations. NIS2's 24-hour clock starts
at awareness [@nis2], so slow recovery does not breach the deadline; it
postpones the moment at which the clock starts, which is arguably worse. CRA
reporting of actively exploited vulnerabilities has applied since 11 September
2026, with the full regime from 11 December 2027 [@cra]. Under the AI Act as
amended by the Digital Omnibus, an ML-NIDS used as a safety component of
critical digital infrastructure may be high-risk (Annex III, point 2), which
would make documented accuracy, robustness and post-market monitoring mandatory
from 2 December 2027 [@aiact]; whether a given NIDS falls in scope must be
argued case by case. Behind all three lies the same scarce input: analyst time
sets both $D$ and $B$.

**Outlook, 3–5 years.** Three developments follow from the gap, each with an
observable indicator.

<!-- prettier-ignore-start -->

1. _Evaluation reports delay, budget and attack duration together._ By
   2030, NIDS adaptation papers at top venues will give performance as a
   function of $(D, B)$ and state how long their attacks last. The
   indicator is the share of such papers that vary label delay. The third
   variable matters because durations differ so much: in backscatter
   traces from 2001–2004, 60 % of denial-of-service attacks lasted under
   10 minutes and 85 % under an hour [@moore2006inferring], old figures
   but far below any investigation measured in days.
2. _Triage splits into a fast lane and a slow one._ Fraud detection
   already learns from both [@dalpozzolo2018credit]. The prediction
   tested here was that verifying 10 % of labels in five minutes, and the
   rest in 2 or 24 hours, would win back more than half the cost of slow
   verification. It won back 30 % (95 % CI 17–41 %), so that prediction
   failed. <!-- src: hypotheses_v2.json#H7 -->
   Larger shares did better, 66 % at a quarter of the labels and 89 % at
   half, but those two figures are exploratory.
   <!-- src: essay_numbers.json#E8_exploratory -->
   Language models may staff the fast lane; the indicator is whether
   vendors publish label-error rates next to triage times.
3. _Model changes get a gate._ In this study ($D$ = 30 min, $B$ = 1 %) a
   promotion gate cut ARF's mean regret by 46 per 1,000 flows under
   periodic retraining and 57 under supervised retraining. It did so by
   blocking bad replacements: gated ARF ended at 294–295, where plain
   online learning already stood (294). With periodic batch retraining
   the gate made things worse, 338 against 321.
   <!-- src: results/aggregated/E4_policies/runs.parquet (mean regret_1000 by learner, policy, gate) -->
   The indicator is whether NIDS products document model-change approval
   as part of AI Act or ISO/IEC 42001 conformity.

Deployment adds latency of its own. On two slices with no model change,
the Kafka–Spark replay matched the simulator almost exactly: at most
0.023 % of decisions differed.
<!-- src: results/aggregated/stream/e5_parity.parquet#pred_disagreement -->
On a third slice, with one retraining, it missed the 0.01 macro-F1
tolerance. The new model went live 16 s late in event time with a 1 s
trigger and 148 s late with a 5 s trigger, changing 1.8 % and 7.3 % of
decisions. <!-- src: essay_numbers.json#E5_drift_slice (Kafka, replay x60, one seed) -->
One seed settles nothing, but it shows where to look: model hand-over,
not scoring speed.

<!-- prettier-ignore-end -->

**Actionable takeaways.** First, report detection performance as a function of
verification delay and budget, never as a single score. Second, compare analyst
verification time with how long attacks last, and spend on speed before volume
when the first exceeds the second. Third, do not count on saved budget: in 241
of 270 paired runs a labelling burst changed nothing.
<!-- src: essay_numbers.json#E4_burst_pairs -->

# Conclusion

<!-- prettier-ignore-start -->

How much can a streaming NIDS recover? Roughly the share of the attack
that is left once enough verified labels have arrived. On injected
attacks that share predicted the outcome closely. On CIC-IDS2017, ARF
with labels five minutes late kept 63–72 % of the improvement that
immediate labels give, and with 30 minutes to two hours 1–45 %.
<!-- src: E1/runs.parquet (arf; (R_static − R)/(R_static − R_{D=0}) per B, medians) -->
On Kyoto 2006+ it kept about 97 % or more up to one day and 74–94 % at
seven days. <!-- src: E2/runs.parquet (same computation) -->
Where an attack is shorter than the delay, evaluations that grant labels
on request credit adaptation with a benefit a SOC would never see.

The evidence has limits. The injected attacks come from two families, at
one time of day, and both are easy to learn. The real datasets are dated
laboratory and honeypot traffic, and their labels are never wrong once
they arrive. The bound also counts one attack at a time: a late label
still has value if the same attack returns, which the early recoveries on
CIC hint at and no experiment here measures.

The decision rules need a caveat too. Those for H1–H4 were fixed before
the analysis but after some runs had started. Those for H6 and H7 were
prompted by the earlier results and written, with their code, before the
new runs, but they were committed to the public repository only
afterwards. Outside readers cannot verify that order, so this is not a
pre-registration.

<!-- prettier-ignore-end -->

The next study should measure two distributions in a real SOC for at least three
months: the time from alert to confirmed ground truth, and the duration and
recurrence of the attacks it confirms. With both, the useful window stops being
a simulation parameter and becomes something a SOC can compute.

# References {.unnumbered}

<!-- prettier-ignore -->
::: {#refs}
:::
