"""Reproduce the performance benchmarks quoted in docs/PROJECT.md.

Run with `python checks/bench.py`. Uses only the standard library and the
project's own modules, so a fresh clone needs no extra install.
"""

from __future__ import annotations

import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.analysis import _period_series, _timeseries  # noqa: E402
from backend.models import Period, ProductRow, Report  # noqa: E402
from backend.reports import AMAZON_DAILY, AMAZON_US  # noqa: E402

START = date(2026, 1, 1)
ENTITIES = 50


def build(days: int) -> tuple[Period, Period]:
    """Two periods of one row per entity per day, with a zero-session day every 30 days."""

    def period(offset: int, name: str) -> Period:
        rows = []
        for day_index in range(days):
            day = START + timedelta(days=offset + day_index)
            sessions = 0 if day_index % 30 == 29 else 40 + (day_index % 7)
            for entity_index in range(ENTITIES):
                rows.append(ProductRow(
                    f"B{entity_index:09d}", f"商品 {entity_index}", "",
                    {
                        "sales_cents": 1500 + (entity_index * 7 + day_index) % 900,
                        "units": 1 + (entity_index + day_index) % 4,
                        "sessions": sessions,
                    },
                    day,
                ))
        start = START + timedelta(days=offset)
        return Period(start, start + timedelta(days=days - 1), name, rows)

    return period(0, "current.csv"), period(days, "previous.csv")


def timeit(work, repeat: int = 3) -> float:
    best = float("inf")
    for _ in range(repeat):
        began = time.perf_counter()
        work()
        best = min(best, time.perf_counter() - began)
    return best * 1000


def main() -> int:
    print(f"{'每期天数':>8} {'每期行数':>10} {'单期聚合':>12} {'两期趋势':>12}")
    for days in (91, 365):
        current, previous = build(days)
        report = Report(AMAZON_DAILY.key, "US", "USD", False, current, previous, {}, [])
        one_period = timeit(lambda: _period_series(current.rows, AMAZON_DAILY))
        both = timeit(lambda: _timeseries(report, AMAZON_DAILY))
        print(f"{days:>8} {len(current.rows):>10,} {one_period:>9.1f} ms {both:>9.1f} ms")

    # The weekly template must stay a no-op: it has no daily rows at all.
    current, previous = build(91)
    weekly = Report(AMAZON_US.key, "US", "USD", False, current, previous, {}, [])
    began = time.perf_counter()
    result = _timeseries(weekly, AMAZON_US)
    print(f"周报（无日粒度）: available={result['available']} 用时 {(time.perf_counter() - began) * 1000:.2f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
