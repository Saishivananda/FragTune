# FragTune

[![Tests](https://github.com/Saishivananda/FragTune/actions/workflows/tests.yml/badge.svg)](https://github.com/Saishivananda/FragTune/actions/workflows/tests.yml)

**Workload-aware proactive memory compaction for Linux.**

FragTune is a two-person operating systems course project exploring adaptive control of Linux memory compaction through `vm.compaction_proactiveness`. It combines memory telemetry, fail-closed policy decisions, guarded actuation, an interactive terminal controller, a read-only web dashboard, and reproducible experiments.

## Adaptive policies

| Policy | Decision behavior |
| --- | --- |
| V6 | Weighted benefit/pressure score, hysteresis, three-sample dwell, and compaction-cost brake. |
| V7 | Retains V6 safety gates, escalates quickly on pressure signals, de-escalates slowly, and floors the low mode at the startup setting. |

## Interactive browser demo

Explore FragTune's original dashboard using precomputed, synthetic trajectories produced by its own Python simulator (six workloads and five policies). The static demo supports playback, stepping, speed changes, reset, and scenario/policy selection. It never reads a visitor's kernel or performs sysctl writes. These simulation results are not live or measured benchmark data.

**[Launch the interactive dashboard](https://saishivananda.github.io/FragTune/demo/)** — no installation needed. You can also open the [local demo source](docs/demo/index.html) after cloning the repository; see [the demo guide](docs/demo/README.md).

## Dashboard preview

![FragTune dashboard — V7 closed-loop simulation](docs/figures/dashboard-simulator.png)

*Synthetic simulator demonstration: these are simulated values, not live kernel telemetry or benchmark results.*

## Architecture

```mermaid
flowchart LR
    A[Linux memory telemetry] --> B[Capability and readiness checks]
    B --> C[Telemetry and scoring]
    C --> D[Adaptive V6 or V7 policy]
    D --> E[Guarded optional sysctl actuator]
    D --> F[CLI and read-only dashboard]
    C --> G[Experiment logs and analysis]
    E --> A
```

## Experimental findings

The preserved experiments demonstrate adaptive policy changes and verified sysctl actuation. The bounded five-arm WSL2 evaluation showed a lower observed median latency for V7, but all five arms achieved 100% THP success with zero stalls. These exploratory results do not establish statistically significant superiority; native Linux evaluation under controlled fragmentation pressure remains future work.

![Recorded policy comparison](docs/figures/four_arm_comparison.svg)

See [the final project report](docs/FRAGTUNE_FINAL_PROJECT_REPORT.md) for methodology, results and limitations.

## Safety defaults

Read-only operation is the default; kernel actuation requires explicit `--apply`,
root/writable sysctl permissions, and all five valid score inputs.

## Repository layout

- `src/` — Active controller (`controller_v6.py`, `controller_v7.py`), telemetry, actuator, CLI, web dashboard, workloads, analyzers, and report/plotting scripts (`make_report.py`).
- `tests/` — Active unit and HTTP integration tests (`202` tests).
- `logs/` — Recorded CSV/JSON experiment and monitor logs; local paths are anonymized, numerical results unchanged.
- `docs/` — Architecture (`ARCHITECTURE.md`), viva Q&A (`VIVA_QA.md`), VM runbook (`RUN_ON_VM.md`), sensitivity report (`sensitivity.md`), figures (`figures/`), and evaluation/readiness reports.
- `archive/` — Superseded `v1`–`v5` scripts, legacy tests (`46` tests), preserved for reference. Local backup files are excluded from the clean copy.

## Installation

FragTune runs on Linux, including Ubuntu under WSL2. Use Python 3.10 or newer; the active suite has been verified on Python 3.14 in Ubuntu/WSL2. Native-Linux results may differ from WSL2.

There are no third-party Python dependencies. No package installation or root privileges are required for the default read-only monitoring and dashboard modes.

Open a Linux terminal (on Windows, open Ubuntu via WSL2 rather than PowerShell). With Git installed, clone the project and enter its directory:

```sh
git clone https://github.com/Saishivananda/FragTune.git
cd FragTune
```

Alternatively, download the ZIP from GitHub, extract it, and open a terminal in the extracted repository. Check your environment:

```sh
python3 --version
python3 src/fragtune_cli.py capabilities
python3 src/fragtune_cli.py readiness
```

To open the actual local dashboard, run:

```sh
python3 src/fragtune_cli.py dashboard --host 127.0.0.1 --port 8765
```

Leave the terminal running and open [http://localhost:8765](http://localhost:8765/) in your browser. Select Live mode to see local Linux telemetry. Press Ctrl+C in the terminal to stop the server. The GitHub Pages demo cannot access live telemetry, even on a computer with FragTune installed.

The optional live sysctl actuator and stress experiments are intended for an isolated, backed-up Linux test VM. Follow the [VM runbook](docs/RUN_ON_VM.md) before enabling them.

## Quick start: Terminal Controller & Web Dashboard

Run from the `FragTune/` root directory (Python 3.10+ standard library only):

```sh
# Interactive Terminal Controller menu (option 9 runs V7 read-only)
python3 src/fragtune_cli.py

# Individual CLI subcommands
python3 src/fragtune_cli.py capabilities
python3 src/fragtune_cli.py readiness
python3 src/fragtune_cli.py status
# Default V6 monitor (read-only)
python3 src/fragtune_cli.py monitor --duration-seconds 60 --interval-seconds 5

# V7 monitor (read-only; V6 remains the default)
python3 src/fragtune_cli.py monitor --policy v7 --duration-seconds 60 --interval-seconds 5
python3 src/fragtune_cli.py audit --duration-seconds 30 --interval-seconds 5
python3 src/fragtune_cli.py probe --size-mib 64 --hold-seconds 5
python3 src/fragtune_cli.py analyze

# Launch the Web Dashboard (http://127.0.0.1:8765)
python3 src/fragtune_cli.py dashboard --host 127.0.0.1 --port 8765
# Non-loopback hosts are refused unless --allow-remote is given (the dashboard has no authentication)
# Or with opt-in interval THP-demand & private tracefs compaction-cost scores (requires root for tracefs):
sudo python3 src/fragtune_cli.py dashboard --enable-interval-signals --host 127.0.0.1 --port 8765
```

## Evaluation, figures, sensitivity & tests

```sh
# Five-arm paired benchmark dry-run plan & execution, including adaptive V6 and V7
# (see docs/RUN_ON_VM.md for --stress --apply)
python3 src/run_paired_trials.py
python3 src/analyze_policy_comparison.py
python3 src/plot_results.py
python3 src/sensitivity_analysis.py

# Full active test suite (202 tests; verified on Ubuntu/WSL2) and compile check
PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -q
python3 -m py_compile src/*.py tests/*.py
```

## Continuous integration

The [GitHub Actions workflow](.github/workflows/tests.yml) runs the active unit and HTTP integration suite on Ubuntu with Python 3.14 on pushes and pull requests, and can be run manually. It does not execute privileged kernel-tuning or stress benchmark commands.

## Signal boundaries & safety

- `controller_v6.py` computes a weighted benefit/pressure score (`0.35*pressure + 0.35*high_order_loss + 0.15*low_order_share + 0.15*thp_demand`, summing to `1.0`) and uses `compaction_cost_score >= 60.0` as a **brake** that caps mode escalation at `MEDIUM`.
- `thp_demand_score` and `compaction_cost_score` remain `None` unless `--enable-interval-signals` is explicitly passed; `tracefs` uses a private instance (`/sys/kernel/tracing/instances/fragtune-<uuid>`) and never modifies global trace settings.
- `proactiveness_actuator.py` bounds values (`<= 80`), enforces a configurable cooldown (`--min-change-interval-seconds`, default `60s`, floor `5s`), verifies writes, rolls back on error, and restores the startup setting on exit, `SIGINT`, and `SIGTERM`.

See `docs/ARCHITECTURE.md`, `docs/FRAGTUNE_READINESS_REPORT.md`, `docs/FRAGTUNE_FINAL_PROJECT_REPORT.md`, and `docs/RUN_ON_VM.md` for full details.


## Project contributors

- Sai Shiva Nanda Reddy ([Saishivananda](https://github.com/Saishivananda))
- Challari Teja Prakash
