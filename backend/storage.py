from __future__ import annotations

import json
import os
from datetime import date, timezone
from pathlib import Path
from threading import RLock

import duckdb

from .analysis import dashboard_view
from .models import Period, ProductRow, Report
from .reports import template_for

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
CREATE TABLE IF NOT EXISTS report_entities (
    dashboard_id VARCHAR NOT NULL,
    period VARCHAR NOT NULL CHECK (period IN ('current', 'previous')),
    entity VARCHAR NOT NULL,
    day DATE NOT NULL,
    title VARCHAR NOT NULL,
    parent VARCHAR NOT NULL,
    PRIMARY KEY (dashboard_id, period, entity, day)
);
CREATE TABLE IF NOT EXISTS report_metrics (
    dashboard_id VARCHAR NOT NULL,
    period VARCHAR NOT NULL CHECK (period IN ('current', 'previous')),
    entity VARCHAR NOT NULL,
    day DATE NOT NULL,
    metric VARCHAR NOT NULL,
    value BIGINT NOT NULL,
    PRIMARY KEY (dashboard_id, period, entity, day, metric)
);
"""
# Rows from a period-aggregated template have no individual day. They use
# this sentinel so the primary key stays non-null; it never reaches the API.
PERIOD_SENTINEL = "0001-01-01"
LEGACY_METRICS = ("sales_cents", "units", "sessions")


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


STALE_CONFIG_KEYS = {"metric_definitions", "metric_labels", "explore_metrics"}


def _merge_config(stored: dict, template, updates: dict | None = None) -> dict:
    """Rebuild config from template defaults, keeping user overrides.

    Metric metadata comes from the template so it stays correct across
    versions, while explore settings keep whatever the user last chose.
    """

    from .analysis import default_config

    keep = {key: value for key, value in stored.items() if key not in STALE_CONFIG_KEYS}
    merged = {**default_config(template), **keep, **(updates or {})}
    if merged.get("explore_metric") not in template.metric_keys:
        merged["explore_metric"] = default_config(template)["explore_metric"]
    if merged.get("explore_chart") not in ("bar", "pie"):
        merged["explore_chart"] = "bar"
    return merged


class DashboardStore:
    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else data_directory() / "lanshu.duckdb"
        self._lock = RLock()

    def list(self) -> list[dict]:
        with self._lock:
            if not self.path.exists():
                return []
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                records = connection.execute(
                    f"SELECT {HEADER_SQL} FROM dashboards ORDER BY created_at DESC, id DESC"
                ).fetchall()
        return [_summary(dict(zip(HEADER_COLUMNS, record))) for record in records]

    def get(self, dashboard_id: str) -> dict | None:
        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                saved = self._load(connection, dashboard_id)
        return self._view(saved) if saved is not None else None

    @staticmethod
    def _prepare(connection) -> None:
        # Create anything missing, upgrade tables predating the day column,
        # then fold legacy report_rows into the long-table shape.
        DashboardStore._ensure_day_column(connection, "report_entities")
        DashboardStore._ensure_day_column(connection, "report_metrics")
        connection.execute(SCHEMA)
        DashboardStore._migrate_legacy(connection)

    @staticmethod
    def _ensure_day_column(connection, table: str) -> None:
        """Bring a table created before daily rows existed up to the new shape.

        DuckDB cannot add a column to a primary key, so the table is rebuilt
        with the day column included and the existing rows are re-inserted
        under the period sentinel.
        """

        if not DashboardStore._has_table(connection, table):
            return
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table]
        ).fetchall()
        if any(name == "day" for (name,) in columns):
            return
        connection.execute(f"ALTER TABLE {table} RENAME TO {table}_preday")
        connection.execute(SCHEMA)
        if table == "report_entities":
            connection.execute(
                """
                INSERT INTO report_entities (dashboard_id, period, entity, day, title, parent)
                SELECT dashboard_id, period, entity, DATE '0001-01-01', title, parent
                FROM report_entities_preday
                """
            )
        else:
            connection.execute(
                """
                INSERT INTO report_metrics (dashboard_id, period, entity, day, metric, value)
                SELECT dashboard_id, period, entity, DATE '0001-01-01', metric, value
                FROM report_metrics_preday
                """
            )
        connection.execute(f"DROP TABLE {table}_preday")

    @staticmethod
    def _has_table(connection, name: str) -> bool:
        return connection.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [name]
        ).fetchone()[0] > 0

    @staticmethod
    def _migrate_legacy(connection) -> None:
        """Move rows from the pre-long-table schema into entities and metrics."""

        if not DashboardStore._has_table(connection, "report_rows"):
            return
        existing = connection.execute("SELECT count(*) FROM report_entities").fetchone()[0]
        if existing:
            connection.execute("DROP TABLE IF EXISTS report_rows")
            return
        connection.execute(
            """
            INSERT INTO report_entities (dashboard_id, period, entity, day, title, parent)
            SELECT dashboard_id, period, asin, DATE '0001-01-01', title, parent_asin FROM report_rows
            """
        )
        for metric in LEGACY_METRICS:
            connection.execute(
                f"""
                INSERT INTO report_metrics (dashboard_id, period, entity, day, metric, value)
                SELECT dashboard_id, period, asin, DATE '0001-01-01', ?, {metric} FROM report_rows
                """,
                [metric],
            )
        connection.execute("DROP TABLE IF EXISTS report_rows")

    def save(self, dashboard_id: str, report: Report, name: str, config: dict) -> dict:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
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
                            INSERT INTO report_entities
                            SELECT ?, ?, unnest(?::VARCHAR[]), unnest(?::DATE[]),
                                   unnest(?::VARCHAR[]), unnest(?::VARCHAR[])
                            """,
                            [
                                dashboard_id, key,
                                [row.asin for row in period.rows],
                                [row.day or date.min for row in period.rows],
                                [row.title for row in period.rows], [row.parent_asin for row in period.rows],
                            ],
                        )
                        metric_keys, entities, days, values = [], [], [], []
                        for row in period.rows:
                            for metric, value in row.metrics.items():
                                metric_keys.append(metric)
                                entities.append(row.asin)
                                days.append(row.day or date.min)
                                values.append(value)
                        if metric_keys:
                            connection.execute(
                                """
                                INSERT INTO report_metrics
                                SELECT ?, ?, unnest(?::VARCHAR[]), unnest(?::DATE[]),
                                       unnest(?::VARCHAR[]), unnest(?::BIGINT[])
                                """,
                                [dashboard_id, key, entities, days, metric_keys, values],
                            )
                    connection.execute("COMMIT")
                    saved = self._load(connection, dashboard_id)
        return self._view(saved)

    def update(self, dashboard_id: str, *, name: str | None = None, updates: dict | None = None) -> dict | None:
        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                result = connection.execute(
                    "SELECT config FROM dashboards WHERE id = ?", [dashboard_id]
                ).fetchone()
                if result is None:
                    return None
                if updates:
                    template = template_for(
                        connection.execute(
                            "SELECT template FROM dashboards WHERE id = ?", [dashboard_id]
                        ).fetchone()[0]
                    )
                    config = _merge_config(json.loads(result[0]), template, updates)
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
        rows = {"current": {}, "previous": {}}
        for period, entity, day, title, parent in connection.execute(
            """
            SELECT period, entity, day, title, parent
            FROM report_entities WHERE dashboard_id = ? ORDER BY entity, day
            """,
            [dashboard_id],
        ).fetchall():
            rows[period][(entity, day)] = [title, parent, {}]
        for period, entity, day, metric, value in connection.execute(
            """
            SELECT period, entity, day, metric, value
            FROM report_metrics WHERE dashboard_id = ?
            """,
            [dashboard_id],
        ).fetchall():
            rows[period][(entity, day)][2][metric] = value
        periods = {
            key: Period(
                meta[f"{key}_start"], meta[f"{key}_end"], meta[f"{key}_filename"],
                [
                    ProductRow(entity, title, parent, metrics, None if day == date.min else day)
                    for (entity, day), (title, parent, metrics) in sorted(
                        period_rows.items(), key=lambda item: (item[0][0], item[0][1] or date.min)
                    )
                ],
            )
            for key, period_rows in rows.items()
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
        template = template_for(report.template)
        merged = _merge_config(config, template)
        return {**summary, **dashboard_view(report, summary["name"], merged, template)}
