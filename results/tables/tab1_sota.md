<!-- results/tables/tab1_sota.md -->
Table 1. Drift adaptation for NIDS (and one neighbouring security domain): how each study makes labels available.

| Study | Approach | Data (span) | Label availability | Budget | Delay modelled | Headline result |
|---|---|---|---|---|---|---|
| INSOMNIA (AISec 2021) | Windowed fine-tuning; active learning + pseudo-labels | CICIDS2017 (refined), 5 days; 28 windows of 50k | Human labels at start only; then pseudo-labels | Top 20/50/70 % uncertain per window | No; update latency only | F1 80.9 % (σ = 50 %) |
| OWAD (NDSS 2023) | Unsupervised shift test + explained, regularised retraining | Kyoto 2006+ 2011-15; BGL; LANL | On request, from the validation set | 1-100 % (10 % for NID ≈ 5k flows/yr) | No | LogAD F 0.82 vs 0.74 (no update) |
| Chen et al. (USENIX Sec 2023) | Monthly active learning, contrastive encoder (Android malware) | APIGraph 2012-18; AndroZoo 2019-21 | Ground truth at the next monthly update | 50-400 samples/month (50 ≈ 1 %) | No | ≈ 89 % F1 at 50/month; 0.76 after 6 months without updates |
| Mateen (RAID 2024) | KS shift test on AE errors + adaptive ensemble | IDS17, IDS18, Kitsune; 50k batches | Immediate; delayed n = 1/5/10 batches in one test | 1 % of a shifted batch (0.5-10 %) | Robustness test only | IDS17 F1 92.2 vs 88.1 (no update) |
| Camarda et al. (ITASEC 2025) | Online RF; error-rate detector on actively labelled records | KDD Cup'99; batches of 10k | In the same step (expert feedback) | 0.5 % of records per batch | No | F1 99.1 % at 0.5 % labels |
| This work (DriftStream-IDS) | Analytic floor + simulator + Kafka-Spark replay | CIC-IDS2017 (CNS 2022), Kyoto 2006+ 2007-09; synthetic | After delay D (constant or log-normal) | Token bucket, B = 0.1-20 % | Yes: D = 0-7 days, crossed with B and attack duration | See §3 and Table 2 |
