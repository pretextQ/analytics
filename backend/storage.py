from __future__ import annotations

import json
import os
from datetime import timezone
from pathlib import Path
from threading import RLock

import duckdb

from .analysis import dashboard_view
from .models import Period, ProductRow, Report

HEADER_COLUMNS = (
    "id", "name", "template", "site", "currency", "is_demo", "created_at",
    "current_start", "current_end", "current_filename", "current_row_count",
    "previous_start", "previous_end", "previous_filename", "previous_row_count",
)
HEADER_SQL = ", ".join(
    "created_at AT TIME ZONE 'UTC' AS created_at" if column == "created_at" else column
    for column in HEADER_COLUMNS
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS dashboards (
    id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    template VARCHAR NOT NULL,
    site VARCHAR NOT NULL,
    currency VARCHAR NOT NULL,
    is_demo BOOLEAN NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    current_start DATE NOT NULL,
    current_end DATE NOT NULL,
    current_filename VARCHAR NOT NULL,
    current_row_count INTEGER NOT NULL,
    previous_start DATE NOT NULL,
    previous_end DATE NOT NULL,
    previous_filename VARCHAR NOT NULL,
    previous_row_count INTEGER NOT NULL,
    fields JSON NOT NULL,
    warnings JSON NOT NULL,
    config JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS report_rows (
    dashboard_id VARCHAR NOT NULL,
    period VARCHAR NOT NULL CHECK (period IN ('current', 'previous')),
    asin VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    parent_asin VARCHAR NOT NULL,
    sales_cents BIGINT NOT NULL,
    units BIGINT NOT NULL,
    sessions BIGINT NOT NULL,
    PRIMARY KEY (dashboard_id, period, asin)
);
"""


def data_directory() -> Path:
    if override := os.environ.get("LANSHU_DATA_DIR"):
        return Path(override).expanduser()
    if local_app_data := os.environ.get("LOCALAPPDATA"):
        return Path(local_app_data) / "Lanshu"
    if os.name == "nt":
        return Path.home() / "AppData" / "Local" / "Lanshu"
    return Path.home() / ".local" / "share" / "Lanshu"


def _summary(record: dict) -> dict:
    overview = {key: record[key] for key in HEADER_COLUMNS[:6]}
    overview["created_at"] = record["created_at"].replace(tzinfo=timezone.utc).isoformat()
    overview["periods"] = {
        key: {
            "start": record[f"{key}_start"].isoformat(),
            "end": record[f"{key}_end"].isoformat(),
            "filename": record[f"{key}_filename"],
            "row_count": record[f"{key}_row_count"],
        }
        for key in ("current", "previous")
    }
    return overview


class DashboardStore:
    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else data_directory() / "lanshu.duckdb"
        self._lock = RLock()

    def list(self) -> list[dict]:
        with self._lock:
            if not self.path.exists():
                return []
            with duckdb.connect(str(self.path)) as connection:
                records = connection.execute(
                    f"SELECT {HEADER_SQL} FROM dashboards ORDER BY created_at DESC, id DESC"
                ).fetchall()
        return [_summary(dict(zip(HEADER_COLUMNS, record))) for record in records]

    def get(self, dashboard_id: str) -> dict | None:
        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                saved = self._load(connection, dashboard_id)
        return self._view(saved) if saved is not None else None

    def save(self, dashboard_id: str, report: Report, name: str, config: dict) -> dict:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with duckdb.connect(str(self.path)) as connection:
                connection.execute(SCHEMA)
                saved = self._load(connection, dashboard_id)
                if saved is None:
                    connection.execute("BEGIN TRANSACTION")
                    connection.execute(
                        """
                        INSERT INTO dashboards (
                            id, name, template, site, currency, is_demo,
                            current_start, current_end, current_filename, current_row_count,
                            previous_start, previous_end, previous_filename, previous_row_count,
                            fields, warnings, config
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            dashboard_id, name, report.template, report.site, report.currency, report.is_demo,
                            report.current.start, report.current.end, report.current.filename, len(report.current.rows),
                            report.previous.start, report.previous.end, report.previous.filename, len(report.previous.rows),
                            json.dumps(report.fields), json.dumps(report.warnings), json.dumps(config),
                        ],
                    )
                    for key, period in (("current", report.current), ("previous", report.previous)):
                        connection.execute(
                            """
                            INSERT INTO report_rows
                            SELECT ?, ?, unnest(?::VARCHAR[]), unnest(?::VARCHAR[]), unnest(?::VARCHAR[]),
                                   unnest(?::BIGINT[]), unnest(?::BIGINT[]), unnest(?::BIGINT[])
                            """,
                            [
                                dashboard_id, key,
                                [row.asin for row in period.rows], [row.title for row in period.rows],
                                [row.parent_asin for row in period.rows], [row.sales_cents for row in period.rows],
                                [row.units for row in period.rows], [row.sessions for row in period.rows],
                            ],
                        )
                    connection.execute("COMMIT")
                    saved = self._load(connection, dashboard_id)
        return self._view(saved)

    def update(self, dashboard_id: str, *, name: str | None = None, updates: dict | None = None) -> dict | None:
        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                result = connection.execute(
                    "SELECT config FROM dashboards WHERE id = ?", [dashboard_id]
                ).fetchone()
                if result is None:
                    return None
                if updates:
                    config = {**json.loads(result[0]), **updates}
                    connection.execute(
                        "UPDATE dashboards SET config = ? WHERE id = ?", [json.dumps(config), dashboard_id]
                    )
                if name is not None:
                    connection.execute(
                        "UPDATE dashboards SET name = ? WHERE id = ?", [name, dashboard_id]
                    )
                saved = self._load(connection, dashboard_id)
        return self._view(saved)

    @staticmethod
    def _load(connection, dashboard_id: str) -> tuple[dict, Report, dict] | None:
        header = connection.execute(
            f"SELECT {HEADER_SQL}, fields, warnings, config FROM dashboards WHERE id = ?", [dashboard_id]
        ).fetchone()
        if header is None:
            return None
        meta = dict(zip(HEADER_COLUMNS, header))
        rows = {"current": [], "previous": []}
        for period, *row in connection.execute(
            """
            SELECT period, asin, title, parent_asin, sales_cents, units, sessions
            FROM report_rows WHERE dashboard_id = ? ORDER BY asin
            """,
            [dashboard_id],
        ).fetchall():
            rows[period].append(ProductRow(*row))
        periods = {
            key: Period(meta[f"{key}_start"], meta[f"{key}_end"], meta[f"{key}_filename"], rows[key])
            for key in rows
        }
        fields, warnings, config = map(json.loads, header[len(HEADER_COLUMNS):])
        report = Report(
            meta["template"], meta["site"], meta["currency"], meta["is_demo"],
            periods["current"], periods["previous"], fields, warnings,
        )
        return _summary(meta), report, config

    @staticmethod
    def _view(saved: tuple[dict, Report, dict]) -> dict:
        summary, report, config = saved
        return {**summary, **dashboard_view(report, summary["name"], config)}
