from __future__ import annotations

from fractions import Fraction
from typing import Optional

from .models import Period, ProductRow, Report

RULES_VERSION = "amazon-us-v1"
METRIC_DEFINITIONS = {
    "sales": "两期分别汇总子 ASIN 的订购商品销售额。以美分保存，显示为美元。",
    "units": "两期分别汇总全部子 ASIN 的订购件数。",
    "sessions": "两期分别汇总全部子 ASIN 的商品会话数，包含所有会话渠道。",
    "conversion": "订购件数 ÷ 商品会话数。整体口径为合计件数 ÷ 合计会话数。零会话时无值。",
}
DEFAULT_CONFIG = {
    "explore_metric": "sales",
    "explore_chart": "bar",
    "rules_version": RULES_VERSION,
    "metric_definitions": METRIC_DEFINITIONS,
}
MISSING_ROW = ProductRow("", "", "", 0, 0, 0)
ADDITIVE_METRICS = ("sales_cents", "units", "sessions")
DECLINE_THRESHOLD = Fraction(-1, 10)


def _conversion(units: int, sessions: int) -> Optional[Fraction]:
    return Fraction(units, sessions) if sessions else None


def _metrics(row: ProductRow) -> dict:
    return {
        "sales_cents": row.sales_cents,
        "units": row.units,
        "sessions": row.sessions,
        "conversion": _conversion(row.units, row.sessions),
    }


def _total(period: Period) -> ProductRow:
    return ProductRow(
        "", "", "",
        sum(row.sales_cents for row in period.rows),
        sum(row.units for row in period.rows),
        sum(row.sessions for row in period.rows),
    )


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


def _comparison(current: ProductRow, previous: ProductRow) -> dict:
    now, before = _metrics(current), _metrics(previous)
    changes = {key: _change(now[key], before[key]) for key in now}
    for metrics in (now, before):
        if metrics["conversion"] is not None:
            metrics["conversion"] = float(metrics["conversion"])
    return {"current": now, "previous": before, "changes": changes}


def _diagnostics(current: ProductRow, previous: ProductRow, presence: str, changes: dict) -> tuple[list[str], list[str]]:
    if presence == "previous_only":
        return ["该商品仅出现在上期文件，本期加总按 0 处理。"], ["核查本期导出是否完整，以及商品是否在售或缺货。"]
    if presence == "current_only":
        return ["该商品仅出现在本期文件，上期加总按 0 处理。"], ["核查上期导出范围或商品首次上架日期。"]

    observations, suggestions = [], []
    if not current.sessions or not previous.sessions:
        observations.append("至少一期商品会话数为 0，无法比较两期单位会话销量比。")
    if changes["sales_cents"]["absolute"] >= 0:
        return observations or ["本期销售额持平或上升。"], suggestions

    observations.append("本期订购商品销售额低于上期。")
    sessions_change = _relative(current.sessions, previous.sessions)
    conversion_change = _relative(
        _conversion(current.units, current.sessions),
        _conversion(previous.units, previous.sessions),
    )
    if sessions_change is not None and sessions_change <= DECLINE_THRESHOLD:
        observations.append("商品会话数较上期下滑至少 10%。")
        suggestions.append("核查自然曝光、广告投放、搜索排名和库存可售状态。")
    if conversion_change is not None and conversion_change <= DECLINE_THRESHOLD:
        observations.append("单位会话销量比较上期下滑至少 10%。")
        suggestions.append("核查价格、促销、购物车占有率和详情页近期变化。")
    if current.units and previous.units:
        unit_sales_change = _relative(
            Fraction(current.sales_cents, current.units), Fraction(previous.sales_cents, previous.units)
        )
        if unit_sales_change is not None and unit_sales_change <= DECLINE_THRESHOLD:
            observations.append("每件订购商品的平均销售额较上期下滑至少 10%。")
            suggestions.append("核查定价和折扣变化。")
    if not suggestions:
        suggestions.append("核查日期范围、运营记录与每日数据，定位下滑发生的时间。")
    return observations, suggestions


def _product(asin: str, current_by_asin: dict, previous_by_asin: dict) -> dict:
    current = current_by_asin.get(asin, MISSING_ROW)
    previous = previous_by_asin.get(asin, MISSING_ROW)
    presence = "both"
    if current is MISSING_ROW:
        presence = "previous_only"
    elif previous is MISSING_ROW:
        presence = "current_only"
    comparison = _comparison(current, previous)
    observations, suggestions = _diagnostics(current, previous, presence, comparison["changes"])
    return {
        "asin": asin,
        "title": current.title or previous.title or asin,
        "parent_asin": current.parent_asin or previous.parent_asin,
        "presence": presence,
        "observations": observations,
        "suggestions": suggestions,
        **comparison,
    }


def analyze(report: Report, rules_version: str = RULES_VERSION) -> dict:
    if rules_version != RULES_VERSION:
        raise ValueError(f"Unsupported analysis rules version: {rules_version}")
    current_by_asin = {row.asin: row for row in report.current.rows}
    previous_by_asin = {row.asin: row for row in report.previous.rows}
    products = [
        _product(asin, current_by_asin, previous_by_asin)
        for asin in current_by_asin.keys() | previous_by_asin.keys()
    ]
    products.sort(key=lambda row: (-row["current"]["sales_cents"], row["asin"]))
    declines = sorted(
        (row for row in products if row["changes"]["sales_cents"]["absolute"] < 0),
        key=lambda row: (row["changes"]["sales_cents"]["absolute"], row["asin"]),
    )
    return {
        "totals": _comparison(_total(report.current), _total(report.previous)),
        "products": products,
        "declines": declines,
        "period_days": (report.current.end - report.current.start).days + 1,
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


def dashboard_view(report: Report, name: str, config: dict) -> dict:
    return {
        **dashboard_summary(report, name),
        "fields": report.fields,
        "warnings": report.warnings,
        "config": config,
        "analysis": analyze(report, config["rules_version"]),
    }
