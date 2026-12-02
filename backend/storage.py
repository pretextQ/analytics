from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from datetime import date, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

import duckdb

from .analysis import dashboard_view
from .models import Period, ProductRow, Report
from .reports import (
    TEMPLATES, ReportValidationError, comparison_warnings, sales_basis, template_for, validate_comparison_fields,
)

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
    config JSON NOT NULL,
    current_batch VARCHAR,
    previous_batch VARCHAR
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
CREATE TABLE IF NOT EXISTS batches (
    id VARCHAR PRIMARY KEY,
    template VARCHAR NOT NULL,
    site VARCHAR NOT NULL,
    currency VARCHAR NOT NULL,
    start_date DATE NOT NULL,
    "end_date" DATE NOT NULL,
    filename VARCHAR NOT NULL,
    row_count INTEGER NOT NULL,
    fingerprint VARCHAR NOT NULL,
    is_demo BOOLEAN NOT NULL,
    fields JSON NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (fingerprint)
);
CREATE TABLE IF NOT EXISTS batch_entities (
    batch_id VARCHAR NOT NULL,
    entity VARCHAR NOT NULL,
    day DATE NOT NULL,
    title VARCHAR NOT NULL,
    parent VARCHAR NOT NULL,
    PRIMARY KEY (batch_id, entity, day)
);
CREATE TABLE IF NOT EXISTS batch_metrics (
    batch_id VARCHAR NOT NULL,
    entity VARCHAR NOT NULL,
    day DATE NOT NULL,
    metric VARCHAR NOT NULL,
    value BIGINT NOT NULL,
    PRIMARY KEY (batch_id, entity, day, metric)
);
"""
# Rows from a period-aggregated template have no individual day. They use
# this sentinel so the primary key stays non-null; it never reaches the API.
PERIOD_SENTINEL = "0001-01-01"
LEGACY_METRICS = ("sales_cents", "units", "sessions")


def fingerprint(report_period: Period, template: str, site: str, currency: str, basis: str | None = None) -> str:
    """Identify a batch by what it contains, so a re-upload is recognised.

    Hashing the parsed rows rather than the file bytes means a re-export with
    different quoting or column order still matches, while a corrected report
    that changes any value does not.
    """

    rows = [
        (row.entity, row.day.isoformat() if row.day else None, row.title, row.parent_asin, dict(row.metrics))
        for row in sorted(report_period.rows, key=lambda item: (item.entity, item.day or date.min))
    ]
    content = (template, site, currency, report_period.start.isoformat(), report_period.end.isoformat(), basis, rows)
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _legacy_fingerprint(report_period: Period, template: str, site: str, currency: str) -> str:
    """Find batches saved before free-text fields had an unambiguous encoding."""

    digest = hashlib.sha256()
    digest.update(f"{template}|{site}|{currency}|{report_period.start}|{report_period.end}".encode())
    for row in sorted(report_period.rows, key=lambda item: (item.entity, item.day or date.min)):
        digest.update(f"|{row.entity}|{row.day or ''}|{row.title}|{row.parent_asin}".encode())
        for key in sorted(row.metrics):
            digest.update(f"|{key}={row.metrics[key]}".encode())
    return digest.hexdigest()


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
    overview["entity_key"] = template.entity.key if template else None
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


STALE_CONFIG_KEYS = {"metric_definitions", "metric_labels", "explore_metrics", "composition_metrics"}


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
    if merged.get("explore_metric") not in defaults["explore_metrics"]:
        merged["explore_metric"] = defaults["explore_metric"]
    if merged.get("explore_chart") != "pie" or merged["explore_metric"] not in defaults["composition_metrics"]:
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
        DashboardStore._ensure_batch_columns(connection)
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
    def _ensure_batch_columns(connection) -> None:
        """Add the batch references to a dashboards table that predates them."""

        existing = {
            row[0] for row in connection.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = current_schema() AND table_name = 'dashboards'"
            ).fetchall()
        }
        for column in ("current_batch", "previous_batch"):
            if column not in existing:
                connection.execute(f"ALTER TABLE dashboards ADD COLUMN {column} VARCHAR")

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

    # -- batches -------------------------------------------------------
    #
    # A batch is one imported period: a template, a date range and the
    # normalised rows. Dashboards reference two of them, which lets a new
    # week reuse last week's upload instead of importing it again.

    def save_batch(self, report: Report, period: str) -> str:
        """Store one period as a reusable batch and return its id.

        Re-importing identical content returns the existing batch, so the
        same file uploaded twice does not accumulate duplicates.
        """

        chosen = report.current if period == "current" else report.previous
        return self.save_period(
            chosen, template=report.template, site=report.site, currency=report.currency,
            is_demo=report.is_demo, fields=report.fields.get(period, []),
        )

    def save_period(
        self, chosen: Period, *, template: str, site: str, currency: str,
        is_demo: bool, fields: list[dict],
    ) -> str:
        chosen_template = template_for(template)
        basis = sales_basis(chosen_template, fields)
        print_key = fingerprint(chosen, template, site, currency, basis)
        legacy_key = _legacy_fingerprint(chosen, template, site, currency)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                existing = connection.execute(
                    "SELECT id FROM batches WHERE fingerprint = ?", [print_key],
                ).fetchone()
                if existing is not None:
                    return existing[0]
                legacy = connection.execute(
                    "SELECT id FROM batches WHERE fingerprint = ?", [legacy_key],
                ).fetchone()
                if legacy is not None:
                    saved = self._load_batch(connection, legacy[0])
                    saved_basis = sales_basis(chosen_template, saved["fields"])
                    if fingerprint(saved["period"], template, site, currency, saved_basis) == print_key:
                        return legacy[0]
                batch_id = uuid4().hex
                connection.execute("BEGIN TRANSACTION")
                connection.execute(
                    """
                    INSERT INTO batches (id, template, site, currency, start_date,
                        "end_date", filename, row_count, fingerprint, is_demo, fields)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        batch_id, template, site, currency,
                        chosen.start, chosen.end, chosen.filename, len(chosen.rows),
                        print_key, is_demo, json.dumps(fields),
                    ],
                )
                self._write_rows(connection, "batch", batch_id, chosen.rows)
                connection.execute("COMMIT")
        return batch_id

    @staticmethod
    def _write_rows(connection, kind: str, owner_id: str, rows: list[ProductRow],
                    period: str = "current") -> None:
        """Write one period's rows into the batch or dashboard tables."""

        entities, metrics_table = f"{kind}_entities", f"{kind}_metrics"
        if kind == "batch":
            placeholders, parameters = "?", [owner_id]
        else:
            placeholders, parameters = "?, ?", [owner_id, period]
        if rows:
            connection.execute(
                f"""
                INSERT INTO {entities}
                SELECT {placeholders}, unnest(?::VARCHAR[]), unnest(?::DATE[]),
                       unnest(?::VARCHAR[]), unnest(?::VARCHAR[])
                """,
                parameters + [
                    [row.entity for row in rows],
                    [row.day or date.min for row in rows],
                    [row.title for row in rows],
                    [row.parent_asin for row in rows],
                ],
            )
            metric_keys, entity_ids, days, values = [], [], [], []
            for row in rows:
                for metric, value in row.metrics.items():
                    metric_keys.append(metric)
                    entity_ids.append(row.entity)
                    days.append(row.day or date.min)
                    values.append(value)
            if metric_keys:
                connection.execute(
                    f"""
                    INSERT INTO {metrics_table}
                    SELECT {placeholders}, unnest(?::VARCHAR[]), unnest(?::DATE[]),
                           unnest(?::VARCHAR[]), unnest(?::BIGINT[])
                    """,
                    parameters + [entity_ids, days, metric_keys, values],
                )

    def batch_usage(self, batch_id: str) -> int:
        """How many dashboards currently reference a batch."""

        with self._lock:
            if not self.path.exists():
                return 0
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                row = connection.execute(
                    "SELECT count(*) FROM dashboards WHERE current_batch = ? OR previous_batch = ?",
                    [batch_id, batch_id],
                ).fetchone()
        return row[0]

    def batches(self) -> list[dict]:
        with self._lock:
            if not self.path.exists():
                return []
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                rows = connection.execute(
                    """
                    SELECT id, template, site, currency, start_date, "end_date",
                           filename, row_count, is_demo, created_at AT TIME ZONE 'UTC'
                    FROM batches ORDER BY start_date DESC, created_at DESC
                    """
                ).fetchall()
        return [
            {
                "id": row[0], "template": row[1], "site": row[2], "currency": row[3],
                "start": row[4].isoformat(), "end": row[5].isoformat(),
                "filename": row[6], "row_count": row[7], "is_demo": row[8],
                "created_at": row[9].isoformat(),
                "template_name": TEMPLATES[row[1]].name if row[1] in TEMPLATES else row[1],
                # Group label for the library view; a stored batch may outlive
                # its template, so fall back to a neutral label.
                "category": TEMPLATES[row[1]].category if row[1] in TEMPLATES else "其他",
            }
            for row in rows
        ]

    def batch(self, batch_id: str) -> dict | None:
        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                saved = self._load_batch(connection, batch_id)
        return saved

    @staticmethod
    def _load_batch(connection, batch_id: str) -> dict | None:
        header = connection.execute(
            """
            SELECT id, template, site, currency, start_date, "end_date", filename,
                   row_count, is_demo, fields, created_at AT TIME ZONE 'UTC'
            FROM batches WHERE id = ?
            """,
            [batch_id],
        ).fetchone()
        if header is None:
            return None
        rows: dict[tuple[str, date], list] = {}
        for entity, day, title, parent in connection.execute(
            "SELECT entity, day, title, parent FROM batch_entities WHERE batch_id = ? ORDER BY entity, day",
            [batch_id],
        ).fetchall():
            rows[(entity, day)] = [title, parent, {}]
        for entity, day, metric, value in connection.execute(
            "SELECT entity, day, metric, value FROM batch_metrics WHERE batch_id = ?", [batch_id],
        ).fetchall():
            rows[(entity, day)][2][metric] = value
        period = Period(
            header[4], header[5], header[6],
            [
                ProductRow(entity, title, parent, metrics, None if day == date.min else day)
                for (entity, day), (title, parent, metrics) in sorted(
                    rows.items(), key=lambda item: (item[0][0], item[0][1] or date.min)
                )
            ],
        )
        template = TEMPLATES.get(header[1])
        return {
            "id": header[0], "template": header[1], "site": header[2], "currency": header[3],
            "start": header[4].isoformat(), "end": header[5].isoformat(),
            "filename": header[6], "row_count": header[7], "is_demo": header[8],
            "fields": json.loads(header[9]), "period": period,
            "created_at": header[10].isoformat(),
            "template_name": template.name if template else header[1],
            "category": template.category if template else "其他",
        }

    def batch_period(self, batch_id: str) -> tuple[dict, Period] | None:
        """Load one batch with its metadata, for building a trend series."""

        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                loaded = self._load_batch(connection, batch_id)
        if loaded is None:
            return None
        period = loaded.pop("period")
        return loaded, period

    def save_from_batches(
        self, current_id: str, previous_id: str, report: Report, name: str, config: dict,
    ) -> dict:
        """Write a dashboard that references two existing batches.

        The rows are copied into the dashboard tables so an existing dashboard
        keeps working even if a batch is removed later, and the header records
        which batches it came from.
        """

        dashboard_id = uuid4().hex
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                connection.execute("BEGIN TRANSACTION")
                connection.execute(
                    """
                    INSERT INTO dashboards (
                        id, name, template, site, currency, is_demo,
                        current_start, current_end, current_filename, current_row_count,
                        previous_start, previous_end, previous_filename, previous_row_count,
                        fields, warnings, config, current_batch, previous_batch
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        dashboard_id, name, report.template, report.site, report.currency, report.is_demo,
                        report.current.start, report.current.end, report.current.filename,
                        len(report.current.rows),
                        report.previous.start, report.previous.end, report.previous.filename,
                        len(report.previous.rows),
                        json.dumps(report.fields), json.dumps(report.warnings), json.dumps(config),
                        current_id, previous_id,
                    ],
                )
                self._write_rows(connection, "report", dashboard_id, report.current.rows, "current")
                self._write_rows(connection, "report", dashboard_id, report.previous.rows, "previous")
                connection.execute("COMMIT")
                saved = self._load(connection, dashboard_id)
        return self._view(saved)

    def report_record(self, dashboard_id: str, *, entity: str | None = None) -> tuple[dict, Report] | None:
        """Load report metadata and rows without computing a dashboard view."""

        with self._lock:
            if not self.path.exists():
                return None
            with duckdb.connect(str(self.path)) as connection:
                self._prepare(connection)
                saved = self._load(connection, dashboard_id, entity=entity)
        return (saved[0], saved[1]) if saved is not None else None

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
    def _load(connection, dashboard_id: str, *, entity: str | None = None) -> tuple[dict, Report, dict] | None:
        header = connection.execute(
            f"SELECT {HEADER_SQL}, fields, warnings, config FROM dashboards WHERE id = ?", [dashboard_id]
        ).fetchone()
        if header is None:
            return None
        meta = dict(zip(HEADER_COLUMNS, header))
        rows = {"current": {}, "previous": {}}
        condition = "dashboard_id = ?" if entity is None else "dashboard_id = ? AND entity = ?"
        parameters = [dashboard_id] if entity is None else [dashboard_id, entity]
        for period, row_entity, day, title, parent in connection.execute(
            f"""
            SELECT period, entity, day, title, parent
            FROM report_entities WHERE {condition}
            """,
            parameters,
        ).fetchall():
            rows[period][(row_entity, day)] = [title, parent, {}]
        for period, row_entity, day, metric, value in connection.execute(
            f"""
            SELECT period, entity, day, metric, value
            FROM report_metrics WHERE {condition}
            """,
            parameters,
        ).fetchall():
            rows[period][(row_entity, day)][2][metric] = value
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
        warnings = report.warnings
        if template.daily and template.ratios:
            warnings = comparison_warnings(report.current, report.previous, template)
        try:
            validate_comparison_fields(template, report.fields.get("current", []), report.fields.get("previous", []))
        except ReportValidationError as error:
            warnings = [*warnings, error.errors[0]["message"]]
        merged = _merge_config(config, template)
        return {**summary, **dashboard_view(replace(report, warnings=warnings), summary["name"], merged, template)}
