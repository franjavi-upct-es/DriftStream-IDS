<!-- results/tables/tab6_decisions.md -->
Table 6. What the decision rules returned (H5 and H8 are exploratory and have no decision).

| | Claim | Decision | Why |
|:--|:-------------------|:--------|:----------------------|
| H1 | Supervised detection slows one-for-one with D | inconclusive | Held on synthetic drift; on CIC the slope was not significant |
| H2 | Label-free detection ignores D and B | supported | True by construction: the test reads no label |
| H3 | At least 95 % of cases respect the floor | refuted | 93.3 % did; every violation was on CIC traffic |
| H4 | Regret is linear in D; burst gain does not depend on D | not supported | Regret rose with D in E1 and E2, not in E3; bursts rarely acted |
| H6 | Gain is capped by the useful window | supported | No violation in 800 runs; 440 of them could have shown one |
| H7 | A 10 % fast lane recovers over half the cost of delay | not supported | It recovered 30 % (95 % CI 17 to 41 %) |
