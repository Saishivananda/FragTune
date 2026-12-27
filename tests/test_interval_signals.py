"""Tests for interval_signals.py and fragmentation_workload.py."""

import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fragmentation_workload as fw
from fragmentation_workload import run_fragmentation_workload
from interval_signals import (
    TracefsCompactionSampler,
    compute_thp_demand_score,
    parse_compaction_stall_seconds,
)


class TestIntervalSignalsAndWorkload(unittest.TestCase):
    def test_thp_demand_score_zero_when_no_events(self):
        prev = {
            "thp_fault_alloc": 100,
            "thp_fault_fallback": 5,
            "thp_collapse_alloc": 10,
            "thp_collapse_alloc_failed": 0,
        }
        self.assertEqual(compute_thp_demand_score(prev, dict(prev)), 0.0)

    def test_thp_demand_score_rejects_counter_reset_or_missing(self):
        prev = {
            "thp_fault_alloc": 100,
            "thp_fault_fallback": 5,
            "thp_collapse_alloc": 10,
            "thp_collapse_alloc_failed": 0,
        }
        curr_reset = dict(prev, thp_fault_alloc=50)
        self.assertIsNone(compute_thp_demand_score(prev, curr_reset))
        self.assertIsNone(compute_thp_demand_score(None, prev))

    def test_thp_demand_score_increases_with_fallbacks(self):
        prev = {
            "thp_fault_alloc": 100,
            "thp_fault_fallback": 0,
            "thp_collapse_alloc": 0,
            "thp_collapse_alloc_failed": 0,
        }
        curr = {
            "thp_fault_alloc": 110,
            "thp_fault_fallback": 10,
            "thp_collapse_alloc": 0,
            "thp_collapse_alloc_failed": 0,
        }
        score = compute_thp_demand_score(prev, curr)
        self.assertIsNotNone(score)
        self.assertGreater(score, 40.0)
        self.assertLessEqual(score, 100.0)

    def test_parse_compaction_stall_seconds_handles_interleaved_pids_and_spaces(self):
        trace = (
            "   Thread Pool-123 [000] ..... 100.000000: mm_compaction_begin: zone_start=0\n"
            "   kcompactd0-56   [001] ..... 100.050000: mm_compaction_begin: zone_start=0\n"
            "   Thread Pool-123 [000] ..... 100.250000: mm_compaction_end: status=1\n"
            "   kcompactd0-56   [001] ..... 100.150000: mm_compaction_end: status=1\n"
        )
        self.assertAlmostEqual(parse_compaction_stall_seconds(trace), 0.35, places=6)

    def test_tracefs_sampler_private_instance_and_validates_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "instances").mkdir()
            orig_mkdir = Path.mkdir

            def fake_mkdir(self_path, *args, **kwargs):
                orig_mkdir(self_path, *args, **kwargs)
                if self_path.parent == root / "instances":
                    for ev in ("mm_compaction_begin", "mm_compaction_end"):
                        (self_path / "events" / "compaction" / ev).mkdir(parents=True)

            with patch.object(Path, "mkdir", fake_mkdir):
                sampler = TracefsCompactionSampler(tracing_root=root)
                self.assertTrue(sampler.start())
                inst = sampler.instance
                self.assertIsNotNone(inst)
                self.assertEqual((inst / "trace_clock").read_text().strip(), "global")
                self.assertIsNone(sampler.sample_cost_score(math.nan))
                self.assertIsNone(sampler.sample_cost_score(0.0))

                (inst / "trace").write_text(
                    "# entries-in-buffer/entries-written: 2/2   #P:4\n"
                    "   python3-123 [000] ..... 10.000000: mm_compaction_begin: x=1\n"
                    "   python3-123 [000] ..... 10.100000: mm_compaction_end: x=1\n",
                    encoding="utf-8",
                )
                score = sampler.sample_cost_score(2.0)
                self.assertAlmostEqual(score, 25.0, places=2)

                import shutil
                orig_rmdir = Path.rmdir
                def fake_rmdir(self_path):
                    if self_path == inst:
                        shutil.rmtree(self_path)
                    else:
                        orig_rmdir(self_path)
                with patch.object(Path, "rmdir", fake_rmdir):
                    sampler.stop()
                self.assertFalse(inst.exists())

    def test_bounded_fragmentation_workload_runs_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = run_fragmentation_workload(
                total_mib=16,
                chunk_kib=64,
                thp_mib=4,
                hold_seconds=0.0,
                log_dir=Path(tmp),
            )
            self.assertFalse(res["kernel_interfaces_written"])
            self.assertIsNotNone(res["thp_allocation_latency_ms"])
            self.assertTrue(Path(res["log_file"]).is_file())

    def test_fragmentation_workload_rejects_out_of_bounds_hold_and_handles_reset(self):
        with self.assertRaises(ValueError):
            run_fragmentation_workload(total_mib=16, thp_mib=4, hold_seconds=99.0, log_dir=None)

        seq = [
            {"thp_fault_alloc": 100, "thp_fault_fallback": 10},
            {"thp_fault_alloc": 50, "thp_fault_fallback": 12},
        ]
        with patch.object(fw, "_read_vmstat", side_effect=seq):
            res = run_fragmentation_workload(total_mib=16, thp_mib=4, hold_seconds=0.0, log_dir=None)
        self.assertIsNone(res["vmstat_deltas"]["thp_fault_alloc"])
        self.assertEqual(res["vmstat_deltas"]["thp_fault_fallback"], 2)



    def test_stress_workload_refuses_swap_and_low_mem_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "meminfo"
            mem.write_text("MemTotal: 4000000 kB\nMemAvailable: 2000000 kB\nSwapTotal: 1024 kB\n")
            with self.assertRaisesRegex(RuntimeError, "swap is enabled"):
                fw.run_stress_fragmentation_workload(meminfo_path=mem, log_dir=None)

            mem.write_text("MemTotal: 4000000 kB\nMemAvailable: 400000 kB\nSwapTotal: 0 kB\n")
            with self.assertRaisesRegex(RuntimeError, "MemAvailable"):
                fw.run_stress_fragmentation_workload(meminfo_path=mem, log_dir=None)

    def test_stress_workload_aborts_when_available_below_10_pct(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "meminfo"
            # Start healthy (1000 MiB avail / 2000 MiB total), then drop below 10% (150 MiB)
            mem.write_text("MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\nSwapTotal: 0 kB\n")
            class FakeMap:
                def __init__(self, size):
                    self.buf = bytearray(size)
                def madvise(self, *args): pass
                def __setitem__(self, idx, val): pass
                def close(self): pass
            calls = [0]
            orig_below = fw._below_abort_threshold
            def fake_below(total_mib, path):
                calls[0] += 1
                return calls[0] >= 1
            with patch.object(fw.mmap, "mmap", return_value=FakeMap(8192)), \
                 patch.object(fw, "_below_abort_threshold", side_effect=fake_below):
                res = fw.run_stress_fragmentation_workload(
                    stress_fraction=0.20, thp_mib=4, hold_seconds=0.0, log_dir=None, meminfo_path=mem
                )
            self.assertTrue(res["aborted"])
            self.assertIn("10%", res["aborted_reason"])

    def test_mixed_workload_runs_cycles_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "meminfo"
            mem.write_text("MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\nSwapTotal: 0 kB\n", encoding="utf-8")
            created = []
            closed = []

            class FakeMap:
                def __init__(self, size):
                    self.size = size
                    created.append(self)

                def madvise(self, *args):
                    pass

                def __setitem__(self, idx, val):
                    pass

                def close(self):
                    closed.append(self)

            vmstat_seq = [
                {
                    "thp_fault_alloc": 100,
                    "thp_fault_fallback": 10,
                    "compact_stall": 2,
                    "compact_success": 1,
                    "compact_fail": 0,
                    "compact_migrate_scanned": 50,
                    "compact_free_scanned": 60,
                },
                {
                    "thp_fault_alloc": 120,
                    "thp_fault_fallback": 15,
                    "compact_stall": 5,
                    "compact_success": 3,
                    "compact_fail": 1,
                    "compact_migrate_scanned": 150,
                    "compact_free_scanned": 180,
                },
            ]
            with patch.object(fw.mmap, "mmap", side_effect=lambda _fd, sz, *_a: FakeMap(sz)), \
                 patch.object(fw.mmap, "MADV_DONTNEED", 4, create=True), \
                 patch.object(fw, "_read_vmstat", side_effect=vmstat_seq):
                res = fw.run_mixed_fragmentation_workload(
                    stress_fraction=0.50,
                    thp_mib=4,
                    quiet_seconds=0.0,
                    hold_seconds=0.0,
                    cycles=2,
                    log_dir=Path(tmp),
                    meminfo_path=mem,
                )

            self.assertEqual(res["mode"], "mixed")
            self.assertFalse(res["kernel_interfaces_written"])
            self.assertFalse(res["aborted"])
            self.assertEqual(len(res["cycles"]), 2)
            self.assertIsNotNone(res["thp_allocation_latency_ms"])
            self.assertEqual(res["vmstat_deltas"]["thp_fault_alloc"], 20)
            self.assertEqual(res["vmstat_deltas"]["thp_fault_fallback"], 5)
            self.assertEqual(res["vmstat_deltas"]["compact_stall"], 3)
            self.assertTrue(Path(res["log_file"]).is_file())
            self.assertEqual(len(closed), len(created))
            self.assertEqual(len(created), 4)  # 2 cycles x (frag_map + thp_map)

    def test_mixed_workload_refuses_swap_and_low_mem_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "meminfo"
            mem.write_text("MemTotal: 4000000 kB\nMemAvailable: 2000000 kB\nSwapTotal: 512 kB\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "swap is enabled"):
                fw.run_mixed_fragmentation_workload(meminfo_path=mem, log_dir=None)

            mem.write_text("MemTotal: 4000000 kB\nMemAvailable: 400000 kB\nSwapTotal: 0 kB\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "MemAvailable"):
                fw.run_mixed_fragmentation_workload(meminfo_path=mem, log_dir=None)

    def test_mixed_workload_aborts_when_available_below_10_pct_during_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "meminfo"
            mem.write_text("MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\nSwapTotal: 0 kB\n", encoding="utf-8")
            calls = [0]

            def fake_below(_total, _path):
                calls[0] += 1
                return calls[0] >= 2  # healthy before sleep, drops below 10% during quiet phase

            with patch.object(fw, "_below_abort_threshold", side_effect=fake_below):
                res = fw.run_mixed_fragmentation_workload(
                    stress_fraction=0.20,
                    thp_mib=4,
                    quiet_seconds=0.0,
                    hold_seconds=0.0,
                    cycles=2,
                    log_dir=None,
                    meminfo_path=mem,
                )
            self.assertTrue(res["aborted"])
            self.assertIn("10%", res["aborted_reason"])
            self.assertEqual(res["cycles"], [])

    def test_mixed_workload_phase_a_quiet_activity_cleans_up_and_aborts(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "meminfo"
            mem.write_text("MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\nSwapTotal: 0 kB\n", encoding="utf-8")
            created = []
            closed = []

            class FakeMap:
                def __init__(self, size):
                    self.size = size
                    created.append(self)

                def madvise(self, *args):
                    pass

                def __setitem__(self, idx, val):
                    pass

                def close(self):
                    closed.append(self)

            with patch.object(fw.mmap, "mmap", side_effect=lambda _fd, sz, *_a: FakeMap(sz)), \
                 patch.object(fw.mmap, "MADV_DONTNEED", 4, create=True), \
                 patch.object(fw.time, "monotonic", side_effect=[0.0, 0.0, 0.1, 0.5, 16.0, 16.0, 16.1, 16.2, 16.3]), \
                 patch.object(fw.time, "sleep", return_value=None), \
                 patch.object(fw, "_read_vmstat", return_value={"thp_fault_alloc": 10, "thp_fault_fallback": 0, "compact_stall": 0}):
                res = fw.run_mixed_fragmentation_workload(
                    stress_fraction=0.50,
                    thp_mib=4,
                    quiet_seconds=15.0,
                    hold_seconds=0.0,
                    cycles=1,
                    log_dir=None,
                    meminfo_path=mem,
                )

            self.assertFalse(res["aborted"])
            self.assertEqual(res["configuration"]["phase_a_quiet_mib"], 15)
            self.assertEqual(len(res["cycles"]), 1)
            self.assertEqual(res["cycles"][0]["phase_a_quiet_mib"], 15)
            self.assertEqual(len(created), 3)  # Phase A non-THP map + Phase B frag_map + thp_map
            self.assertEqual(len(closed), 3)

            # Abort mid-Phase A still closes Phase A mapping
            created.clear()
            closed.clear()
            calls = [0]

            def fake_below(_tot, _path):
                calls[0] += 1
                return calls[0] >= 2  # healthy before loop, drops <10% on first Phase A slice

            with patch.object(fw.mmap, "mmap", side_effect=lambda _fd, sz, *_a: FakeMap(sz)), \
                 patch.object(fw.time, "monotonic", side_effect=[0.0, 0.0, 0.1, 0.2]), \
                 patch.object(fw, "_below_abort_threshold", side_effect=fake_below):
                res_abort = fw.run_mixed_fragmentation_workload(
                    stress_fraction=0.50,
                    thp_mib=4,
                    quiet_seconds=15.0,
                    hold_seconds=0.0,
                    cycles=1,
                    log_dir=None,
                    meminfo_path=mem,
                )
            self.assertTrue(res_abort["aborted"])
            self.assertIn("10%", res_abort["aborted_reason"])
            self.assertEqual(len(closed), len(created))

    def test_mixed_workload_rejects_bad_params_and_mutually_exclusive_cli(self):
        with self.assertRaises(ValueError):
            fw.run_mixed_fragmentation_workload(quiet_seconds=99.0, log_dir=None)
        with self.assertRaises(ValueError):
            fw.run_mixed_fragmentation_workload(cycles=0, log_dir=None)
        with self.assertRaises(ValueError):
            fw.run_mixed_fragmentation_workload(cycles=True, log_dir=None)
        with self.assertRaises(SystemExit):
            fw.main(["--mixed", "--stress"])

if __name__ == "__main__":
    unittest.main()
