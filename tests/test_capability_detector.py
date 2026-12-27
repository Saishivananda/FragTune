import unittest
from unittest.mock import patch
from pathlib import Path

import capability_detector as detector


class TestCapabilityDetector(unittest.TestCase):

    def test_actuation_is_always_reported_disabled(self):
        with patch.object(
            detector, "PROC_PATHS", {
            name: Path("/definitely/missing/" + name)
            for name in ("meminfo", "buddyinfo", "vmstat")
        }
        ), patch.object(
            detector, "THP_PATHS", {}
        ), patch.object(
            detector, "find_compaction_interfaces", return_value=[]
        ):
            report = detector.detect_capabilities()

        self.assertFalse(report["actuation_enabled"])

    def test_missing_proc_files_are_reported(self):
        missing = {
            name: {
                "exists": False,
                "readable": False,
                "writable_by_process": False,
                "read_ok": False,
                "error": None,
                "preview": None,
            }
            for name in ("meminfo", "buddyinfo", "vmstat")
        }

        with patch.object(
            detector, "PROC_PATHS",
            {name: Path("/definitely/missing/" + name)
             for name in missing},
        ), patch.object(
            detector, "THP_PATHS", {}
        ), patch.object(
            detector, "find_compaction_interfaces", return_value=[]
        ):
            report = detector.detect_capabilities()

        for name in missing:
            self.assertFalse(report["proc"][name]["exists"])
            self.assertFalse(report["proc"][name]["read_ok"])

    def test_no_compaction_paths_are_not_called_supported(self):
        with patch.object(
            detector, "PROC_PATHS", {
            name: Path("/definitely/missing/" + name)
            for name in ("meminfo", "buddyinfo", "vmstat")
        }
        ), patch.object(
            detector, "THP_PATHS", {}
        ), patch.object(
            detector, "find_compaction_interfaces", return_value=[]
        ):
            report = detector.detect_capabilities()

        self.assertEqual(
            report["compaction_interface_search"], "NO_MATCHES_FOUND"
        )
        self.assertEqual(report["compaction_interfaces"], [])
        self.assertFalse(report["actuation_enabled"])

    def test_counter_discovery_when_vmstat_is_readable(self):
        with patch.object(
            detector, "PROC_PATHS",
            {
                "meminfo": Path("/missing/meminfo"),
                "buddyinfo": Path("/missing/buddyinfo"),
                "vmstat": Path("/mock/vmstat"),
            },
        ), patch.object(
            detector, "THP_PATHS", {}
        ), patch.object(
            detector, "find_compaction_interfaces", return_value=[]
        ), patch.object(
            detector, "inspect_file",
            side_effect=lambda path: {
                "exists": True,
                "readable": True,
                "writable_by_process": False,
                "read_ok": True,
                "error": None,
                "preview": "compact_success 0",
            } if path == Path("/mock/vmstat") else {
                "exists": False,
                "readable": False,
                "writable_by_process": False,
                "read_ok": False,
                "error": None,
                "preview": None,
            },
        ), patch.object(
            Path, "read_text",
            return_value="compact_success 0\nthp_fault_alloc 0\nother 7\n"
        ):
            report = detector.detect_capabilities()

        self.assertEqual(
            report["vmstat_compact_thp_counter_count"], 2
        )
        self.assertIn(
            "compact_success", report["vmstat_compact_thp_counters"]
        )
        self.assertIn(
            "thp_fault_alloc", report["vmstat_compact_thp_counters"]
        )
        self.assertNotIn(
            "other", report["vmstat_compact_thp_counters"]
        )

    def test_real_report_has_expected_fields(self):
        report = detector.detect_capabilities()

        self.assertIn("kernel_release", report)
        self.assertIn("proc", report)
        self.assertIn("thp", report)
        self.assertIn("compaction_interfaces", report)
        self.assertFalse(report["actuation_enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
