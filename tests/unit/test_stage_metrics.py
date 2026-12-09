"""Bounded latency registry behind /health/stages."""
import pytest

from src.core.stage_metrics import StageMetrics


def test_percentiles_reflect_the_recorded_distribution():
    m = StageMetrics()
    for value in range(100):  # 0..99 ms
        m.record('reward', value / 1000)
    snap = m.snapshot()['reward']
    assert snap['count'] == 100
    assert snap['p50_ms'] == 50.0
    assert snap['p95_ms'] == 94.0
    assert snap['p99_ms'] == 98.0
    assert snap['max_ms'] == 99.0


def test_window_keeps_only_the_latest_samples_and_ignores_negatives():
    m = StageMetrics(window=3)
    for value in range(10):
        m.record('stage', value / 1000)
    m.record('stage', -1)
    snap = m.snapshot()['stage']
    assert snap['count'] == 3
    assert snap['max_ms'] == 9.0


def test_empty_registry_snapshots_to_nothing_and_single_samples_hold():
    m = StageMetrics()
    assert m.snapshot() == {}
    m.record('one', 0.25)
    snap = m.snapshot()['one']
    assert snap == {'count': 1, 'p50_ms': 250.0, 'p95_ms': 250.0,
                    'p99_ms': 250.0, 'max_ms': 250.0}


def test_timed_activity_stage_records_into_the_registry():
    from unittest.mock import patch
    from src.bot.middlewares import user_activity as activity
    with patch.object(activity.time, 'monotonic', side_effect=[100.0, 100.5]):
        with activity._timed_activity_stage('metrics_probe'):
            pass
    snap = activity.stage_metrics.snapshot()['metrics_probe']
    assert snap['count'] == 1
    assert snap['p50_ms'] == 500.0
