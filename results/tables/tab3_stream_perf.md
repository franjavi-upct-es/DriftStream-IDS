<!-- results/tables/tab3_stream_perf.md -->
Table 3. Stream testbed throughput and latency (E6).

| Partitions | Trigger (s) | Scorer | Flows/s | Score p50 / p95 / p99 (ms) | E2E p95 (ms) | Bottleneck |
|---:|---:|---|---:|---|---:|---|
| 1 | 1 | foreach_batch | 8769 | 7124 / 9972 / 10043 | 10246 | scorer |
| 1 | 1 | map_in_pandas | 10213 | 5217 / 7185 / 7245 | 7535 | scorer |
| 1 | 5 | foreach_batch | 7504 | 10630 / 11445 / 11517 | 11891 | scorer |
| 1 | 5 | map_in_pandas | 8215 | 7470 / 9484 / 9595 | 9879 | scorer |
| 3 | 1 | foreach_batch | 8352 | 8105 / 10445 / 10515 | 10731 | scorer |
| 3 | 1 | map_in_pandas | 10259 | 3908 / 7211 / 7440 | 7467 | scorer |
| 3 | 5 | foreach_batch | 8033 | 6808 / 10165 / 10240 | 10633 | scorer |
| 3 | 5 | map_in_pandas | 10240 | 4857 / 7613 / 8314 | 7848 | scorer |
| 6 | 1 | foreach_batch | 8191 | 6466 / 10014 / 10086 | 10507 | scorer |
| 6 | 1 | map_in_pandas | 11758 | 3990 / 6167 / 6398 | 6309 | scorer |
| 6 | 5 | foreach_batch | 6428 | 12970 / 13775 / 13846 | 14975 | scorer |
| 6 | 5 | map_in_pandas | 8922 | 5966 / 8773 / 9011 | 8935 | scorer |
