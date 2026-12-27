# Latest Paired Evaluation Summary (`paired_trials_20261124_203957_499752_460.json`)

## Per-Arm Metrics

| Arm | Trials | THP Success Rate | Latency Median (min-max ms) | Total compact_stall | Compaction CPU Median (s) | Mode Changes | Kernel Writes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| static-0 | 8 | 45.9% | 227.52 (188.63-307.16) | 5169 | 0.078 (0.068-0.089) | 0 | 0 |
| static-default | 8 | 68.4% | 218.62 (151.27-253.01) | 4036 | 0.077 (0.064-0.086) | 0 | 0 |
| static-80 | 8 | 87.8% | 142.995 (116.55-262.19) | 1894 | 0.076 (0.064-0.086) | 0 | 0 |
| adaptive | 8 | 56.4% | 240.895 (192.5-284.26) | 4516 | 0.147 (0.13-0.167) | 8 | 8 |

## Paired Statistical Tests vs `static-default` (Holm-Bonferroni + 95% Bootstrap CI)

| Arm vs static-default | Metric | n | Median Diff [95% Bootstrap CI] | Effect (r_rb) | p (raw) | p (Holm) | Sig (Holm<0.05) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | :---: |
| static-0 | latency_ms | 8 | +11.21 [-12.57, +83.72] | 0.4444 | 0.3125 | 1.0 | no |
| static-0 | thp_success_rate | 8 | -0.0572 [-0.3495, -0.0325] | -0.9444 | 0.015625 | 0.125 | no |
| static-0 | compaction_cpu_seconds | 8 | -0.0007 [-0.0081, +0.0129] | -0.0556 | 0.945312 | 1.0 | no |
| static-80 | latency_ms | 8 | -79.56 [-92.5, +9.94] | -0.5 | 0.25 | 1.0 | no |
| static-80 | thp_success_rate | 8 | +0.1781 [-0.0963, +0.6179] | 0.6111 | 0.148438 | 1.0 | no |
| static-80 | compaction_cpu_seconds | 8 | +0.0012 [-0.0107, +0.0077] | -0.1111 | 0.84375 | 1.0 | no |
| adaptive | latency_ms | 8 | +20.84 [-21.3, +74] | 0.4444 | 0.3125 | 1.0 | no |
| adaptive | thp_success_rate | 8 | -0.0215 [-0.3306, +0.0748] | -0.2222 | 0.640625 | 1.0 | no |
| adaptive | compaction_cpu_seconds | 8 | +0.0698 [+0.0613, +0.0808] | 1.0 | 0.007812 | 0.070308 | no |
