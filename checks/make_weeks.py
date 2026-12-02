"""Write six consecutive weekly sample reports used by the trend screenshot.

Each file is a whole-period weekly report (one row per ASIN). Values move in a
fixed pattern so a reader can recompute them by hand, and the dates are the
six weeks ending 2026-11-29.
"""

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "samples"
HEADER = "(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
ASINS = [("B0DEMO1001", "防漏水杯"), ("B0DEMO1002", "便携收纳袋"), ("B0DEMO1003", "硅胶餐垫")]
FIRST = date(2026, 10, 19)
# Sessions per week, chosen so the series rises then dips: an ordinary month.
SESSIONS = [3_900, 3_980, 4_050, 3_940, 4_244, 4_000]
UNITS = [372, 379, 385, 374, 386, 323]
SALES = [6_820.44, 6_915.10, 7_020.35, 6_874.20, 6_451.09, 5_399.16]


def main() -> int:
    for index, start in enumerate(FIRST + timedelta(days=7 * week) for week in range(6)):
        end = start + timedelta(days=6)
        # Split each week's totals over three ASINs with fixed proportions.
        shares = (0.38, 0.33, 0.29)
        lines = [HEADER]
        for position, (asin, title) in enumerate(ASINS):
            sessions = round(SESSIONS[index] * shares[position])
            units = round(UNITS[index] * shares[position])
            sales = round(SALES[index] * shares[position], 2)
            lines.append(f"{asin},{title},{sessions},{units},{sales:.2f}\n")
        name = f"amazon-week-{start.isoformat()}.csv"
        (ROOT / name).write_text("".join(lines), encoding="utf-8", newline="")
        print(f"{name}  {start} 至 {end}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
