from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Optional

from .models import EMPTY_METRICS, Period, ProductRow, Report, inline_label
from .reports import Diagnostics, ReportTemplate, template_for

RULES_VERSION = "amazon-us-v1"
DECLINE_THRESHOLD = Fraction(-1, 10)


def _row_metrics(row: ProductRow, template: ReportTemplate) -> dict:
    metrics = {spec.key: row.metrics.get(spec.key, 0) for spec in template.metrics}
    for spec in template.ratios:
        metrics[spec.key] = spec.compute(row.metrics)
    return metrics


def _sum_rows(rows: list[ProductRow], template: ReportTemplate) -> dict[str, int]:
    return {spec.key: sum(row.metrics.get(spec.key, 0) for row in rows) for spec in template.metrics}


def _aggregate(rows: list[ProductRow], template: ReportTemplate) -> ProductRow:
    """Build the single comparison row for one entity from all of its rows."""

    if not rows:
        return ProductRow("", "", "", EMPTY_METRICS)
    first = rows[0]
    if template.aggregation == "last":
        snapshot = max(rows, key=lambda row: row.day or date.min)
        return ProductRow(first.entity, first.title, first.parent_asin, snapshot.metrics, snapshot.day)
    return ProductRow(first.entity, first.title, first.parent_asin, _sum_rows(rows, template))


def _total(period: Period, template: ReportTemplate) -> ProductRow:
    if template.aggregation == "last":
        by_entity: dict[str, list[ProductRow]] = {}
        for row in period.rows:
            by_entity.setdefault(row.entity, []).append(row)
        snapshots = [_aggregate(rows, template) for rows in by_entity.values()]
        return ProductRow("", "", "", _sum_rows(snapshots, template))
    return ProductRow("", "", "", _sum_rows(period.rows, template))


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


def _money_text(cents: int) -> str:
    """Render integer cents the way the interface does, for use in prose."""

    sign = "−" if cents < 0 else ""
    magnitude = abs(cents)
    return f"{sign}${magnitude // 100:,}.{magnitude % 100:02d}"


def _percent_text(ratio) -> str:
    return f"{float(ratio) * 100:.2f}%"


def _value_text(template: ReportTemplate, key: str, value) -> str:
    """Format one metric value using the template's declared kind."""

    for spec in template.metrics:
        if spec.key == key:
            return _money_text(value) if spec.kind == "money" else f"{value:,}"
    for spec in template.ratios:
        if spec.key == key:
            return "—" if value is None else _percent_text(value)
    return f"{value}"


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
    entity_label = inline_label(template.entity.label)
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
    primary_change = changes[rules.primary]
    now_text = _value_text(template, rules.primary, current.metrics.get(rules.primary, 0))
    before_text = _value_text(template, rules.primary, previous.metrics.get(rules.primary, 0))
    if primary_change["absolute"] is None or primary_change["absolute"] >= 0:
        return observations + [f"本期{primary}为 {now_text}，上期为 {before_text}，持平或上升。"], suggestions

    relative = primary_change["relative"]
    if relative is None:
        observations.append(f"本期{primary}为 {now_text}，上期为 {before_text}。")
    else:
        observations.append(
            f"本期{primary}为 {now_text}，上期为 {before_text}，下降 {_percent_text(abs(relative))}。"
        )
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
            numerator_label = labels[numerator]
            denominator_label = labels[denominator]
            observations.append(f"{numerator_label} ÷ {denominator_label} 的比值较上期下滑至少 10%。")
            if numerator == rules.primary:
                suggestions.append("核查定价和折扣变化。")
            else:
                suggestions.append(f"核查{numerator_label}和{denominator_label}的变化。")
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
    product = {
        "entity": entity,
        "title": current.title or previous.title or entity,
        # Templates without a parent column store ""; report it as missing so
        # the interface can omit the line instead of rendering an empty parent.
        "parent_asin": (current.parent_asin or previous.parent_asin) or None,
        "presence": presence,
        "observations": observations,
        "suggestions": suggestions,
        **comparison,
    }
    if template.aggregation == "last":
        product["snapshot_dates"] = {
            "current": current.day.isoformat() if current.day is not None else None,
            "previous": previous.day.isoformat() if previous.day is not None else None,
        }
    return product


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


def _period_series(rows, template: ReportTemplate) -> tuple[list[date], dict]:
    """Accumulate one period's daily totals in a single pass.

    The previous implementation rescanned every row for each (day, metric)
    pair, which is quadratic in the number of days. Adding raw metrics per day
    first and deriving ratios from those totals afterwards keeps the same
    output while touching each row once.

    Ratios are computed from the day's summed numerator and denominator, not
    from an average of row-level ratios, so a zero denominator stays null.
    """

    totals: dict[date, dict[str, int]] = {}
    for row in rows:
        if row.day is None:
            continue
        bucket = totals.get(row.day)
        if bucket is None:
            bucket = totals[row.day] = {spec.key: 0 for spec in template.metrics}
        for spec in template.metrics:
            bucket[spec.key] += row.metrics.get(spec.key, 0)
    days = sorted(totals)
    series: dict[str, list] = {
        spec.key: [totals[day][spec.key] for day in days] for spec in template.metrics
    }
    for spec in template.ratios:
        series[spec.key] = [
            None if (value := spec.compute(totals[day])) is None else float(value) for day in days
        ]
    return days, series


def _timeseries(report: Report, template: ReportTemplate) -> dict:
    """Per-day totals for daily reports; unavailable for period-aggregated ones."""

    if not template.daily:
        return {"available": False, "days": [], "series": {}, "previous": {"days": [], "series": {}}}
    days, series = _period_series(report.current.rows, template)
    previous_days, previous_series = _period_series(report.previous.rows, template)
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
    left_site: str = "", right_site: str = "",
) -> dict:
    """Join two daily row sets by (site, entity, day) over caller-chosen metrics.

    The site is part of the key: the same child ASIN sold on two marketplaces
    is two different series, and matching it across marketplaces would compare
    unrelated numbers. Days present on one side only are counted rather than
    zero-filled, because a missing snapshot is not a zero reading.
    """

    def index(rows, site):
        return {(site, row.entity, row.day): row.metrics for row in rows if row.day is not None}

    left, right = index(left_rows, left_site), index(right_rows, right_site)
    observed = left.keys() | right.keys()
    days = sorted({day for _, _, day in observed})
    pairs: dict[str, list[dict]] = {}
    for site, entity, day in sorted(observed, key=lambda item: (item[0], item[1], item[2])):
        pairs.setdefault(entity, []).append({
            "day": day.isoformat(),
            "site": site,
            "left": left.get((site, entity, day), {}).get(left_metric),
            "right": right.get((site, entity, day), {}).get(right_metric),
        })
    return {
        "entities": list(pairs),
        "days": [day.isoformat() for day in days],
        "pairs": pairs,
        "matched": len(left) + len(right) - len(observed),
        "left_only": len(observed) - len(right),
        "right_only": len(observed) - len(left),
        "left_metric": left_metric,
        "right_metric": right_metric,
        "left_site": left_site,
        "right_site": right_site,
        "site_mismatch": bool(left_site and right_site and left_site != right_site),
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
    analysis = analyze(report, config["rules_version"], template)
    warnings = list(report.warnings)
    if template.aggregation == "last":
        for key, period, label in (("current", report.current, "本期"), ("previous", report.previous, "对照期")):
            end = period.end.isoformat()
            snapshot_dates = (product["snapshot_dates"][key] for product in analysis["products"])
            stale = sum(day is not None and day < end for day in snapshot_dates)
            if stale:
                warnings.append(
                    f"{label}有 {stale} 个{inline_label(template.entity.label)}使用早于 {end} 的快照。详见明细中的快照日期。"
                )
    return {
        **dashboard_summary(report, name),
        "fields": report.fields,
        "warnings": warnings,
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
        "analysis": analysis,
    }
