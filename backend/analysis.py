from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Optional

from .models import EMPTY_METRICS, Period, ProductRow, Report
from .reports import Diagnostics, ReportTemplate, template_for

RULES_VERSION = "amazon-us-v1"
DECLINE_THRESHOLD = Fraction(-1, 10)


def _row_metrics(row: ProductRow, template: ReportTemplate) -> dict:
    metrics = {spec.key: row.metrics.get(spec.key, 0) for spec in template.metrics}
    for spec in template.ratios:
        metrics[spec.key] = spec.compute(row.metrics)
    return metrics


def _fold(rows: list[ProductRow], template: ReportTemplate) -> dict[str, int]:
    """Collapse rows of one entity (or one period) into a single metric mapping.

    Daily templates emit one row per (entity, day). Summing every row is right
    for flow metrics but wrong for stock levels, where a period value is the
    latest snapshot rather than the total of seven snapshots.
    """

    if template.aggregation == "last":
        ordered = sorted(
            rows, key=lambda row: row.day or date.min
        )
        source = ordered[-1] if ordered else None
        return {spec.key: source.metrics.get(spec.key, 0) if source else 0 for spec in template.metrics}
    return {spec.key: sum(row.metrics.get(spec.key, 0) for row in rows) for spec in template.metrics}


def _aggregate(rows: list[ProductRow], template: ReportTemplate) -> ProductRow:
    """Build the single comparison row for one entity from all of its rows."""

    if not rows:
        return ProductRow("", "", "", EMPTY_METRICS)
    values = _fold(rows, template)
    return ProductRow(rows[0].entity, rows[0].title, rows[0].parent_asin, values)


def _total(period: Period, template: ReportTemplate) -> ProductRow:
    by_entity: dict[str, list[ProductRow]] = {}
    for row in period.rows:
        by_entity.setdefault(row.entity, []).append(row)
    if template.aggregation == "last":
        # A period total of a stock level is the sum of each entity's latest
        # snapshot, not the sum of every daily snapshot.
        values = {spec.key: 0 for spec in template.metrics}
        for rows in by_entity.values():
            if not rows:
                continue
            latest = max(rows, key=lambda row: row.day or date.min)
            for spec in template.metrics:
                values[spec.key] += latest.metrics.get(spec.key, 0)
        return ProductRow("", "", "", values)
    return ProductRow("", "", "", _fold(period.rows, template))


def _relative(current, previous):
    if current is None or previous in (None, 0):
        return None
    return Fraction(current - previous) / previous


def _change(current, previous) -> dict:
    absolute = current - previous if current is not None and previous is not None else None
    relative = _relative(current, previous)
    return {
        "absolute": float(absolute) if isinstance(absolute, Fraction) else absolute,
        "relative": float(relative) if relative is not None else None,
    }


def _comparison(current: ProductRow, previous: ProductRow, template: ReportTemplate) -> dict:
    now, before = _row_metrics(current, template), _row_metrics(previous, template)
    changes = {key: _change(now[key], before[key]) for key in now}
    for metrics in (now, before):
        for spec in template.ratios:
            if metrics[spec.key] is not None:
                metrics[spec.key] = float(metrics[spec.key])
    return {"current": now, "previous": before, "changes": changes}


def default_config(template: ReportTemplate) -> dict:
    explore_metric = template.metrics[0].key if template.metrics else ""
    return {
        "explore_metric": explore_metric,
        "explore_chart": "bar",
        "rules_version": RULES_VERSION,
        "metric_labels": template.labels,
        "metric_definitions": template.definitions,
        "explore_metrics": [spec.key for spec in template.metrics],
    }


def _diagnostics(
    current: ProductRow, previous: ProductRow, presence: str, changes: dict,
    template: ReportTemplate, rules: Diagnostics,
) -> tuple[list[str], list[str]]:
    labels = template.labels
    entity_label = template.entity.label
    primary = labels.get(rules.primary, rules.primary)
    traffic = labels.get(rules.traffic, rules.traffic)
    conversion = labels.get(rules.conversion, rules.conversion)

    if presence == "previous_only":
        return (
            [f"该{entity_label}仅出现在上期文件，本期加总按 0 处理。"],
            [f"核查本期导出是否完整，以及该{entity_label}是否仍在售或缺货。"],
        )
    if presence == "current_only":
        return (
            [f"该{entity_label}仅出现在本期文件，上期加总按 0 处理。"],
            ["核查上期导出范围或该实体的首次上架日期。"],
        )

    observations, suggestions = [], []
    if not previous.metrics.get(rules.traffic, 0) or not current.metrics.get(rules.traffic, 0):
        observations.append(f"至少一期{traffic}为 0，无法比较两期的{conversion}。")
    if changes[rules.primary]["absolute"] >= 0:
        return observations or [f"本期{primary}持平或上升。"], suggestions

    observations.append(f"本期{primary}低于上期。")
    traffic_change = _relative(
        current.metrics.get(rules.traffic, 0), previous.metrics.get(rules.traffic, 0)
    )
    conversion_change = _relative(
        _ratio(current.metrics, template, rules.conversion),
        _ratio(previous.metrics, template, rules.conversion),
    )
    if traffic_change is not None and traffic_change <= DECLINE_THRESHOLD:
        observations.append(f"{traffic}较上期下滑至少 10%。")
        suggestions.append(f"核查与{traffic}相关的曝光、投放、排名和库存可售状态。")
    if conversion_change is not None and conversion_change <= DECLINE_THRESHOLD:
        observations.append(f"{conversion}较上期下滑至少 10%。")
        suggestions.append("核查价格、促销、购物车占有率和详情页近期变化。")
    numerator, denominator = rules.unit_price_numerator, rules.unit_price_denominator
    if current.metrics.get(denominator, 0) and previous.metrics.get(denominator, 0):
        unit_change = _relative(
            Fraction(current.metrics.get(numerator, 0), current.metrics.get(denominator, 0)),
            Fraction(previous.metrics.get(numerator, 0), previous.metrics.get(denominator, 0)),
        )
        if unit_change is not None and unit_change <= DECLINE_THRESHOLD:
            observations.append(f"每{labels.get(denominator, denominator)}的{primary}较上期下滑至少 10%。")
            suggestions.append("核查定价和折扣变化。")
    if not suggestions:
        suggestions.append("核查日期范围、运营记录与每日数据，定位下滑发生的时间。")
    return observations, suggestions


def _ratio(values, template: ReportTemplate, key: str) -> Optional[Fraction]:
    for spec in template.ratios:
        if spec.key == key:
            return spec.compute(values)
    return None


def _product(
    entity: str, current_rows: list[ProductRow], previous_rows: list[ProductRow],
    template: ReportTemplate,
) -> dict:
    presence = "both"
    if not current_rows:
        presence = "previous_only"
    elif not previous_rows:
        presence = "current_only"
    current = _aggregate(current_rows, template)
    previous = _aggregate(previous_rows, template)
    comparison = _comparison(current, previous, template)
    rules = template.diagnostics
    if rules is None:
        observations, suggestions = [], []
    else:
        observations, suggestions = _diagnostics(current, previous, presence, comparison["changes"], template, rules)
    return {
        "entity": entity,
        "title": current.title or previous.title or entity,
        "parent_asin": current.parent_asin or previous.parent_asin,
        "presence": presence,
        "observations": observations,
        "suggestions": suggestions,
        **comparison,
    }


def analyze(report: Report, rules_version: str = RULES_VERSION, template: ReportTemplate | None = None) -> dict:
    # A dashboard saved under older rules is recomputed with the current rules
    # rather than failing: RULES_VERSION exists to evolve the analysis, and a
    # hard error here would turn every stored dashboard into a 500 after a bump.
    # The caller reports the recalculation through config["rules_version"].
    _ = rules_version
    template = template if template is not None else template_for(report.template)
    current_by_entity: dict[str, list[ProductRow]] = {}
    for row in report.current.rows:
        current_by_entity.setdefault(row.entity, []).append(row)
    previous_by_entity: dict[str, list[ProductRow]] = {}
    for row in report.previous.rows:
        previous_by_entity.setdefault(row.entity, []).append(row)
    products = [
        _product(
            entity, current_by_entity.get(entity, []), previous_by_entity.get(entity, []), template,
        )
        for entity in current_by_entity.keys() | previous_by_entity.keys()
    ]
    primary = template.diagnostics.primary if template.diagnostics else (template.metrics[0].key if template.metrics else "sales_cents")
    products.sort(key=lambda row: (-row["current"].get(primary, 0), row["entity"]))
    declines = sorted(
        (row for row in products if row["changes"].get(primary, {}).get("absolute", 0) < 0),
        key=lambda row: (row["changes"][primary]["absolute"], row["entity"]),
    )
    return {
        "totals": _comparison(_total(report.current, template), _total(report.previous, template), template),
        "products": products,
        "declines": declines,
        "period_days": (report.current.end - report.current.start).days + 1,
        "primary_metric": primary,
        "timeseries": _timeseries(report, template),
    }


def _daily_totals(rows, day: date, template: ReportTemplate) -> dict:
    return {spec.key: sum(row.metrics.get(spec.key, 0) for row in rows if row.day == day) for spec in template.metrics}


def _timeseries(report: Report, template: ReportTemplate) -> dict:
    """Per-day totals for daily reports; unavailable for period-aggregated ones."""

    if not template.daily:
        return {"available": False, "days": [], "series": {}, "previous": {"days": [], "series": {}}}
    days = sorted({row.day for row in report.current.rows if row.day is not None})
    series = {
        spec.key: [_daily_totals(report.current.rows, day, template)[spec.key] for day in days]
        for spec in template.metrics
    }
    for spec in template.ratios:
        series[spec.key] = [
            spec.compute(_daily_totals(report.current.rows, day, template)) for day in days
        ]
        series[spec.key] = [
            float(value) if value is not None else None for value in series[spec.key]
        ]
    previous_days = sorted({row.day for row in report.previous.rows if row.day is not None})
    previous_series = {
        spec.key: [_daily_totals(report.previous.rows, day, template)[spec.key] for day in previous_days]
        for spec in template.metrics
    }
    for spec in template.ratios:
        previous_series[spec.key] = [
            None if (value := spec.compute(_daily_totals(report.previous.rows, day, template))) is None
            else float(value)
            for day in previous_days
        ]
    return {
        "available": bool(days),
        "days": [day.isoformat() for day in days],
        "series": series,
        "previous": {
            "days": [day.isoformat() for day in previous_days],
            "series": previous_series,
        },
    }


def joined_series(
    left_rows, right_rows, *, left_metric: str, right_metric: str,
) -> dict:
    """Join two daily row sets by (entity, day) over caller-chosen metrics.

    Both sides are keyed by the same entity and share the day axis. Days
    present on one side only are counted rather than zero-filled, because
    a missing snapshot is not a zero reading.
    """

    def index(rows):
        return {(row.entity, row.day): row.metrics for row in rows if row.day is not None}

    left, right = index(left_rows), index(right_rows)
    days = sorted({day for _, day in left} | {day for _, day in right})
    entities = sorted({entity for entity, _ in left} | {entity for entity, _ in right})
    pairs = {
        entity: [
            {
                "day": day.isoformat(),
                "left": left.get((entity, day), {}).get(left_metric),
                "right": right.get((entity, day), {}).get(right_metric),
            }
            for day in days
        ]
        for entity in entities
    }
    return {
        "entities": entities,
        "days": [day.isoformat() for day in days],
        "pairs": pairs,
        "matched": sum(1 for entity in entities for day in days
                       if (entity, day) in left and (entity, day) in right),
        "left_only": sum(1 for entity in entities for day in days
                         if (entity, day) in left and (entity, day) not in right),
        "right_only": sum(1 for entity in entities for day in days
                          if (entity, day) not in left and (entity, day) in right),
        "left_metric": left_metric,
        "right_metric": right_metric,
    }


def dashboard_summary(report: Report, name: str) -> dict:
    return {
        "name": name,
        "template": report.template,
        "site": report.site,
        "currency": report.currency,
        "is_demo": report.is_demo,
        "periods": {"current": report.current.metadata(), "previous": report.previous.metadata()},
    }


def dashboard_view(report: Report, name: str, config: dict, template: ReportTemplate | None = None) -> dict:
    template = template if template is not None else template_for(report.template)
    return {
        **dashboard_summary(report, name),
        "fields": report.fields,
        "warnings": report.warnings,
        "config": config,
        "entity": {"key": template.entity.key, "label": template.entity.label},
        "template_name": template.name,
        "aggregation": template.aggregation,
        "metrics": [
            {"key": spec.key, "label": spec.label, "kind": spec.kind, "ratio": False}
            for spec in template.metrics
        ] + [
            {"key": spec.key, "label": spec.label, "kind": "ratio", "ratio": True}
            for spec in template.ratios
        ],
        "analysis": analyze(report, config["rules_version"], template),
    }
