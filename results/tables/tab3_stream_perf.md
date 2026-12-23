<!-- results/tables/tab3_stream_perf.md -->
Table 3. Stream testbed throughput and latency (E6).

| Partitions | Trigger (s) | Scorer | Flows/s | Score p50 / p95 / p99 (ms) | E2E p95 (ms) | Bottleneck |
|---------:|----------:|-------------|------:|--------------------------|-----------:|----------|
| 1 | 1 | foreach_batch | 7735 | 8402 / 10469 / 10543 | 10681 | scorer |
| 1 | 1 | map_in_pandas | 9526 | 5207 / 7626 / 7678 | 7904 | scorer |
| 1 | 5 | foreach_batch | 7485 | 11413 / 12231 / 12298 | 12623 | scorer |
| 1 | 5 | map_in_pandas | 8032 | 7541 / 9628 / 9691 | 9964 | scorer |
| 3 | 1 | foreach_batch | 9051 | 8393 / 9271 / 9340 | 9982 | scorer |
| 3 | 1 | map_in_pandas | 11552 | 4638 / 6250 / 6443 | 6812 | scorer |
| 3 | 5 | foreach_batch | 7672 | 10390 / 11383 / 11454 | 12320 | scorer |
| 3 | 5 | map_in_pandas | 10241 | 5203 / 6776 / 6945 | 6939 | scorer |
| 6 | 1 | foreach_batch | 7913 | 9669 / 10459 / 10528 | 11207 | scorer |
| 6 | 1 | map_in_pandas | 9996 | 4691 / 7165 / 7385 | 7363 | scorer |
| 6 | 5 | foreach_batch | 9109 | 6258 / 9498 / 9577 | 9885 | scorer |
| 6 | 5 | map_in_pandas | 9664 | 7224 / 9122 / 9333 | 9888 | scorer |
