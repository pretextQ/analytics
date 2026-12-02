"""Measure the detail payload for a large two-period report.

Run with `python checks/bench_entities.py`. Mirrors the 10,000-row scenario
quoted in docs/PROJECT.md section 9.2.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from backend.main import create_app  # noqa: E402
from backend.storage import DashboardStore  # noqa: E402

HEADER = "(Child) ASIN,Title,Sessions - Total,Units Ordered,Ordered Product Sales\n"
DOLLAR = chr(36)


def csv_bytes(prefix: str, rows: int) -> bytes:
    lines = []
    for index in range(rows):
        money = DOLLAR + f"{10 + index % 500}.{index % 100:02d}"
        # Child ASINs are validated as exactly ten upper-case alphanumerics.
        lines.append(f'B{prefix}{index:08d},商品 {index},{50 + index % 90},{1 + index % 5},"{money}"\n')
    return (HEADER + "".join(lines)).encode()


def main() -> int:
    with tempfile.TemporaryDirectory() as directory:
        client = TestClient(create_app(DashboardStore(Path(directory) / "bench.duckdb")))
        began = time.perf_counter()
        response = client.post("/api/preview", data={
            "current_start": "2026-11-23", "current_end": "2026-11-29",
            "previous_start": "2026-11-16", "previous_end": "2026-11-22",
        }, files={
            "file_current": ("c.csv", csv_bytes("1", 10_000), "text/csv"),
            "file_previous": ("p.csv", csv_bytes("2", 10_000), "text/csv"),
        })
        assert response.status_code == 200, response.text
        preview = response.json()
        size = len(json.dumps(preview, ensure_ascii=False).encode())
        summary = preview["analysis"]["summary"]
        print(f"预览: {size:,} 字节, 实体 {summary['entities']:,} 个, "
              f"下滑 {summary['decline_count']:,} 个, 用时 {(time.perf_counter() - began) * 1000:.0f} 毫秒")

        saved = client.post("/api/dashboards", json={
            "preview_id": preview["preview_id"], "name": "大报表",
        }).json()
        endpoint = f"/api/dashboards/{saved['id']}"
        began = time.perf_counter()
        view = client.get(endpoint)
        print(f"看板详情: {len(view.content):,} 字节, 用时 {(time.perf_counter() - began) * 1000:.0f} 毫秒")

        for label, query in (
            ("首页", {"limit": 50}),
            ("搜索", {"search": "商品 9999", "limit": 50}),
            ("下滑筛选", {"presence": "decline", "limit": 50}),
            ("末页", {"offset": 19_950, "limit": 50}),
        ):
            began = time.perf_counter()
            page = client.post(f"{endpoint}/entities", json=query).json()
            body = len(json.dumps(page, ensure_ascii=False).encode())
            print(f"{label}: {len(page['items'])} 条 / 共 {page['total']:,}, "
                  f"{body:,} 字节, 用时 {(time.perf_counter() - began) * 1000:.0f} 毫秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
