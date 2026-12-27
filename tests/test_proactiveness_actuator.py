from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path

from proactiveness_actuator import ActuationError, ProactivenessActuator


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now


class TestProactivenessActuator(unittest.TestCase):
    def test_start_is_read_only_and_modes_are_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "compaction_proactiveness"
            path.write_text("20\n", encoding="ascii")
            actuator = ProactivenessActuator(path)

            levels = actuator.start()

            self.assertEqual(levels, {"LOW": 10, "MEDIUM": 20, "HIGH": 40})
            self.assertEqual(path.read_text(encoding="ascii"), "20\n")
            self.assertEqual(actuator.apply_mode("MEDIUM")["status"], "UNCHANGED")
            self.assertEqual(path.read_text(encoding="ascii"), "20\n")
            actuator.restore()

    def test_apply_is_rate_limited_and_restore_returns_original_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "compaction_proactiveness"
            path.write_text("20\n", encoding="ascii")
            clock = FakeClock()
            actuator = ProactivenessActuator(
                path, minimum_change_interval=60, monotonic=clock.monotonic
            )
            actuator.start()

            self.assertEqual(actuator.apply_mode("HIGH")["status"], "APPLIED")
            self.assertEqual(path.read_text(encoding="ascii").strip(), "40")
            cooling = actuator.apply_mode("LOW")
            self.assertEqual(cooling["status"], "COOLDOWN")
            self.assertEqual(path.read_text(encoding="ascii").strip(), "40")

            clock.now += 60
            self.assertEqual(actuator.apply_mode("LOW")["status"], "APPLIED")
            self.assertEqual(path.read_text(encoding="ascii").strip(), "10")
            self.assertEqual(actuator.restore(), {"status": "RESTORED", "value": 20})
            self.assertEqual(path.read_text(encoding="ascii").strip(), "20")

    def test_refuses_unsafe_original_and_unavailable_sysctl(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "setting"
            path.write_text("90\n", encoding="ascii")
            with self.assertRaisesRegex(ActuationError, "safety ceiling"):
                ProactivenessActuator(path).start()
            with self.assertRaises(ActuationError):
                ProactivenessActuator(Path(directory) / "missing").start()

    def test_restore_without_start_never_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "setting"
            path.write_text("20\n", encoding="ascii")
            result = ProactivenessActuator(path).restore()
            self.assertEqual(result["status"], "NOT_ACTIVE")
            self.assertEqual(path.read_text(encoding="ascii"), "20\n")



    def test_restore_keeps_active_true_on_write_failure_so_caller_can_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            sysctl = Path(directory) / "compaction_proactiveness"
            sysctl.write_text("20\n", encoding="ascii")
            actuator = ProactivenessActuator(sysctl, minimum_change_interval=0.0)
            actuator.start()
            actuator.apply_mode("LOW")
            with patch.object(actuator, "_write_and_verify", side_effect=ActuationError("io err")):
                with self.assertRaises(ActuationError):
                    actuator.restore()
                self.assertTrue(actuator.active)
            # Retry succeeds once write works again
            res = actuator.restore()
            self.assertEqual(res["status"], "RESTORED")
            self.assertFalse(actuator.active)

    def test_state_file_persisted_on_start_and_removed_on_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            sysctl = Path(directory) / "compaction_proactiveness"
            state = Path(directory) / "state" / "original_proactiveness"
            sysctl.write_text("20\n", encoding="ascii")
            actuator = ProactivenessActuator(sysctl, minimum_change_interval=0.0, state_path=state)
            actuator.start()
            self.assertTrue(state.is_file())
            self.assertEqual(state.read_text(encoding="ascii").strip(), "20")
            actuator.apply_mode("HIGH")
            actuator.restore()
            self.assertFalse(state.exists())

    def test_restore_retries_once_and_succeeds_on_second_attempt(self):
        import io
        from contextlib import redirect_stderr
        with tempfile.TemporaryDirectory() as directory:
            sysctl = Path(directory) / "compaction_proactiveness"
            state = Path(directory) / "original_proactiveness"
            sysctl.write_text("20\n", encoding="ascii")
            actuator = ProactivenessActuator(sysctl, minimum_change_interval=0.0, state_path=state)
            actuator.start()
            actuator.apply_mode("LOW")

            calls = {"n": 0}
            real_write = actuator._write_and_verify

            def flaky_write(val):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise ActuationError("transient error")
                return real_write(val)

            err = io.StringIO()
            with patch.object(actuator, "_write_and_verify", side_effect=flaky_write), redirect_stderr(err):
                res = actuator.restore()
            self.assertEqual(calls["n"], 2)
            self.assertEqual(res["status"], "RESTORED")
            self.assertFalse(actuator.active)
            self.assertFalse(state.exists())
            self.assertIn("CRITICAL", err.getvalue())

    def test_restore_keeps_state_file_and_active_when_both_attempts_fail(self):
        import io
        from contextlib import redirect_stderr
        with tempfile.TemporaryDirectory() as directory:
            sysctl = Path(directory) / "compaction_proactiveness"
            state = Path(directory) / "original_proactiveness"
            sysctl.write_text("20\n", encoding="ascii")
            actuator = ProactivenessActuator(sysctl, minimum_change_interval=0.0, state_path=state)
            actuator.start()
            actuator.apply_mode("LOW")
            err = io.StringIO()
            with patch.object(actuator, "_write_and_verify", side_effect=ActuationError("perm err")), redirect_stderr(err):
                with self.assertRaises(ActuationError):
                    actuator.restore()
            self.assertTrue(actuator.active)
            self.assertTrue(state.is_file())
            self.assertIn("CRITICAL", err.getvalue())

    def test_restore_from_state_file_crash_recovery(self):
        from proactiveness_actuator import restore_from_state_file
        with tempfile.TemporaryDirectory() as directory:
            sysctl = Path(directory) / "compaction_proactiveness"
            state = Path(directory) / "original_proactiveness"
            sysctl.write_text("80\n", encoding="ascii")
            state.write_text("20\n", encoding="ascii")
            res = restore_from_state_file(sysctl_path=sysctl, state_path=state)
            self.assertEqual(res, {"status": "RESTORED", "value": 20})
            self.assertEqual(sysctl.read_text(encoding="ascii").strip(), "20")
            self.assertFalse(state.exists())
            with self.assertRaisesRegex(ActuationError, "not found"):
                restore_from_state_file(sysctl_path=sysctl, state_path=state)

if __name__ == "__main__":
    unittest.main()
