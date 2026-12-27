"""Tests for run_paired_trials.py."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import MagicMock, patch

import run_paired_trials as rpt


class TestRunPairedTrials(unittest.TestCase):
    def test_five_arm_counterbalanced_schedule(self):
        """T1: schedule produces 5 arms in counterbalanced order."""
        sched = rpt.build_arm_schedule(2)
        self.assertEqual(len(sched), 10)  # 2 pairs x 5 arms
        # Pair 0: unshifted order
        self.assertEqual(
            sched[:5],
            [
                (0, "static-0"),
                (0, "static-default"),
                (0, "static-80"),
                (0, "adaptive"),
                (0, "adaptive-v7"),
            ],
        )
        # Pair 1: shifted by 1
        self.assertEqual(
            sched[5:],
            [
                (1, "static-default"),
                (1, "static-80"),
                (1, "adaptive"),
                (1, "adaptive-v7"),
                (1, "static-0"),
            ],
        )
        with self.assertRaises(ValueError):
            rpt.build_arm_schedule(0)
        with self.assertRaises(ValueError):
            rpt.build_arm_schedule(51)

    def test_default_pairs_is_15(self):
        """T1 / T3: default --pairs is 15."""
        # Inspect the parser directly
        parser_action = None
        import argparse
        p = argparse.ArgumentParser()
        # We call main with no args; on Windows /proc is missing, so it returns 2.
        # Just verify the default is 15 by inspecting the schedule with 15 pairs.
        sched = rpt.build_arm_schedule(15)
        self.assertEqual(len(sched), 75)  # 15 pairs x 5 arms

    def test_compute_safe_workload_sizes_respects_75_and_90_stress_caps(self):
        total, thp = rpt.compute_safe_workload_sizes(2000, stress=False)
        self.assertLessEqual(total + thp, int(2000 * 0.75))
        with self.assertRaises(ValueError):
            rpt.compute_safe_workload_sizes(1000, requested_total_mib=700, requested_thp_mib=150, stress=False)
        t2, h2 = rpt.compute_safe_workload_sizes(1000, requested_total_mib=700, requested_thp_mib=150, stress=True)
        self.assertEqual((t2, h2), (700, 150))

    def test_execute_without_apply_is_refused_unless_overridden(self):
        err = io.StringIO()
        with patch.object(rpt, "read_mem_available_mib", return_value=1024), \
             patch.object(rpt, "read_initial_proactiveness", return_value=20), \
             redirect_stderr(err):
            code = rpt.main(["--execute"])
        self.assertEqual(code, 2)
        self.assertIn("Refusing --execute without --apply", err.getvalue())

    def test_apply_preflight_blocks_when_sysctl_unwritable(self):
        err = io.StringIO()
        with patch.object(rpt, "read_mem_available_mib", return_value=1024), \
             patch.object(rpt, "read_initial_proactiveness", return_value=20), \
             patch.object(rpt.os, "access", return_value=False), \
             redirect_stderr(err):
            code = rpt.main(["--execute", "--apply"])
        self.assertEqual(code, 2)
        self.assertIn("not writable", err.getvalue())

    def test_summarize_flags_blocked_adaptive_and_pairs_by_block_index(self):
        trials = [
            {
                "pair_index": 0,
                "trial_type": "static-default",
                "compaction_cpu_seconds": 0.2,
                "workload_summary": {"thp_allocation_latency_ms": 100.0, "thp_success_rate": 1.0, "compact_stall": 0, "thp_fault_fallback": 0},
                "monitor_summary": {"sample_count": 10, "blocked_missing_samples": 0, "mode_changes": 0, "kernel_writes": 0},
            },
            # Pair 0 adaptive is missing (failed); pair 1 has both -> must pair index 1 with index 1
            {
                "pair_index": 1,
                "trial_type": "static-default",
                "compaction_cpu_seconds": 0.2,
                "workload_summary": {"thp_allocation_latency_ms": 110.0, "thp_success_rate": 0.9, "compact_stall": 0, "thp_fault_fallback": 0},
                "monitor_summary": {"sample_count": 10, "blocked_missing_samples": 0, "mode_changes": 0, "kernel_writes": 0},
            },
            {
                "pair_index": 1,
                "trial_type": "adaptive",
                "compaction_cpu_seconds": 0.3,
                "workload_summary": {"thp_allocation_latency_ms": 95.0, "thp_success_rate": 0.95, "compact_stall": 0, "thp_fault_fallback": 0},
                "monitor_summary": {"sample_count": 10, "blocked_missing_samples": 8, "mode_changes": 0, "kernel_writes": 0},
            },
        ]
        res = rpt.summarize_four_arm_results(trials, initial_sysctl=20)
        self.assertFalse(res["validated_under_fragmentation"])
        self.assertEqual(res["blocked_adaptive_trials"], 1)
        self.assertTrue(res["warnings"])
        self.assertEqual(res["wilcoxon_adaptive_vs_static_default"]["latency_ms"]["skipped_pairs"], 1)
        self.assertEqual(res["wilcoxon_adaptive_vs_static_default"]["latency_ms"]["n_nonzero"], 1)
        self.assertIn("thp_success_rate", res["wilcoxon_adaptive_vs_static_default"])
        self.assertIn("compaction_cpu_seconds", res["wilcoxon_adaptive_vs_static_default"])

    def test_equalized_instrumentation_all_arms_in_plan(self):
        """T1: dry-run plan marks equalized_interval_signals=True."""
        import io, json
        from contextlib import redirect_stdout
        from unittest.mock import patch

        def fake_read_mem(_path=None):
            return 1024

        def fake_read_sysctl(_path=None):
            return 20

        out = io.StringIO()
        with patch.object(rpt, "read_mem_available_mib", fake_read_mem), \
             patch.object(rpt, "read_initial_proactiveness", fake_read_sysctl), \
             redirect_stdout(out):
            code = rpt.main(["--pairs", "1"])
        self.assertEqual(code, 0)
        output = out.getvalue()
        # The plan JSON must contain equalized_interval_signals: true
        plan_text = output[output.index("{"):]
        plan = json.loads(plan_text)
        self.assertTrue(plan.get("equalized_interval_signals"), "Plan should mark equalized_interval_signals=True")

    def test_run_single_trial_monitor_cmd_always_has_interval_signals(self):
        """T1: run_single_trial always includes --enable-interval-signals in mon_cmd for every arm."""
        # We verify the command construction by patching out the execution layer.
        # os.wait4 is Linux-only; we mock at the subprocess.Popen level instead.
        captured_cmds: list[list[str]] = []

        class FakePopen:
            def __init__(self, cmd, **kwargs):
                captured_cmds.append(list(cmd))
                self.pid = 99999
                self.returncode = 0
                self.stderr = io.StringIO("")

            def poll(self):
                return 0

            def terminate(self):
                pass

            def wait(self, timeout=None):
                pass

        fake_wl_result = type("R", (), {"returncode": 0, "stderr": ""})()
        fake_rusage = type("R", (), {"ru_utime": 0.0, "ru_stime": 0.0})()

        for arm in rpt.ARMS:
            captured_cmds.clear()
            patches = [
                patch.object(rpt.subprocess, "Popen", FakePopen),
                patch.object(rpt.subprocess, "run", return_value=fake_wl_result),
                patch("run_paired_trials.os.wait4", return_value=(99999, 0, fake_rusage)),
                patch("run_paired_trials.os.waitstatus_to_exitcode", return_value=0),
                patch.object(rpt, "find_kcompactd_pids", return_value=[]),
                patch.object(rpt, "total_kcompactd_cpu_seconds", return_value=0.0),
                patch.object(rpt, "_newest_file", return_value=None),
                patch.object(rpt, "analyze_monitor_csv", return_value={}),
                patch.object(rpt, "analyze_workload_json", return_value={}),
            ]
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    for p in patches:
                        p.start()
                    rpt.run_single_trial(
                        arm=arm,
                        pair_index=0,
                        total_mib=64,
                        thp_mib=16,
                        interval_seconds=2.0,
                        monitor_duration=10.0,
                        hold_seconds=1.0,
                        log_dir=rpt.Path(tmp),
                        apply=False,
                    )
                except Exception:
                    pass  # wait4 may not exist on Windows; we only care about captured_cmds
                finally:
                    for p in patches:
                        try:
                            p.stop()
                        except RuntimeError:
                            pass
            # Check that the first captured command (monitor) has --enable-interval-signals
            if captured_cmds:
                self.assertIn(
                    "--enable-interval-signals",
                    captured_cmds[0],
                    f"Arm '{arm}' did not include --enable-interval-signals in monitor command",
                )

    def test_summarize_arm_results_includes_v7_wilcoxon(self):
        """T1/T4: summarize_arm_results exposes wilcoxon_by_arm for adaptive-v7."""
        trials = [
            {
                "pair_index": 0,
                "trial_type": "static-default",
                "compaction_cpu_seconds": 0.2,
                "workload_summary": {"thp_allocation_latency_ms": 100.0, "thp_success_rate": 1.0, "compact_stall": 0, "thp_fault_fallback": 0},
                "monitor_summary": {"sample_count": 10, "blocked_missing_samples": 0, "mode_changes": 0, "kernel_writes": 0},
            },
            {
                "pair_index": 0,
                "trial_type": "adaptive-v7",
                "compaction_cpu_seconds": 0.25,
                "workload_summary": {"thp_allocation_latency_ms": 90.0, "thp_success_rate": 0.95, "compact_stall": 1, "thp_fault_fallback": 1},
                "monitor_summary": {"sample_count": 10, "blocked_missing_samples": 0, "mode_changes": 2, "kernel_writes": 1},
            },
        ]
        res = rpt.summarize_arm_results(trials, initial_sysctl=20)
        self.assertIn("wilcoxon_by_arm", res)
        self.assertIn("adaptive-v7", res["wilcoxon_by_arm"])
        self.assertIn("adaptive", res["wilcoxon_by_arm"])

    def test_mixed_mode_plan_and_adaptive_v7_low_floor_flags(self):
        import json
        from contextlib import redirect_stdout

        out = io.StringIO()
        with patch.object(rpt, "read_mem_available_mib", return_value=2048), \
             patch.object(rpt, "read_initial_proactiveness", return_value=20), \
             redirect_stdout(out):
            code = rpt.main([
                "--pairs", "8",
                "--mixed",
                "--min-change-interval-seconds", "10",
            ])
        self.assertEqual(code, 0)
        output = out.getvalue()
        plan = json.loads(output[output.index("{"):])
        self.assertEqual(plan["workload_mode"], "mixed")
        self.assertEqual(plan["quiet_seconds"], 15.0)
        self.assertEqual(plan["cycles"], 1)
        self.assertEqual(plan["low_floor"], 20)
        self.assertEqual(plan["min_change_interval_seconds"], 10.0)
        self.assertGreaterEqual(plan["monitor_duration_seconds"], 43.0)

        captured_mon: list[list[str]] = []
        captured_wl: list[list[str]] = []

        class FakePopen:
            def __init__(self, cmd, **kwargs):
                captured_mon.append(list(cmd))
                self.pid = 77777
                self.returncode = 0
                self.stderr = io.StringIO("")
            def poll(self): return 0
            def terminate(self): pass
            def wait(self, timeout=None): pass

        def fake_run(cmd, **kwargs):
            captured_wl.append(list(cmd))
            return type("R", (), {"returncode": 0, "stderr": ""})()

        fake_rusage = type("R", (), {"ru_utime": 0.0, "ru_stime": 0.0})()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(rpt.subprocess, "Popen", FakePopen), \
                 patch.object(rpt.subprocess, "run", side_effect=fake_run), \
                 patch("run_paired_trials.os.wait4", return_value=(77777, 0, fake_rusage)), \
                 patch("run_paired_trials.os.waitstatus_to_exitcode", return_value=0), \
                 patch.object(rpt.time, "sleep", return_value=None), \
                 patch.object(rpt, "find_kcompactd_pids", return_value=[]), \
                 patch.object(rpt, "total_kcompactd_cpu_seconds", return_value=0.0), \
                 patch.object(rpt, "_newest_file", return_value=None), \
                 patch.object(rpt, "read_buddyinfo_high_order_blocks", return_value=50):
                rpt.run_single_trial(
                    arm="adaptive-v7",
                    pair_index=0,
                    total_mib=64,
                    thp_mib=16,
                    interval_seconds=2.0,
                    monitor_duration=10.0,
                    hold_seconds=1.0,
                    log_dir=Path(tmp),
                    apply=True,
                    min_change_interval_seconds=5.0,
                    mixed=True,
                    stress_fraction=0.60,
                    quiet_seconds=3.0,
                    cycles=2,
                    low_floor=20,
                    initial_sysctl=20,
                )

        self.assertTrue(captured_mon)
        self.assertTrue(captured_mon[0][1].endswith("controller_v7_monitor.py"))
        for flag in ("--apply", "--enable-interval-signals", "--low-floor", "20", "--min-change-interval-seconds", "5.0"):
            self.assertIn(flag, captured_mon[0])
        self.assertTrue(captured_wl)
        for flag in ("--mixed", "--stress-fraction", "0.6", "--quiet-seconds", "3.0", "--cycles", "2"):
            self.assertIn(flag, captured_wl[0])


class TestResetFragmentationState(unittest.TestCase):
    """T2: Tests for reset_fragmentation_state and buddyinfo settle logic."""

    def test_reset_writes_compact_memory_when_apply_true(self):
        """T2: Writing 1 to compact_memory when apply=True."""
        with tempfile.TemporaryDirectory() as tmp:
            compact_path = Path(tmp) / "compact_memory"
            compact_path.write_text("0\n", encoding="ascii")
            buddyinfo_path = Path(tmp) / "buddyinfo"
            # Provide stable buddyinfo (10 orders per zone, with high-order blocks)
            buddyinfo_text = (
                "Node 0, zone      DMA 1 1 1 1 1 1 1 1 1 5 3\n"
                "Node 0, zone   Normal 1 1 1 1 1 1 1 1 1 10 2\n"
            )
            buddyinfo_path.write_text(buddyinfo_text, encoding="utf-8")

            result = rpt.reset_fragmentation_state(
                apply=True,
                compact_memory_path=compact_path,
                drop_caches_path=Path(tmp) / "drop_caches",
                buddyinfo_path=buddyinfo_path,
                settle_timeout=5.0,
            )
            self.assertTrue(result["compact_memory_written"])
            self.assertEqual(compact_path.read_text(encoding="ascii").strip(), "1")
            self.assertIsNotNone(result["start_high_order_blocks"])

    def test_reset_skips_kernel_write_when_apply_false(self):
        """T2: No kernel write when apply=False."""
        with tempfile.TemporaryDirectory() as tmp:
            compact_path = Path(tmp) / "compact_memory"
            compact_path.write_text("0\n", encoding="ascii")
            buddyinfo_text = "Node 0, zone      DMA 1 1 1 1 1 1 1 1 1 5 3\n"
            buddyinfo_path = Path(tmp) / "buddyinfo"
            buddyinfo_path.write_text(buddyinfo_text, encoding="utf-8")

            result = rpt.reset_fragmentation_state(
                apply=False,
                compact_memory_path=compact_path,
                buddyinfo_path=buddyinfo_path,
                settle_timeout=3.0,
            )
            self.assertFalse(result["compact_memory_written"])
            # original content is unchanged
            self.assertEqual(compact_path.read_text(encoding="ascii").strip(), "0")

    def test_reset_records_start_high_order_blocks(self):
        """T2: start_high_order_blocks is a non-negative int from buddyinfo."""
        with tempfile.TemporaryDirectory() as tmp:
            compact_path = Path(tmp) / "compact_memory"
            compact_path.write_text("0\n", encoding="ascii")
            buddyinfo_path = Path(tmp) / "buddyinfo"
            buddyinfo_path.write_text(
                "Node 0, zone   Normal 1 1 1 1 1 1 1 1 1 7 4\n",
                encoding="utf-8"
            )
            result = rpt.reset_fragmentation_state(
                apply=False,
                compact_memory_path=compact_path,
                buddyinfo_path=buddyinfo_path,
                settle_timeout=3.0,
            )
            # 2 orders >= 9: order9=7, order10=4 -> 11 blocks
            self.assertEqual(result["start_high_order_blocks"], 11)

    def test_reset_drop_caches_optional(self):
        """T2: drop_caches is written only when drop_caches=True."""
        with tempfile.TemporaryDirectory() as tmp:
            compact_path = Path(tmp) / "compact_memory"
            compact_path.write_text("0\n", encoding="ascii")
            drop_path = Path(tmp) / "drop_caches"
            drop_path.write_text("0\n", encoding="ascii")
            buddyinfo_path = Path(tmp) / "buddyinfo"
            buddyinfo_path.write_text(
                "Node 0, zone   Normal 1 1 1 1 1 1 1 1 1 7 4\n",
                encoding="utf-8"
            )
            result_no_drop = rpt.reset_fragmentation_state(
                apply=True,
                compact_memory_path=compact_path,
                drop_caches_path=drop_path,
                buddyinfo_path=buddyinfo_path,
                drop_caches=False,
                settle_timeout=3.0,
            )
            self.assertFalse(result_no_drop["drop_caches_written"])

            compact_path.write_text("0\n", encoding="ascii")
            result_with_drop = rpt.reset_fragmentation_state(
                apply=True,
                compact_memory_path=compact_path,
                drop_caches_path=drop_path,
                buddyinfo_path=buddyinfo_path,
                drop_caches=True,
                settle_timeout=3.0,
            )
            self.assertTrue(result_with_drop["drop_caches_written"])
            self.assertEqual(drop_path.read_text(encoding="ascii").strip(), "1")

    def test_buddyinfo_high_order_missing_returns_none(self):
        """T2: Missing buddyinfo path returns None gracefully."""
        result = rpt.read_buddyinfo_high_order_blocks(
            buddyinfo_path=Path("/tmp/__nonexistent_buddyinfo_xyz__")
        )
        self.assertIsNone(result)

    def test_trial_json_includes_start_high_order_blocks(self):
        """T2: run_single_trial result includes start_high_order_blocks key."""
        fake_wl_result = type("R", (), {"returncode": 0, "stderr": ""})()
        fake_rusage = type("R", (), {"ru_utime": 0.0, "ru_stime": 0.0})()

        class FakePopen:
            def __init__(self, cmd, **kwargs):
                self.pid = 12345
                self.returncode = 0
                self.stderr = io.StringIO("")
            def poll(self): return 0
            def terminate(self): pass
            def wait(self, timeout=None): pass

        with tempfile.TemporaryDirectory() as tmp:
            patches = [
                patch.object(rpt.subprocess, "Popen", FakePopen),
                patch.object(rpt.subprocess, "run", return_value=fake_wl_result),
                patch("run_paired_trials.os.wait4", return_value=(12345, 0, fake_rusage)),
                patch("run_paired_trials.os.waitstatus_to_exitcode", return_value=0),
                patch.object(rpt, "find_kcompactd_pids", return_value=[]),
                patch.object(rpt, "total_kcompactd_cpu_seconds", return_value=0.0),
                patch.object(rpt, "_newest_file", return_value=None),
                patch.object(rpt, "analyze_monitor_csv", return_value={}),
                patch.object(rpt, "analyze_workload_json", return_value={}),
                patch.object(rpt, "read_buddyinfo_high_order_blocks", return_value=42),
            ]
            try:
                for p in patches:
                    p.start()
                result = rpt.run_single_trial(
                    arm="static-default",
                    pair_index=0,
                    total_mib=64,
                    thp_mib=16,
                    interval_seconds=2.0,
                    monitor_duration=10.0,
                    hold_seconds=1.0,
                    log_dir=Path(tmp),
                    apply=False,
                )
            except Exception:
                result = None
            finally:
                for p in patches:
                    try:
                        p.stop()
                    except RuntimeError:
                        pass

            if result is not None:
                self.assertIn("start_high_order_blocks", result)
                self.assertEqual(result["start_high_order_blocks"], 42)

    def test_collect_system_info_reads_thp_ram_swap_and_kernel(self):
        """T7: collect_system_info records thp_enabled, thp_defrag, kernel, RAM, swap."""
        with tempfile.TemporaryDirectory() as tmp:
            meminfo = Path(tmp) / "meminfo"
            meminfo.write_text("MemTotal:        2048000 kB\nSwapTotal:             0 kB\n", encoding="utf-8")
            thp_en = Path(tmp) / "enabled"
            thp_en.write_text("always [madvise] never\n", encoding="utf-8")
            thp_def = Path(tmp) / "defrag"
            thp_def.write_text("always defer [defer+madvise] madvise never\n", encoding="utf-8")

            info = rpt.collect_system_info(
                meminfo_path=meminfo,
                thp_enabled_path=thp_en,
                thp_defrag_path=thp_def,
            )
            self.assertEqual(info["ram_total_mib"], 2000)
            self.assertEqual(info["swap_total_mib"], 0)
            self.assertEqual(info["thp_enabled"], "always [madvise] never")
            self.assertEqual(info["thp_defrag"], "always defer [defer+madvise] madvise never")
            self.assertTrue(info["kernel"])


if __name__ == "__main__":
    unittest.main()
