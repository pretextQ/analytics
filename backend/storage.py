from __future__ import annotations

import json
import os
from datetime import date, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

import duckdb

from .analysis import dashboard_view
from .models import Period, ProductRow, Report
from .reports import TEMPLATES, template_for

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
CREATE TABLE IF NOT EXISTS dashboard_links (
    id VARCHAR PRIMARY KEY,
    left_id VARCHAR NOT NULL,
    right_id VARCHAR NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (left_id, right_id)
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
    template = TEMPLATES.get(record["template"])
    overview["linkable"] = bool(template and template.daily and template.linkable_metric)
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
    defaults = default_config(template)
    # A dashboard written under older analysis rules is recomputed with the
    # current ones; the stored version is metadata, not a hard gate.
    if keep.get("rules_version") != defaults["rules_version"]:
        keep["rules_version"] = defaults["rules_version"]
    merged = {**defaults, **keep, **(updates or {})}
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

        backup = f"{table}_preday"
        tables = dict(connection.execute(
            "SELECT table_name, bool_or(column_name = 'day') FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name IN (?, ?)"
            " GROUP BY table_name", [table, backup],
        ).fetchall())
        needs_rename = tables.get(table) is False
        if not needs_rename and backup not in tables:
            return

        details = "title, parent" if table == "report_entities" else "metric, value"
        connection.execute("BEGIN TRANSACTION")
        try:
            if needs_rename:
                connection.execute(f"ALTER TABLE {table} RENAME TO {backup}")
            connection.execute(SCHEMA)
            # An older build could stop before copying, or after copying but
            # before dropping the backup. Preserve any rows already in place.
            connection.execute(f"""
                INSERT INTO {table} (dashboard_id, period, entity, day, {details})
                SELECT dashboard_id, period, entity, DATE '0001-01-01', {details}
                FROM {backup}
                ON CONFLICT DO NOTHING
            """)
            connection.execute(f"DROP TABLE {backup}")
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _has_table(connection, name: str) -> bool:
        return connection.execute(
            "SELECT count(*) FROM information_schema.tables"
            " WHERE table_schema = current_schema() AND table_name = ?", [name]
        ).fetchone()[0] > 0

    @staticmethod
    def _migrate_legacy(connection) -> None:
        """Move rows from the pre-long-table schema into entities and metrics."""

        if not DashboardStore._has_table(connection, "report_rows"):
            return
        # Only skip rows that were already migrated: a previous run may have
        # stopped halfway, and dropping the legacy table outright would lose
        # every dashboard that had not been copied yet.
        connection.execute("BEGIN TRANSACTION")
        try:
            connection.execute(
                """
                INSERT INTO report_entities (dashboard_id, period, entity, day, title, parent)
                SELECT dashboard_id, period, asin, DATE '0001-01-01', title, parent_asin
                FROM report_rows AS legacy
                WHERE NOT EXISTS (
                    SELECT 1 FROM report_entities AS done
                    WHERE done.dashboard_id = legacy.dashboard_id
                )
                """
            )
            for metric in LEGACY_METRICS:
                connection.execute(
                    f"""
                    INSERT INTO report_metrics (dashboard_id, period, entity, day, metric, value)
                    SELECT dashboard_id, period, asin, DATE '0001-01-01', ?, {metric}
                    FROM report_rows AS legacy
                    WHERE NOT EXISTS (
                        SELECT 1 FROM report_metrics AS done
                        WHERE done.dashboard_id = legacy.dashboard_id AND done.metric = ?
                    )
                    """,
                    [metric, metric],
                )
            connection.execute("DROP TABLE IF EXISTS report_rows")
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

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
                                [row.entity for row in period.rows],
                                [row.day or date.min for row in period.rows],
                                [row.title for row in period.rows], [row.parent_asin for row in period.rows],
                            ],
                        )
                        metric_keys, entities, days, values = [], [], [], []
                        for row in period.rows:
                            for metric, value in row.metrics.items():
                                metric_keys.append(metric)
                                entities.append(row.entity)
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

    def report(self, dashboard_id: str) -> Report | None:
        """Load the stored report without computing the dashboard view."""

        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                saved = self._load(connection, dashboard_id)
        return saved[1] if saved is not None else None

    def period_rows(self, dashboard_id: str, period: str) -> list[ProductRow]:
        with self._lock:
            if not self.path.exists():
                return []
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                saved = self._load(connection, dashboard_id)
        if saved is None:
            return []
        _, report, _ = saved
        chosen = report.current if period == "current" else report.previous
        return list(chosen.rows)

    def link(self, left_id: str, right_id: str) -> dict | None:
        if left_id == right_id:
            raise ValueError("不能关联同一张看板。")
        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                existing = connection.execute(
                    "SELECT id, left_id, right_id FROM dashboard_links"
                    " WHERE (left_id = ? AND right_id = ?) OR (left_id = ? AND right_id = ?)",
                    [left_id, right_id, right_id, left_id],
                ).fetchone()
                if existing is not None:
                    # Report the stored orientation, not the caller's argument
                    # order, so both directions return the same row.
                    return {"id": existing[0], "left_id": existing[1], "right_id": existing[2]}
                link_id = uuid4().hex
                connection.execute(
                    "INSERT INTO dashboard_links (id, left_id, right_id) VALUES (?, ?, ?)",
                    [link_id, left_id, right_id],
                )
        return {"id": link_id, "left_id": left_id, "right_id": right_id}

    def links(self, dashboard_id: str) -> list[dict]:
        with self._lock:
            if not self.path.exists():
                return []
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                rows = connection.execute(
                    """
                    SELECT l.id, l.left_id, l.right_id,
                           COALESCE(ld.name, ''), COALESCE(rd.name, ''),
                           COALESCE(ld.template, ''), COALESCE(rd.template, '')
                    FROM dashboard_links l
                    LEFT JOIN dashboards ld ON ld.id = l.left_id
                    LEFT JOIN dashboards rd ON rd.id = l.right_id
                    WHERE l.left_id = ? OR l.right_id = ?
                    """,
                    [dashboard_id, dashboard_id],
                ).fetchall()
        links = []
        for link_id, left_id, right_id, left_name, right_name, left_template, right_template in rows:
            other_id = right_id if left_id == dashboard_id else left_id
            links.append({
                "id": link_id,
                "dashboard_id": other_id,
                "name": right_name if left_id == dashboard_id else left_name,
                "template": right_template if left_id == dashboard_id else left_template,
            })
        return links

    def unlink(self, link_id: str) -> bool:
        with self._lock:
            if not self.path.exists():
                return False
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                exists = connection.execute(
                    "SELECT 1 FROM dashboard_links WHERE id = ?", [link_id]
                ).fetchone()
                if exists is None:
                    return False
                connection.execute("DELETE FROM dashboard_links WHERE id = ?", [link_id])
        return True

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
