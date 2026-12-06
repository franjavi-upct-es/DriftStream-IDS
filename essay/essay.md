<!-- essay/essay.md -->

---
title: "Late Labels, Slow Recovery: Verification Latency as the Hidden Floor of Drift Adaptation in Streaming Network Intrusion Detection"
author: "[Author name]{.pending} — Universidad Politécnica de Cartagena"
date: "[Submission date]{.pending}"
abstract: |
  Drift-adaptation methods for machine-learning network intrusion
  detection are evaluated as if analysts labelled traffic as soon as a
  model asks. Security operations centres verify late (delay $D$) and
  little (budget $B$). This essay argues that the delay, not the
  detector, bounds recovery: any label-dependent adaptation needs at
  least $D + (m_a - C)^+/(B\lambda)$ to recover. Pre-registered
  experiments on controlled drift confirm it: supervised detection slows
  by 0.94 s per second of delay and no run beats the floor.
  [Headline E1/E2 regret per hour of delay pending.]{.pending}
  New EU reporting deadlines make verification time a security metric.
lang: en-GB
link-citations: true
---

<!-- Word budget (ROADMAP §7.1): abstract 100 · §1 300 · §2 800 · §3 450 ·
     §4 550 · §5 300 = ≈2,500 words excluding references and tables.
     Every number carries a `src:` comment naming the file it comes from.
     Spans marked {.pending} are results that do not exist yet; the
     build fails with --strict while any remain. -->

# Introduction and Approach

Machine-learning network intrusion detection systems (ML-NIDS) degrade
when traffic and attacks drift, so the literature pairs detectors with
drift adaptation: incremental learning, drift detectors that trigger
retraining, and active learning that spends a labelling budget on the
most informative flows. These methods are tested on streams in which the
ground truth of a queried flow is available as soon as it is requested.
In a security operations centre (SOC) it is not. A label is the outcome
of an analyst validating an alert, a manual task that practitioners
describe as tedious and dominated by false positives
[@alahmadi2022falsepositives]; in Apruzzese's case study analysts triage
alarms daily, not per flow [@apruzzese2026sok]. Labels therefore arrive
late, after a verification delay $D$, and for a small fraction $B$ of the
traffic.

The question is timely because detection time is becoming a legal
deadline. NIS2 requires an early warning within 24 hours and a
notification within 72 hours of becoming aware of a significant incident
[@nis2]; the Cyber Resilience Act's reporting duties have applied since
11 September 2026 [@cra]; and stand-alone high-risk AI systems, which
can include safety components of critical digital infrastructure, must
meet the AI Act's accuracy and robustness requirements from 2 December
2027 [@aiact].

**Research question.** *How much post-drift detection performance can a
streaming flow-based NIDS recover when labels arrive with realistic
delays and under a fixed analyst budget, compared with the
immediate-label assumption of most drift-adaptation studies?*

**Approach.** Sources were filtered to peer-reviewed work from 2021–2026
on drift in security ML, plus the EU legal texts, and synthesised by
idea. The claim is then derived analytically and tested in
pre-registered experiments on synthetic streams, CIC-IDS2017 (corrected
release) [@sharafaldin2018cicids; @liu2022error] and Kyoto 2006+
[@song2011kyoto], replayed through a Kafka–Spark pipeline. Code, data
cards and every run are public at
<https://github.com/franjavi-upct-es/DriftStream-IDS>.

# State of the Art

**Supervised detection and incremental learning.** The most direct
family watches the error rate on newly labelled traffic and retrains
when it rises. Camarda et al. [@camarda2025managing] run an incremental
random forest whose detector compares predictions with the labels of an
actively selected 0.5 % of each batch. They state that detection and
adaptation "assume that ground truth labels become available after a
certain interval", yet in their loop the expert's answer is consumed in
the same step, and they list an unsupervised trigger as future work.
INSOMNIA [@andresini2021insomnia] avoids repeated human labelling
altogether: after a labelled warm-up it pseudo-labels the most uncertain
traces with a nearest-centroid oracle and fine-tunes per window. Its
runtime analysis explicitly assumes that human labels "are available as
soon as the model needs them", and when it pseudo-labels too much (70 %
of a window) its own errors poison the model. In this family, labels
drive *both* detection and adaptation, so any delay is paid twice.

**Unsupervised shift detection with few labels.** A second family
detects drift without labels and asks for them only to adapt. OWAD
[@han2023owad] tests calibrated anomaly scores with a permutation test
and retrains on a small, explained subset; on Kyoto 2006+ it labels
about 10 % of a validation set, roughly 5,000 flows, once a year, and
leaves the timing of detection and data collection to future work.
Mateen [@alotaibi2024mateen] applies a Kolmogorov–Smirnov test to
autoencoder errors and labels 1 % of a shifted batch; its authors note
that manual labelling brings "two key challenges: latency and error
risk". Both decouple *detection* from labels, which is exactly the
property this essay finds decisive.

**Continual and active learning under budgets.** The closest
neighbouring evidence comes from malware detection. Chen et al.
[@chen2023continuous] report an F1 drop from 0.99 to 0.76 within six
months without updates, and recover to about 89 % with 50 analyst
labels per month. The labels are simulated from ground truth available
at the next monthly update, and the authors flag that continuous
learning opens a poisoning channel through the labels themselves.

**Evaluation validity.** Every result above rests on benchmark streams
whose quality is itself contested. A study of 30 top-venue security
papers found pitfalls such as sampling bias, data snooping and
lab-only evaluation to be widespread [@arp2022dos], and the two most
used flow datasets, CIC-IDS2017 and its 2018 successor, contain errors
in attack orchestration, feature generation and labelling that challenge
published findings [@liu2022error]. INSOMNIA and Mateen respond by using
corrected or time-ordered splits; none of the five studies, however,
treats the timing of ground truth as part of validity.

**Newest direction.** Two recent works move evaluation toward
deployment. Mateen is the only NIDS adaptation study in Table 1 that
delays labels at all, by one to ten batches, as a robustness check.
Apruzzese's 2026 systematisation goes further: a NIDS testbed must
reflect the real characteristics of the envisioned deployment, and TPR
and FPR alone can misstate practical utility [@apruzzese2026sok]. It
does not, however, model when ground truth reaches the model.

<!-- include: results/tables/tab1_sota.md -->

Read by idea rather than by author, Table 1 shows one pattern. Budgets
are modelled carefully, from 0.5 % to 70 % of traffic, but *time to
label* is not: four of the five studies make a requested label available
immediately or at the next update, and the fifth treats delay as a
stress test, not as a factor. The stream-learning literature has named
this gap for years: a large share of classification studies rely on
labels arriving immediately after prediction, and evaluation must change
when they do not [@grzenda2020delayed]. Security adds two aggravating
factors: analyst time is the scarcest input of a SOC, and every label
spent on adaptation is an alert not triaged. What the field lacks is
not another adaptation method but a statement of what late labels make
impossible.

# The Bottleneck

**Weak spot 1: an evaluation assumption hides a hard limit.** If labels
are free and instantaneous, recovery speed looks like a property of the
detector or the learner. It is not. After an abrupt drift at $t_0$, no
post-drift label exists before $t_0 + D$, and a token-bucket budget
allows at most $B\lambda s + C$ queries in any $s$ seconds ($\lambda$
flows/s, $C$ saved tokens). A model that needs $m_a$ post-drift labels to
regain oracle-level error therefore cannot recover sooner than

$$\tau_{rec} \;\ge\; D + \frac{(m_a - C)^+}{B\lambda}.$$

Better detectors shorten detection, larger budgets shrink the second
term, and a budget burst can spend only the $C$ labels saved before the
drift, gaining at most $C/(B\lambda)$ seconds. None of them touches $D$.
Detection itself splits the same way: a supervised detector needs $n^*$
post-drift labels from its random share $\rho B$, so its delay is about
$D + n^*/(\rho B\lambda)$, while a label-free test on model scores is
independent of $D$ and $B$ but blind to drift that leaves the scores
unchanged. The cost follows directly: while the model waits, it errs at
the post-drift rate, so each abrupt drift costs about
$\lambda\,\Delta\varepsilon\,D$ more errors than under immediate labels,
where $\Delta\varepsilon$ is the error jump the drift causes. At
10 flows/s, a 5-point jump and a one-hour delay, that is about 1,800
missed or false decisions per drift that no tuning can recover.

**Weak spot 2: the floor is measurable, and it holds.** On controlled
Gaussian drift (4,320 runs) the supervised detector's delay grew by
0.94 s per second of verification delay (95 % CI 0.83–1.04), as the
model predicts, with a median prediction error of 12 %
<!-- src: results/aggregated/e0_report.json#H1 (calibration v1; re-run with v2 pending) -->.
The label-free KS detector's delay was identical across all delays and
budgets, and it never fired on a pure concept change that it cannot see
<!-- src: e0_report.json#H2 -->. Every label-dependent recovery stayed at
or above the floor, and the predicted recovery time was within a median
3.3 % of the observed one
<!-- src: e0_report.json#H3; 29 % of runs censored, counted as passing -->.
Regret grew linearly with $D$ ($R^2 = 0.95$)
<!-- src: e0_report.json#H4a -->. On real traffic, [E1/E2: regret per
hour of delay on CIC-IDS2017 and Kyoto 2006+, Table 2]{.pending}.

![Predicted vs. observed detection delay (a) and recovery time (b) on
controlled drift (E0).](results/figures/fig1_theory_vs_empirical.pdf){#fig:theory width=100%}

<!-- include: results/tables/tab2_regret_DxB.md -->

**Weak spot 3: the data and the label unit flatter the models.** The
benchmark datasets themselves contain labelling and construction errors
[@liu2022error], and SOCs label *alerts*, not individual flows
[@alahmadi2022falsepositives]. Flow-level labels after a delay are thus
an optimistic proxy: real verification is slower and noisier than
simulated here, so the floor measured in this study is a lower bound on
the operational one.

**The gap.** No adaptation strategy that waits for labels can recover
faster than the verification pipeline that produces them, and current
evaluations, by granting labels on request, cannot show it.

# Future Prognosis

**Drivers.** Three dated catalysts tie the gap to obligations. NIS2's
24-hour clock starts at awareness [@nis2], so a model that needs $D$
hours to recover from a drift postpones awareness of the attacks that
caused it. CRA reporting of actively exploited vulnerabilities has
applied since 11 September 2026, with the full regime from 11 December
2027 [@cra]. Under the AI Act as amended by the Digital Omnibus, an
ML-NIDS used as a safety component of critical digital infrastructure
may be high-risk (Annex III, point 2), which would make documented
accuracy, robustness and post-market monitoring mandatory from
2 December 2027 [@aiact]; whether a given NIDS falls in scope must be
argued case by case, not assumed. Behind all three lies the same scarce
input: analyst time, already consumed by false positives
[@alahmadi2022falsepositives], is what sets both $D$ and $B$.

**Outlook, 3–5 years.** Three developments follow from the gap, each
with an observable indicator.

1. *Delay- and budget-aware evaluation becomes expected.* By 2030, NIDS
   adaptation papers at top venues will report performance as a function
   of $(D, B)$ rather than with labels on request, as Apruzzese's
   deployment-faithful testbeds demand; the indicator is the share of
   such papers whose evaluation sections or artefacts vary label delay.
2. *Label-free detection plus validated promotion becomes the default
   MLOps pattern*, because only detection can escape $D$, while
   adaptation still pays it. The indicator is whether NIDS products
   document drift monitoring and model-change approval as part of
   AI Act and ISO/IEC 42001 conformity. [E4: measured cost of the
   promotion gate and gain of budget bursts against the bound
   $C/(B\lambda)$]{.pending}
3. *LLM-assisted triage shortens $D$ but adds label noise*, turning the
   delay–noise trade-off into the next evaluation axis; the indicator is
   reported label-error rates next to triage times.

Deployment adds its own latency on top of $D$: models in production are
updated in micro-batches. The Kafka–Spark replay quantifies this
deployment gap: [E5/E6: parity with the simulator at a 1 s trigger, gap
at 5 s and 30 s, and throughput]{.pending}.

**Actionable takeaways.** First, report detection performance as a
function of verification delay and budget, in research and in vendor
evaluations, never as a single score. Second, treat analyst
verification time as a security KPI alongside detection metrics,
because it is a lower bound on model recovery. Third, invest in
label-free drift detection and gate model promotions; saving budget for
bursts helps only up to the saved amount.

# Conclusion

Recovery is bounded by verification, not by learning. No
label-dependent adaptation recovers in less than
$D + (m_a - C)^+/(B\lambda)$, so the verification delay acts as an
additive floor that better detectors, larger budgets and budget bursts
cannot remove; only label-free detection and shorter verification can.
Compared with the immediate-label assumption, the difference is not a
small correction: every drift is paid for with roughly
$\lambda\,\Delta\varepsilon\,D$ extra errors, a cost that grows
linearly with the delay and that published evaluations set to zero by
construction. On controlled drift the bound held in every run, and
supervised detection slowed almost one-for-one with the delay.
[E1/E2: share of oracle performance recovered and excess errors per
1,000 flows at realistic delays, compared with immediate
labels]{.pending}

The evidence has limits. The controlled streams are synthetic, the real
datasets are dated laboratory and honeypot traffic, and flow-level
labels are kinder than alert-level verification, so the measured floor
is optimistic. These limits point in one direction: in a real SOC the
delay term can only be larger.

The next study should therefore measure the label-delay distribution of
a real SOC, from alert to confirmed ground truth, for at least three
months, and re-run this grid with that empirical distribution instead of
constant and log-normal delays.

# References {.unnumbered}

::: {#refs}
:::
