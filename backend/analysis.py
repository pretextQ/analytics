from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Optional

from .models import EMPTY_METRICS, Period, ProductRow, Report
from .reports import Diagnostics, ReportTemplate, template_for

RULES_VERSION = "amazon-us-v1"
DECLINE_THRESHOLD = Fraction(-1, 10)


def _conversion(units: int, sessions: int) -> Optional[Fraction]:
    return Fraction(units, sessions) if sessions else None


def _row_metrics(row: ProductRow, template: ReportTemplate) -> dict:
    metrics = {spec.key: row.metrics.get(spec.key, 0) for spec in template.metrics}
    for spec in template.ratios:
        metrics[spec.key] = spec.compute(row.metrics)
    return metrics


def _total(period: Period, template: ReportTemplate) -> ProductRow:
    values = {spec.key: sum(row.metrics.get(spec.key, 0) for row in period.rows) for spec in template.metrics}
    return ProductRow("", "", "", values)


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
    if presence == "previous_only":
        return ["该商品仅出现在上期文件，本期加总按 0 处理。"], ["核查本期导出是否完整，以及商品是否在售或缺货。"]
    if presence == "current_only":
        return ["该商品仅出现在本期文件，上期加总按 0 处理。"], ["核查上期导出范围或商品首次上架日期。"]

    observations, suggestions = [], []
    sessions_metric = rules.traffic
    if not previous.metrics.get(sessions_metric, 0) or not current.metrics.get(sessions_metric, 0):
        observations.append("至少一期商品会话数为 0，无法比较两期单位会话销量比。")
    if changes[rules.primary]["absolute"] >= 0:
        return observations or ["本期销售额持平或上升。"], suggestions

    observations.append("本期订购商品销售额低于上期。")
    sessions_change = _relative(
        current.metrics.get(sessions_metric, 0), previous.metrics.get(sessions_metric, 0)
    )
    conversion_change = _relative(
        _conversion(
            current.metrics.get("units", 0), current.metrics.get(sessions_metric, 0),
        ),
        _conversion(
            previous.metrics.get("units", 0), previous.metrics.get(sessions_metric, 0),
        ),
    )
    if sessions_change is not None and sessions_change <= DECLINE_THRESHOLD:
        observations.append("商品会话数较上期下滑至少 10%。")
        suggestions.append("核查自然曝光、广告投放、搜索排名和库存可售状态。")
    if conversion_change is not None and conversion_change <= DECLINE_THRESHOLD:
        observations.append("单位会话销量比较上期下滑至少 10%。")
        suggestions.append("核查价格、促销、购物车占有率和详情页近期变化。")
    numerator, denominator = rules.unit_price_numerator, rules.unit_price_denominator
    if current.metrics.get(denominator, 0) and previous.metrics.get(denominator, 0):
        unit_sales_change = _relative(
            Fraction(current.metrics.get(numerator, 0), current.metrics.get(denominator, 0)),
            Fraction(previous.metrics.get(numerator, 0), previous.metrics.get(denominator, 0)),
        )
        if unit_sales_change is not None and unit_sales_change <= DECLINE_THRESHOLD:
            observations.append("每件订购商品的平均销售额较上期下滑至少 10%。")
            suggestions.append("核查定价和折扣变化。")
    if not suggestions:
        suggestions.append("核查日期范围、运营记录与每日数据，定位下滑发生的时间。")
    return observations, suggestions


def _product(
    asin: str, current_by_asin: dict, previous_by_asin: dict, template: ReportTemplate,
) -> dict:
    current = current_by_asin.get(asin, None)
    previous = previous_by_asin.get(asin, None)
    presence = "both"
    if current is None:
        presence, current = "previous_only", ProductRow(asin, "", "", EMPTY_METRICS)
    elif previous is None:
        presence, previous = "current_only", ProductRow(asin, "", "", EMPTY_METRICS)
    comparison = _comparison(current, previous, template)
    rules = template.diagnostics
    if rules is None:
        observations, suggestions = [], []
    else:
        observations, suggestions = _diagnostics(current, previous, presence, comparison["changes"], template, rules)
    return {
        "asin": asin,
        "title": current.title or previous.title or asin,
        "parent_asin": current.parent_asin or previous.parent_asin,
        "presence": presence,
        "observations": observations,
        "suggestions": suggestions,
        **comparison,
    }


def analyze(report: Report, rules_version: str = RULES_VERSION, template: ReportTemplate | None = None) -> dict:
    if rules_version != RULES_VERSION:
        raise ValueError(f"Unsupported analysis rules version: {rules_version}")
    template = template if template is not None else template_for(report.template)
    current_by_asin = {row.asin: row for row in report.current.rows}
    previous_by_asin = {row.asin: row for row in report.previous.rows}
    products = [
        _product(asin, current_by_asin, previous_by_asin, template)
        for asin in current_by_asin.keys() | previous_by_asin.keys()
    ]
    primary = template.diagnostics.primary if template.diagnostics else (template.metrics[0].key if template.metrics else "sales_cents")
    products.sort(key=lambda row: (-row["current"].get(primary, 0), row["asin"]))
    declines = sorted(
        (row for row in products if row["changes"].get(primary, {}).get("absolute", 0) < 0),
        key=lambda row: (row["changes"][primary]["absolute"], row["asin"]),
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
        return {"available": False, "days": [], "series": {}}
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
    return {
        "available": bool(days),
        "days": [day.isoformat() for day in days],
        "series": series,
    }


def joined_series(
    sales_rows, inventory_rows, *, entity: str = "asin", primary: str = "sales_cents",
) -> dict:
    """Join two daily row sets by (entity, day) and expose paired series.

    Both sides are keyed by the same entity and must share the same day
    axis; days present on one side only are reported rather than zeroed,
    because a missing inventory snapshot is not an empty shelf.
    """

    def index(rows):
        return {(row.asin, row.day): row.metrics for row in rows if row.day is not None}

    left, right = index(sales_rows), index(inventory_rows)
    days = sorted({day for _, day in left} | {day for _, day in right})
    entities = sorted({asin for asin, _ in left} | {asin for asin, _ in right})
    pairs = {
        asin: [
            {
                "day": day.isoformat(),
                "sales": left.get((asin, day), {}).get(primary),
                "inventory": right.get((asin, day), {}).get("available"),
            }
            for day in days
        ]
        for asin in entities
    }
    matched = sum(1 for asin in entities for day in days if (asin, day) in left and (asin, day) in right)
    return {
        "entities": entities,
        "days": [day.isoformat() for day in days],
        "pairs": pairs,
        "matched": matched,
        "sales_only": sum(1 for asin in entities for day in days if (asin, day) in left and (asin, day) not in right),
        "inventory_only": sum(1 for asin in entities for day in days if (asin, day) not in left and (asin, day) in right),
        "primary": primary,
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
        "metrics": [
            {"key": spec.key, "label": spec.label, "kind": spec.kind, "ratio": False}
            for spec in template.metrics
        ] + [
            {"key": spec.key, "label": spec.label, "kind": "ratio", "ratio": True}
            for spec in template.ratios
        ],
        "analysis": analyze(report, config["rules_version"], template),
    }
