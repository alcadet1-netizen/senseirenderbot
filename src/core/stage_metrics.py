"""In-process latency registry for awaited pipeline stages.

Single-loop asyncio means recording needs no locks. The ring buffer keeps the
last WINDOW samples per stage so a noisy minute cannot erase a quiet hour and
memory stays bounded. Snapshot powers ``GET /health/stages`` for dashboards;
no external collector is required.
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Dict


class StageMetrics:
    """Record stage durations and expose count/percentile snapshots."""

    WINDOW = 1000

    def __init__(self, window: int = WINDOW):
        self._window = window
        self._durations: Dict[str, deque] = defaultdict(lambda: deque(maxlen=self._window))

    def record(self, stage: str, duration_s: float) -> None:
        if duration_s < 0:
            return
        self._durations[stage].append(duration_s)

    @staticmethod
    def _percentile(sorted_values, pct: float) -> float:
        if not sorted_values:
            return 0.0
        idx = round((pct / 100) * (len(sorted_values) - 1))
        idx = max(0, min(len(sorted_values) - 1, idx))
        return sorted_values[idx]

    def snapshot(self) -> Dict[str, Dict[str, float]]:
        out = {}
        for stage, samples in self._durations.items():
            values = sorted(samples)
            out[stage] = {
                'count': len(values),
                'p50_ms': round(self._percentile(values, 50) * 1000, 1),
                'p95_ms': round(self._percentile(values, 95) * 1000, 1),
                'p99_ms': round(self._percentile(values, 99) * 1000, 1),
                'max_ms': round(values[-1] * 1000, 1) if values else 0.0,
            }
        return out


stage_metrics = StageMetrics()
