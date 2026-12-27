"""Tests for fragtune_cli.py."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import fragtune_cli
from controller_v7 import AdaptivePolicyV7


class TestFragTuneCLI(unittest.TestCase):
    def test_status_runs_read_only(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fragtune_cli.main(["status"])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("FragTune Live Status", out)
        self.assertIn("NO_KERNEL_WRITE", out)

    def test_capabilities_and_readiness_commands(self):
        for cmd, expected in (
            ("capabilities", "FragTune Read-Only Capability Report"),
            ("readiness", "FragTune Readiness Evaluation"),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = fragtune_cli.main([cmd])
            self.assertEqual(code, 0)
            self.assertIn(expected, buf.getvalue())

    def test_monitor_apply_blocked_when_unwritable(self):
        err = io.StringIO()
        with patch("controller_v6_monitor.os.access", return_value=False):
            with redirect_stderr(err):
                code = fragtune_cli.main(["monitor", "--apply", "--duration-seconds", "1"])
        self.assertEqual(code, 2)
        self.assertIn("Actuation safety check blocked start", err.getvalue())

    def test_monitor_defaults_to_v6_without_actuation(self):
        with patch("fragtune_cli.run_monitor") as monitor:
            code = fragtune_cli.main(["monitor", "--duration-seconds", "1"])
        self.assertEqual(code, 0)
        monitor.assert_called_once_with(
            duration=1.0,
            interval=5.0,
            log_dir=fragtune_cli.DEFAULT_LOG_DIR,
            apply=False,
            enable_interval_signals=False,
            min_change_interval_seconds=60.0,
        )

    def test_monitor_v7_dispatches_to_existing_policy_and_floor(self):
        with patch("fragtune_cli.run_monitor") as monitor, redirect_stdout(io.StringIO()):
            code = fragtune_cli.main(["monitor", "--policy", "v7",
                                      "--duration-seconds", "1",
                                      "--interval-seconds", "0.2",
                                      "--enable-interval-signals",
                                      "--min-change-interval-seconds", "10",
                                      "--low-floor", "30"])
        self.assertEqual(code, 0)
        monitor.assert_called_once()
        kwargs = monitor.call_args.kwargs
        self.assertIsInstance(kwargs["policy"], AdaptivePolicyV7)
        self.assertEqual(kwargs["log_prefix"], "controller_v7_observe")
        self.assertTrue(kwargs["floor_at_original"])
        self.assertEqual(kwargs["low_floor"], 30)
        self.assertFalse(kwargs["apply"])
        self.assertTrue(kwargs["enable_interval_signals"])
        self.assertEqual(kwargs["duration"], 1.0)
        self.assertEqual(kwargs["interval"], 0.2)
        self.assertEqual(kwargs["min_change_interval_seconds"], 10.0)

    def test_monitor_v7_apply_blocked_when_unwritable(self):
        err = io.StringIO()
        with patch("controller_v6_monitor.os.access", return_value=False), \
                redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = fragtune_cli.main(["monitor", "--policy", "v7", "--apply",
                                      "--duration-seconds", "1"])
        self.assertEqual(code, 2)
        self.assertIn("Actuation safety check blocked start", err.getvalue())

    def test_monitor_v6_rejects_v7_only_low_floor(self):
        with patch("fragtune_cli.run_monitor") as monitor, redirect_stderr(io.StringIO()) as err:
            code = fragtune_cli.main(["monitor", "--low-floor", "30"])
        self.assertEqual(code, 2)
        self.assertIn("requires --policy v7", err.getvalue())
        monitor.assert_not_called()

    def test_monitor_v7_validates_policy_and_floor_bounds(self):
        for argv in (["monitor", "--policy", "v8"],
                     ["monitor", "--policy", "v7", "--low-floor", "81"],
                     ["monitor", "--policy", "v7", "--low-floor", "-1"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                fragtune_cli.main(argv)

    def test_interactive_v7_monitor_remains_read_only(self):
        with patch("builtins.input", side_effect=["9", "0"]), patch("fragtune_cli.run_monitor") as monitor, redirect_stdout(io.StringIO()):
            code = fragtune_cli.interactive_menu()
        self.assertEqual(code, 0)
        self.assertIsInstance(monitor.call_args.kwargs["policy"], AdaptivePolicyV7)
        self.assertFalse(monitor.call_args.kwargs["apply"])
        self.assertFalse(monitor.call_args.kwargs["enable_interval_signals"])

    def test_analyze_runs_on_project_logs(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fragtune_cli.main(["analyze"])
        self.assertEqual(code, 0)
        self.assertIn("Controlled Experiment Analysis", buf.getvalue())



    def test_cli_enforces_bounded_arguments(self):
        parser = fragtune_cli.build_parser()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["monitor", "--duration-seconds", "99999"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["audit", "--interval-seconds", "99999"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["probe", "--size-mib", "99999"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["monitor", "--min-change-interval-seconds", "4"])
        self.assertEqual(parser.parse_args(["monitor", "--min-change-interval-seconds", "10"]).min_change_interval_seconds, 10.0)

    def test_restore_subcommand_restores_from_state_file_and_errors_if_missing(self):
        import io, tempfile
        from contextlib import redirect_stdout, redirect_stderr
        from pathlib import Path
        import fragtune_cli
        with tempfile.TemporaryDirectory() as tmp:
            sysctl = Path(tmp) / "compaction_proactiveness"
            state = Path(tmp) / "original_proactiveness"
            sysctl.write_text("40\n", encoding="ascii")
            state.write_text("20\n", encoding="ascii")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = fragtune_cli.main(["restore", "--sysctl-path", str(sysctl), "--state-path", str(state)])
            self.assertEqual(rc, 0)
            self.assertEqual(sysctl.read_text(encoding="ascii").strip(), "20")
            self.assertFalse(state.exists())
            err = io.StringIO()
            with redirect_stderr(err):
                rc2 = fragtune_cli.main(["restore", "--sysctl-path", str(sysctl), "--state-path", str(state)])
            self.assertEqual(rc2, 2)
            self.assertIn("Restore failed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
