# FragTune Weight, Threshold & Signal-Ablation Sensitivity Analysis

Replays recorded `controller_v6_observe_20261124_*.csv` logs (matched `32` files: `8` with all 5 valid V6 inputs, `24` skipped because pre-T1 static/read-only runs omitted `--enable-interval-signals`).

## Aggregate Summary (+/-20% Perturbations & Drop-One-Signal Ablation)

| Perturbation / Ablation | Files | Valid Samples | Total Mode Changes | LOW | MEDIUM | HIGH | Differing vs Baseline |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `pressure_weight_+20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `pressure_weight_-20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `loss_weight_+20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `loss_weight_-20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `thresholds_+20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `thresholds_-20%` | 8 | 151 | 8 | 126 | 58 | 0 | 1 (0.5%) |
| `cost_brake_+20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `cost_brake_-20%` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `drop_pressure` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `drop_high_order_loss` | 8 | 151 | 8 | 111 | 73 | 0 | 16 (8.7%) |
| `drop_low_order_share` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `drop_thp_demand` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |
| `drop_compaction_cost_brake` | 8 | 151 | 8 | 127 | 57 | 0 | 0 (0.0%) |

## Per-Log Replay Details

| Log File | Start Mode | Valid Samples | Perturbation | Mode Changes | Mode Counts |
| --- | --- | ---: | --- | ---: | --- |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `baseline` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `loss_weight_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `loss_weight_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `thresholds_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `thresholds_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `cost_brake_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `cost_brake_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `drop_pressure` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `drop_low_order_share` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `drop_thp_demand` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201234_863900_465.csv` | MEDIUM | 18 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201425_075955_469.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_201900_509824_536.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 10, 'LOW': 13}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 10, 'LOW': 13}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202430_982022_555.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_202716_264390_564.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203001_552379_571.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203532_029633_583.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `baseline` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `pressure_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `pressure_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `loss_weight_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `loss_weight_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `thresholds_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `thresholds_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `cost_brake_+20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `cost_brake_-20%` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `drop_pressure` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `drop_high_order_loss` | 1 | `{'MEDIUM': 9, 'LOW': 14}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `drop_low_order_share` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `drop_thp_demand` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
| `controller_v6_observe_20261124_203722_265986_587.csv` | MEDIUM | 19 | `drop_compaction_cost_brake` | 1 | `{'MEDIUM': 6, 'LOW': 17}` |
