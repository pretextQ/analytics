"""Generate consecutive weekly reports and verify the trend against naive sums.

The point of this check is independence: the expected numbers are computed by
summing the raw CSV with the standard library, never by reusing the backend's
own aggregation. If the API and the plain sum disagree, one of them is wrong.
"""

import csv
import io
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.storage import DashboardStore

TEMPLATE = "amazon-us-sales-traffic-v1"
DAILY_TEMPLATE = "amazon-us-daily-v1"
HEADER = "(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
ASINS = [(f"B0TRND{i:04d}", f"测试商品{i}") for i in range(1, 9)]
START = date(2026, 8, 3)
FAILED = []


def check(name, condition, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}" + (f"  <- {detail}" if detail and not condition else ""))
    if not condition:
        FAILED.append(name)


def week_csv(index):
    """Deterministic weekly report; every value is a pure function of the week."""

    lines = [HEADER]
    for position, (asin, title) in enumerate(ASINS):
        sessions = 900 + 40 * index + 13 * position
        units = 36 + 2 * index + position
        cents = 150_000 + 3_500 * index + 900 * position
        lines.append(
            f"{asin},{title},{sessions},{units},{cents // 100}.{cents % 100:02d}\n"
        )
    return "".join(lines)


def naive_totals(text):
    """Sum one week's CSV with the standard library only."""

    totals = {"sessions": 0, "units": 0, "sales_cents": 0}
    for row in csv.DictReader(io.StringIO(text)):
        totals["sessions"] += int(row["Sessions - Total"])
        totals["units"] += int(row["Units Ordered"])
        totals["sales_cents"] += int(
            (Decimal(row["Ordered Product Sales"]) * 100).to_integral_value()
        )
    return totals


def store(client, index, days=7, *, template=TEMPLATE):
    start = START + timedelta(days=7 * index)
    end = start + timedelta(days=days - 1)
    previous = start - timedelta(days=days)
    # The preview requires equal-length, non-overlapping periods, so the
    # comparison period mirrors the current one.
    data = {
        "template": template,
        "current_start": start.isoformat(), "current_end": end.isoformat(),
        "previous_start": previous.isoformat(),
        "previous_end": (start - timedelta(days=1)).isoformat(),
    }

    def upload(week, day):
        contents = week_csv(week)
        if template == DAILY_TEMPLATE:
            header, *rows = contents.splitlines(keepends=True)
            contents = "Date," + header + "".join(f"{day},{row}" for row in rows)
        return (f"week-{week + 1}.csv", contents.encode(), "text/csv")

    files = {
        "file_current": upload(index, start),
        "file_previous": upload(max(index - 1, 0), previous),
    }
    preview = client.post("/api/preview", data=data, files=files)
    assert preview.status_code == 200, preview.text
    saved = client.post("/api/batches", json={
        "preview_id": preview.json()["preview_id"], "period": "current",
    })
    assert saved.status_code == 201, saved.text
    return saved.json()["id"]


def main():
    with TemporaryDirectory() as directory:
        client = TestClient(create_app(DashboardStore(Path(directory) / "trend.duckdb")))

        print("1. 存储 14 个连续周")
        ids = [store(client, index) for index in range(14)]
        naive = [naive_totals(week_csv(index)) for index in range(14)]
        check("14 个批次全部存入", len(set(ids)) == 14)

        print("2. 取近 12 期")
        response = client.post("/api/batches/trend", json={
            "end_batch": ids[-1], "periods": 12, "metric": "sales_cents",
        })
        check("请求成功", response.status_code == 200, response.text[:200])
        series = response.json()
        check("返回 12 个周期", series["summary"]["count"] == 12, str(series["summary"]["count"]))
        check("按时间从早到晚", [p["batch_id"] for p in series["periods"]] == ids[-12:])
        check("首期日期正确", series["periods"][0]["start"] == (START + timedelta(days=14)).isoformat())
        check("末期日期正确", series["periods"][-1]["end"] == (START + timedelta(days=97)).isoformat())
        check("没有截断提示", series["notes"] == [], str(series["notes"]))

        print("3. 每期合计与逐行求和一致")
        for offset, point in enumerate(series["periods"]):
            expected = naive[14 - 12 + offset]
            for key in ("sessions", "units", "sales_cents"):
                check(
                    f"第 {offset + 1} 期 {key}",
                    point["totals"][key] == expected[key],
                    f"API {point['totals'][key]} != 直接求和 {expected[key]}",
                )
        check("每期 8 行", all(p["row_count"] == 8 for p in series["periods"]))

        print("4. 环比等于两期直接求和之差")
        for offset in range(1, 12):
            point = series["periods"][offset]
            previous = naive[14 - 12 + offset - 1]
            expected = naive[14 - 12 + offset]["sales_cents"] - previous["sales_cents"]
            check(
                f"第 {offset + 1} 期环比",
                point["change"]["absolute"] == expected,
                f"API {point['change']['absolute']} != {expected}",
            )
        check("首期没有环比", series["periods"][0]["change"]["absolute"] is None)

        print("5. 对比最早一期")
        first = naive[14 - 12]["sales_cents"]
        for offset, point in enumerate(series["periods"]):
            expected = naive[14 - 12 + offset]["sales_cents"] - first
            check(
                f"第 {offset + 1} 期对比最早",
                point["baseline_change"]["absolute"] == expected,
                f"API {point['baseline_change']['absolute']} != {expected}",
            )

        print("6. 汇总区间与极值")
        values = [item["sales_cents"] for item in naive[2:14]]
        check("最低值", series["summary"]["min"] == min(values), f"{series['summary']['min']} vs {min(values)}")
        check("最高值", series["summary"]["max"] == max(values))
        check("合计", series["summary"]["total"] == sum(values))

        print("7. 比率由汇总值导出")
        point = series["periods"][-1]
        expected = point["totals"]["units"] / point["totals"]["sessions"]
        check(
            "单位会话销量比 = 合计件数 / 合计会话",
            abs(point["totals"]["conversion"] - expected) < 1e-12,
            f"{point['totals']['conversion']} vs {expected}",
        )

        print("8. 换指标")
        units = client.post("/api/batches/trend", json={
            "end_batch": ids[-1], "periods": 4, "metric": "units",
        }).json()
        check("指标切换生效", units["metric"] == "units")
        check(
            "取近 4 期时数值正确",
            [p["value"] for p in units["periods"]] == [naive[index]["units"] for index in range(10, 14)],
        )

        print("9. 缺期截断")
        gap_client = TestClient(create_app(DashboardStore(Path(directory) / "gap.duckdb")))
        gap_ids = [store(gap_client, index) for index in (0, 1, 3, 4)]
        gap = gap_client.post("/api/batches/trend", json={
            "end_batch": gap_ids[-1], "periods": 4, "metric": "sales_cents",
        }).json()
        check("在缺口处停下", gap["summary"]["count"] == 2, str(gap["summary"]["count"]))
        check("保留缺口之后的两期", [p["batch_id"] for p in gap["periods"]] == gap_ids[2:])
        check("说明不连续", any("不连续" in note for note in gap["notes"]), str(gap["notes"]))

        print("10. 周期长度变化截断")
        length_client = TestClient(create_app(DashboardStore(Path(directory) / "len.duckdb")))
        week_id = store(length_client, 0)
        fortnight_id = store(length_client, 1, days=14)
        length = length_client.post("/api/batches/trend", json={
            "end_batch": fortnight_id, "periods": 4, "metric": "sales_cents",
        }).json()
        check("长度不同处截断", length["summary"]["count"] == 1, str(length["summary"]["count"]))
        check("说明长度不同", any("长度不同" in note for note in length["notes"]), str(length["notes"]))

        print("11. 周期不足")
        short_client = TestClient(create_app(DashboardStore(Path(directory) / "short.duckdb")))
        short_ids = [store(short_client, index) for index in range(6)]
        short = short_client.post("/api/batches/trend", json={
            "end_batch": short_ids[-1], "periods": 12, "metric": "sales_cents",
        }).json()
        check("返回实际的 6 期", short["summary"]["count"] == 6)
        check("说明不足", any("只有 6 个连续周期" in note for note in short["notes"]), str(short["notes"]))
        check("记录请求数", short["requested"] == 12)

        print("12. 其他模板不混入")
        # The daily report abuts the first weekly batch and shares its site,
        # currency, period length and sales metric. Only the template differs.
        other_id = store(short_client, -1, template=DAILY_TEMPLATE)
        mixed = short_client.post("/api/batches/trend", json={
            "end_batch": short_ids[-1], "periods": 12, "metric": "sales_cents",
        }).json()
        mixed_ids = [point["batch_id"] for point in mixed["periods"]]
        check("相邻的每日明细未混入周报趋势", mixed_ids == short_ids, str(mixed_ids))
        check("其他模板不填补周报周期", other_id not in mixed_ids and mixed["summary"]["count"] == 6)

    print()
    if FAILED:
        print(f"失败 {len(FAILED)} 项：")
        for name in FAILED:
            print("  -", name)
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
