"""CSV export for the comparison and joined views.

Two rules shape this module:

* The exported file must agree with the dashboard. Amounts stay integer cents
  and are written as plain decimals, ratios keep their null state, and a
  snapshot date travels with the row it belongs to.
* A cell that a spreadsheet would evaluate as a formula must not be written
  as one. Titles and campaign names come from an uploaded CSV, so they are
  untrusted input.
"""

from __future__ import annotations

import csv
import io
from fractions import Fraction

from .models import Report, round_money_cents
from .reports import ReportTemplate, template_for

# Excel, LibreOffice and Sheets all treat a leading one of these as a formula.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value: str) -> str:
    """Neutralise a cell that a spreadsheet would otherwise execute.

    The value is prefixed with an apostrophe, which spreadsheets strip on
    display, so the cell reads the same while staying inert.
    """

    if value and value[0] in FORMULA_PREFIXES:
        return "'" + value
    return value


def _decimal(cents) -> str:
    """Render cents as a plain decimal, without a currency symbol.

    Imported metrics are integer cents, but a derived average (such as an
    average order value) is fractional, so both shapes are accepted.
    """

    sign = "-" if cents < 0 else ""
    magnitude = abs(round_money_cents(cents))
    return f"{sign}{magnitude // 100}.{magnitude % 100:02d}"


def _ratio(value: Fraction | None) -> str:
    """Render a ratio as a percentage; a missing ratio is an empty cell."""

    if value is None:
        return ""
    return f"{float(value) * 100:.2f}%"


def _writer() -> tuple[io.StringIO, "csv.writer"]:
    buffer = io.StringIO(newline="")
    # A BOM makes Excel open UTF-8 Chinese text correctly.
    buffer.write("\ufeff")
    return buffer, csv.writer(buffer, lineterminator="\r\n")


def _metric_columns(template: ReportTemplate) -> list[tuple[str, str, str]]:
    """(key, header suffix, kind) for every metric, derived ones last."""

    return [(spec.key, spec.label, spec.kind) for spec in template.metrics] + [
        # A share exports as a percentage; an average exports in its own unit so
        # a spreadsheet can keep computing with it.
        (spec.key, spec.label, "ratio" if spec.is_ratio else spec.unit)
        for spec in template.ratios
    ]


def _cell(kind: str, value) -> str:
    if value is None:
        return ""
    if kind == "money":
        return _decimal(value)
    if kind == "ratio":
        return _ratio(value)
    if kind == "count" and isinstance(value, Fraction):
        # Derived averages arrive as Fractions; write plain decimal text.
        return f"{float(value):.2f}"
    return str(value)


def comparison_csv(report: Report, rows: list[dict], template: ReportTemplate | None = None) -> str:
    """Export the filtered entity comparison, one row per entity.

    Every row carries both periods, the change, and the snapshot dates the
    values were taken from, so the file stands on its own without the app.
    """

    template = template if template is not None else template_for(report.template)
    columns = _metric_columns(template)
    snapshots = template.aggregation == "last"
    header = [
        template.entity.label,
        template.entity.label + "编号",
        "商品名称",
        "上级 ASIN" if template.parent_field else "上级",
        "周期覆盖",
        "对照期开始", "对照期结束", "对照期文件",
        "本期开始", "本期结束", "本期文件",
    ]
    for key, label, _kind in columns:
        header.extend([f"对照期{label}", f"本期{label}", f"{label}变化"])
        if snapshots:
            header.extend([f"对照期{label}快照日期", f"本期{label}快照日期"])

    buffer, writer = _writer()
    writer.writerow(header)
    for row in rows:
        line = [
            safe_text(row.get("title") or row["entity"]),
            safe_text(row["entity"]),
            safe_text(row.get("title") or ""),
            safe_text(row.get("parent_asin") or ""),
            {"both": "两期均有", "current_only": "仅本期", "previous_only": "仅对照期"}[row["presence"]],
            report.previous.start.isoformat(), report.previous.end.isoformat(),
            safe_text(report.previous.filename),
            report.current.start.isoformat(), report.current.end.isoformat(),
            safe_text(report.current.filename),
        ]
        for key, _label, kind in columns:
            change = (row["changes"].get(key) or {}).get("absolute")
            line.extend([
                _cell(kind, row["previous"].get(key)),
                _cell(kind, row["current"].get(key)),
                _cell(kind, change),
            ])
            if snapshots:
                dates = row.get("snapshot_dates") or {}
                line.extend([dates.get("previous") or "", dates.get("current") or ""])
        writer.writerow(line)
    return buffer.getvalue()


def joined_csv(join: dict, left: dict, right: dict) -> str:
    """Export the joined daily detail for every entity, in day order.

    A day observed on only one side keeps an empty cell for the other side
    rather than a zero, matching the chart and the on-screen table.
    """

    left_label = join["left_label"]["label"]
    right_label = join["right_label"]["label"]
    left_period, right_period = left["periods"]["current"], right["periods"]["current"]
    sources = [
        safe_text(left["name"]), safe_text(right["name"]),
        left_period["start"], left_period["end"], safe_text(left_period["filename"]),
        right_period["start"], right_period["end"], safe_text(right_period["filename"]),
    ]
    buffer, writer = _writer()
    writer.writerow([
        "实体", "站点", "日期", left_label, right_label,
        "左看板", "右看板",
        "左看板本期开始", "左看板本期结束", "左看板本期文件",
        "右看板本期开始", "右看板本期结束", "右看板本期文件",
    ])
    for entity in join["entities"]:
        for point in join["pairs"][entity]:
            writer.writerow([
                safe_text(entity),
                point.get("site") or join.get("left_site") or "",
                point["day"],
                _cell(join["left_label"].get("kind", "count"), point["left"]),
                _cell(join["right_label"].get("kind", "count"), point["right"]),
                *sources,
            ])
    return buffer.getvalue()
