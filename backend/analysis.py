from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction
from typing import Optional

from .models import EMPTY_METRICS, Period, ProductRow, Report, inline_label
from .reports import TEMPLATES, Diagnostics, ReportTemplate, template_for

# Fallback stamped on reports whose template does not name its own rule set.
# Each template normally carries its own version so a non-Amazon report is not
# labelled with the Amazon rules.
RULES_VERSION = "amazon-us-v1"
DECLINE_THRESHOLD = Fraction(-1, 10)


def _row_metrics(row: ProductRow, template: ReportTemplate) -> dict:
    metrics = {spec.key: row.metrics.get(spec.key, 0) for spec in template.metrics}
    for spec in template.ratios:
        value = spec.compute(row.metrics)
        # Shares keep full precision as Fractions; an average is money or units
        # per unit, so round it once here to keep JSON and prose agreeing.
        if value is not None and not spec.is_ratio:
            value = Fraction(round(value * 100), 100)
        metrics[spec.key] = value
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


def _mean_text(spec, value) -> str:
    """Render an average in the unit of its numerator, not as a share."""

    if value is None:
        return "—"
    amount = float(value)
    if spec.unit == "money":
        return _money_text(int(round(amount)))
    if spec.unit == "count":
        return f"{amount:,.2f}"
    return f"{amount:,.2f}"


def _value_text(template: ReportTemplate, key: str, value) -> str:
    """Format one metric value using the template's declared kind."""

    for spec in template.metrics:
        if spec.key == key:
            return _money_text(value) if spec.kind == "money" else f"{value:,}"
    for spec in template.ratios:
        if spec.key == key:
            if value is None:
                return "—"
            return _percent_text(value) if spec.is_ratio else _mean_text(spec, value)
    return f"{value}"


def _comparison(current: ProductRow, previous: ProductRow, template: ReportTemplate) -> dict:
    now, before = _row_metrics(current, template), _row_metrics(previous, template)
    changes = {key: _change(now[key], before[key]) for key in now}
    for metrics in (now, before):
        for spec in template.ratios:
            if metrics[spec.key] is not None:
                metrics[spec.key] = float(metrics[spec.key])
    return {"current": now, "previous": before, "changes": changes}


def rules_version_for(template: ReportTemplate) -> str:
    """Rule-set stamp for one template, falling back to the analysis default."""

    return template.rules_version or RULES_VERSION


def default_config(template: ReportTemplate) -> dict:
    explore_metric = template.metrics[0].key if template.metrics else ""
    return {
        "explore_metric": explore_metric,
        "explore_chart": "bar",
        "rules_version": rules_version_for(template),
        "metric_labels": template.labels,
        "metric_definitions": template.definitions,
        # Shares are excluded: they describe a part of a whole, so the explore
        # pie would compare unrelated wholes. Averages are fine to chart.
        "explore_metrics": [spec.key for spec in template.metrics]
        + [spec.key for spec in template.ratios if not spec.is_ratio],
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


def analyze(report: Report, rules_version: str = "", template: ReportTemplate | None = None) -> dict:
    # A dashboard saved under older rules is recomputed with the current rules
    # rather than failing: the version exists to evolve the analysis, and a hard
    # error here would turn every stored dashboard into a 500 after a bump. The
    # caller reports the recalculation through config["rules_version"].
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
    primary = primary_metric(template)
    products.sort(key=lambda row: (-row["current"].get(primary, 0), row["entity"]))
    declines = _declines(products, primary)
    return {
        "totals": _comparison(_total(report.current, template), _total(report.previous, template), template),
        "products": products,
        "declines": declines,
        "period_days": (report.current.end - report.current.start).days + 1,
        "primary_metric": primary,
        "timeseries": _timeseries(report, template),
    }


def period_totals(period: Period, template: ReportTemplate) -> dict:
    """One period's totals with derived ratios, computed the way the dashboard does.

    Multi-period trends must report the same numbers as the two-period view,
    so both go through `_total` and `_row_metrics` rather than re-implementing
    the aggregation. Ratios are `Fraction` internally; `_comparison` turns
    them into floats for JSON, so the same conversion happens here.
    """

    totals = _row_metrics(_total(period, template), template)
    for spec in template.ratios:
        if totals[spec.key] is not None:
            totals[spec.key] = float(totals[spec.key])
    return totals


def consecutive_batches(batches: list[dict], end_id: str, count: int) -> tuple[list[dict], list[str]]:
    """Pick the run of equally sized, adjacent periods ending at `end_id`.

    Walks backwards from the chosen period and stops at the first gap: a
    missing week or a change of period length would make the trend compare
    unlike windows, so the series is truncated instead. Returns the selected
    batches in chronological order plus a note when fewer than `count` were
    available.
    """

    # A corrected re-upload produces a second batch for the same period. Only
    # one of them can be a point on the line, so keep the most recent: it is
    # the one the user last confirmed.
    newest: dict[date, dict] = {}
    for item in batches:
        start = _as_date(item["start"])
        current = newest.get(start)
        if current is None or str(item.get("created_at", "")) >= str(current.get("created_at", "")):
            newest[start] = item
    ordered = sorted(newest.values(), key=lambda item: _as_date(item["start"]))
    index = next((position for position, item in enumerate(ordered) if item["id"] == end_id), None)
    if index is None:
        raise ValueError("找不到所选报表批次。")
    selected = [ordered[index]]
    notes = []
    cursor = index
    while len(selected) < count and cursor > 0:
        earlier, later = ordered[cursor - 1], ordered[cursor]
        earlier_end = _as_date(earlier["end"])
        later_start = _as_date(later["start"])
        earlier_days = earlier_end - _as_date(earlier["start"])
        later_days = _as_date(later["end"]) - later_start
        if earlier_end + timedelta(days=1) != later_start:
            notes.append(
                f"{earlier['end']} 与 {later['start']} 之间不连续，趋势从 {later['start']} 开始。"
            )
            break
        if earlier_days != later_days:
            notes.append("两期长度不同，趋势在长度变化处截断。")
            break
        selected.append(earlier)
        cursor -= 1
    if len(selected) < count:
        notes.append(f"报表库中只有 {len(selected)} 个连续周期，少于请求的 {count} 个。")
    return list(reversed(selected)), notes


def trend_series(
    loaded: list[tuple[dict, Period]], template: ReportTemplate, metric: str, baseline: str,
) -> dict:
    """Per-period values with both a period-over-period and a baseline change.

    `baseline="first"` compares every period against the earliest one in the
    series, which is what a 12-week view usually wants; `baseline="previous"`
    compares against the adjacent period.
    """

    points = []
    first_value = None
    previous_value = None
    for meta, period in loaded:
        totals = period_totals(period, template)
        value = totals.get(metric)
        if first_value is None and value is not None:
            first_value = value
        points.append({
            "batch_id": meta["id"],
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "filename": period.filename,
            "row_count": meta["row_count"],
            "totals": totals,
            "value": value,
            "change": _change(value, previous_value) if previous_value is not None else {
                "absolute": None, "relative": None,
            },
            "baseline_change": _change(value, first_value) if first_value is not None else {
                "absolute": None, "relative": None,
            },
        })
        previous_value = value
    values = [point["value"] for point in points if point["value"] is not None]
    return {
        "metric": metric,
        "baseline": baseline,
        "periods": points,
        "summary": {
            "count": len(points),
            "first": points[0]["start"] if points else None,
            "last": points[-1]["end"] if points else None,
            "min": min(values) if values else None,
            "max": max(values) if values else None,
            "total": sum(values) if values else None,
        },
    }


def primary_metric(template: ReportTemplate) -> str:
    """The metric the dashboard leads with: the attribution primary."""

    if template.diagnostics is not None:
        return template.diagnostics.primary
    return template.metrics[0].key if template.metrics else "sales_cents"


def _declines(products: list[dict], primary: str) -> list[dict]:
    return sorted(
        (row for row in products if (row["changes"].get(primary) or {}).get("absolute", 0) < 0),
        key=lambda row: (row["changes"][primary]["absolute"], row["entity"]),
    )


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
    products = analysis.pop("products")
    declines = analysis.pop("declines")
    analysis["summary"] = analysis_summary(products, declines, analysis["primary_metric"])
    analysis["summary"]["entities"] = len(products)
    analysis["summary"]["metric"] = analysis["primary_metric"]
    return {
        **dashboard_summary(report, name),
        "fields": report.fields,
        "warnings": warnings,
        "config": config,
        "entity": {"key": template.entity.key, "label": template.entity.label},
        "template_name": template.name,
        "category": template.category,
        "aggregation": template.aggregation,
        "metrics": [
            {"key": spec.key, "label": spec.label, "kind": spec.kind, "ratio": False}
            for spec in template.metrics
        ] + [
            # kind drives formatting; ratio marks a share, so an average keeps
            # kind "money"/"count" and is compared relatively.
            {"key": spec.key, "label": spec.label,
             "kind": "ratio" if spec.is_ratio else spec.unit, "ratio": spec.is_ratio}
            for spec in template.ratios
        ],
        "analysis": analysis,
    }


SUMMARY_TOP = 8
COMPOSITION_TOP = 5
def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _template_name(key: str) -> str:
    return TEMPLATES[key].name if key in TEMPLATES else key


def batch_compatibility(current: dict, previous: dict) -> list[str]:
    """Reasons two batches cannot form a comparison; empty means they can.

    Each check names the two values so the message can say which side is which
    instead of only reporting that something did not match. Dates may arrive
    as ISO strings from the API or as dates from storage.
    """

    problems = []
    current = {**current, "start": _as_date(current["start"]), "end": _as_date(current["end"])}
    previous = {**previous, "start": _as_date(previous["start"]), "end": _as_date(previous["end"])}
    if current["template"] != previous["template"]:
        problems.append(
            f"报表模板不一致（{_template_name(current['template'])} 与 "
            f"{_template_name(previous['template'])}）"
        )
    for label, key in (("站点", "site"), ("币种", "currency")):
        if current[key] != previous[key]:
            problems.append(f"{label}不一致（{current[key]} 与 {previous[key]}）")
    if current["start"] > current["end"]:
        problems.append("本期结束日期早于开始日期")
    if previous["start"] > previous["end"]:
        problems.append("对照期结束日期早于开始日期")
    if previous["end"] >= current["start"]:
        problems.append(
            f"两期日期重叠（对照期结束于 {previous['end']}，本期始于 {current['start']}）"
        )
    elif (current["end"] - current["start"]) != (previous["end"] - previous["start"]):
        problems.append("两期长度不同，无法逐项对比")
    return problems


PRESENCE_FILTERS = {"all", "decline", "current_only", "previous_only"}
SORT_FIELDS = {"current", "change", "relative", "entity", "title"}


def analysis_summary(products: list[dict], declines: list[dict], primary: str) -> dict:
    """The rows the charts and attribution cards draw, for one metric."""

    """The slice of the entity list the first screen actually draws.

    The dashboard ships aggregates and the rows the charts and the attribution
    cards need, never the full list: at 20,000 entities the complete detail
    was about 18 MB of JSON. The paged entity endpoint serves the rest.
    """

    def absolute(row: dict) -> float:
        return abs((row["changes"].get(primary) or {}).get("absolute") or 0)

    change_top = sorted(products, key=lambda row: (-absolute(row), row["entity"]))[:SUMMARY_TOP]
    by_current = sorted(
        products, key=lambda row: (-(row["current"].get(primary) or 0), row["entity"]),
    )
    composition_top = by_current[:COMPOSITION_TOP]
    return {
        "entities": len(products),
        "primary_metric": primary,
        "decline_count": len(declines),
        "decline_loss": sum(absolute(row) for row in declines),
        "declines": declines[:2],
        "change_top": change_top,
        "composition": {
            "top": composition_top,
            "other": sum(row["current"].get(primary) or 0 for row in by_current[COMPOSITION_TOP:]),
            "total": sum(row["current"].get(primary) or 0 for row in by_current),
        },
    }


def entity_rows(report: Report, template: ReportTemplate | None = None) -> list[dict]:
    """Build the per-entity comparison rows shared by the detail query and export."""

    template = template if template is not None else template_for(report.template)
    current: dict[str, list[ProductRow]] = {}
    for row in report.current.rows:
        current.setdefault(row.entity, []).append(row)
    previous: dict[str, list[ProductRow]] = {}
    for row in report.previous.rows:
        previous.setdefault(row.entity, []).append(row)
    return [
        _product(entity, current.get(entity, []), previous.get(entity, []), template)
        for entity in current.keys() | previous.keys()
    ]


def query_entities(
    report: Report,
    template: ReportTemplate | None = None,
    *,
    search: str = "",
    presence: str = "all",
    sort: str = "current",
    direction: str = "desc",
    metric: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> dict:
    """Filter, order and page the entity detail rows.

    Paging and filtering apply to the detail list only; the dashboard totals
    and attribution summary keep using the full two-period report. The sort
    key ends with the entity id so that two rows with equal values cannot
    swap places between pages and appear twice or not at all.
    """

    template = template if template is not None else template_for(report.template)
    if presence not in PRESENCE_FILTERS:
        raise ValueError(f"unknown presence filter: {presence}")
    if sort not in SORT_FIELDS:
        raise ValueError(f"unknown sort field: {sort}")
    key = metric or primary_metric(template)
    if key not in template.metric_keys and key not in {spec.key for spec in template.ratios}:
        raise ValueError(f"unknown metric: {key}")

    rows = entity_rows(report, template)
    needle = search.strip().casefold()
    if needle:
        rows = [
            row for row in rows
            if needle in row["entity"].casefold()
            or needle in (row["title"] or "").casefold()
            or needle in (row["parent_asin"] or "").casefold()
        ]
    if presence != "all":
        if presence == "decline":
            rows = [row for row in rows if ((row["changes"].get(key) or {}).get("absolute") or 0) < 0]
        else:
            rows = [row for row in rows if row["presence"] == presence]

    descending = direction != "asc"

    def numeric(row) -> float | None:
        change = row["changes"].get(key) or {}
        if sort == "change":
            return change.get("absolute")
        if sort == "relative":
            return change.get("relative")
        return row["current"].get(key)

    def text(row) -> str:
        return row["entity"] if sort == "entity" else (row["title"] or "").casefold()

    if sort in {"entity", "title"}:
        ordered = sorted(rows, key=lambda row: (text(row), row["entity"]), reverse=descending)
    else:
        # None sorts last in either direction rather than pretending to be 0,
        # and the entity id breaks ties so paging stays stable.
        ordered = sorted(
            rows,
            key=lambda row: (numeric(row) is None, -(numeric(row) or 0), row["entity"]),
        )
        if not descending:
            ordered.sort(key=lambda row: (numeric(row) is None, numeric(row) or 0, row["entity"]))

    total = len(ordered)
    start = max(offset, 0)
    page = ordered[start:start + max(limit, 0)]
    return {
        "items": page,
        "total": total,
        "offset": start,
        "limit": limit,
        "metric": key,
        "presence": presence,
        "search": search,
        "sort": sort,
        "direction": "desc" if descending else "asc",
        "declines": len(_declines(entity_rows(report, template), primary_metric(template))),
        "primary_metric": primary_metric(template),
    }
