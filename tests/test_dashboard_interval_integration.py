import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
from dashboard import DashboardState, create_server
from telemetry_adapter import TelemetrySnapshot
from fragtune_cli import build_parser
from interval_signals import parse_compaction_stall_seconds, TracefsCompactionSampler
from pathlib import Path
import tempfile

class DashboardIntervalIntegration(unittest.TestCase):
    def test_cli_opt_in_only(self):
        self.assertFalse(build_parser().parse_args(['dashboard']).enable_interval_signals)
        self.assertTrue(build_parser().parse_args(['dashboard','--enable-interval-signals']).enable_interval_signals)
        with patch('dashboard.IntervalSignalEstimator') as factory:
            state = DashboardState()
            state.close()
            factory.assert_not_called()

    def test_scores_dwell_cache_and_fail_closed(self):
        report = dict(kernel_release='test', system='Linux', is_root=True,
                      proc={k:{'read_ok':True} for k in ('meminfo','buddyinfo','vmstat')},
                      vmstat_compact_thp_counter_count=33,
                      compaction_proactiveness={'writable_by_process':True})
        snapshot = TelemetrySnapshot(90,90,100,90)
        baseline = SimpleNamespace(state='READY',baseline_blocks=100,change_pct=0)
        with patch('dashboard.IntervalSignalEstimator') as factory, \
             patch('dashboard.detect_capabilities',return_value=report), \
             patch('dashboard.collect_snapshot_with_baseline',return_value=(snapshot,baseline)), \
             patch('dashboard.time.monotonic',side_effect=[0,5,6,10,15,20]):
            est = factory.return_value
            est.tracefs_active = True
            est.sample.side_effect = [(None,None),(90,90),(90,90),(90,90),(90,None)]
            state = DashboardState(enable_interval_signals=True)
            self.assertIsNone(state.sample_overview()['policy']['score'])
            first = state.sample_overview()
            self.assertEqual(first['policy']['transition_streak'],1)
            self.assertEqual(first['telemetry']['thp_demand_score'],90)
            self.assertTrue(first['readiness']['score_inputs_ready'])
            self.assertFalse(first['readiness']['kernel_actuation_enabled'])
            self.assertIs(first,state.sample_overview())
            self.assertEqual(state.sample_overview()['policy']['transition_streak'],2)
            changed = state.sample_overview()
            self.assertEqual(changed['policy']['mode'],'MEDIUM')
            self.assertEqual(changed['policy']['action'],'NO_KERNEL_WRITE')
            missing = state.sample_overview()
            self.assertEqual(missing['policy']['state'],'OBSERVE_ONLY')
            self.assertIsNone(missing['policy']['score'])
            self.assertFalse(missing['readiness']['score_inputs_ready'])
            state.close(); state.close()
            est.close.assert_called_once()

    def test_server_close_cleans_estimator(self):
        with patch('dashboard.IntervalSignalEstimator') as factory:
            server,_ = create_server(port=0,enable_interval_signals=True)
            server.server_close()
            factory.return_value.close.assert_called_once()

    def test_interleaved_and_incomplete_trace(self):
        def line(pid,t,event):
            return f' task-{pid} [001] ..... {t:.6f}: mm_compaction_{event}: x\n'
        text = line(1,1,'begin')+line(2,2,'begin')+line(1,3,'end')+line(2,4,'end')
        self.assertEqual(parse_compaction_stall_seconds(text),4)
        self.assertIsNone(parse_compaction_stall_seconds(text+line(1,5,'begin')))
        self.assertIsNone(parse_compaction_stall_seconds(line(1,5,'end')))

    def test_tracefs_missing_does_not_touch_global_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_control = root/'tracing_on'
            global_control.write_text('1\n')
            sampler = TracefsCompactionSampler(tracing_root=root)
            self.assertFalse(sampler.start())
            self.assertIsNone(sampler.sample_cost_score(5))
            self.assertEqual(global_control.read_text(),'1\n')

if __name__ == '__main__':
    unittest.main()
