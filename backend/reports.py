from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PureWindowsPath

from .models import DERIVED_KINDS, MetricSpec, Period, ProductRow, RatioSpec, Report, inline_label

MAX_FILE_BYTES = 12 * 1024 * 1024
MAX_ROWS = 20_000
MAX_ERRORS = 30
MAX_INTEGER = 9_007_199_254_740_991
INTEGER_PATTERN = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)"
MONEY_PATTERN = re.compile(
    rf"(?:(US\$|USD|\$)\s*)?({INTEGER_PATTERN})(?:\.([0-9]{{1,2}}))?(?:\s*(USD))?",
    re.IGNORECASE,
)
# Accepted spellings for the marketplace and currency a template is declared
# in. A template may name its own alias sets (see ReportTemplate.markets and
# .currencies); these dictionaries only keep the shared defaults in one place.
MARKETS: dict[str, set[str]] = {
    "US": {"us", "usa", "amazon.com", "united states", "amazon us", "atvpdkikx0der", "美国", "美国站"},
}
CURRENCIES: dict[str, set[str]] = {
    "USD": {"usd", "$", "us$"},
}


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    required: bool
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class Diagnostics:
    """Which template metrics drive the decline narrative."""

    primary: str
    traffic: str
    conversion: str
    unit_price_numerator: str
    unit_price_denominator: str


@dataclass(frozen=True)
class EntitySpec:
    """Declares the column rows are keyed by, and how to validate it."""

    key: str
    label: str
    pattern: str
    uppercase: bool = True
    detail_label: str = ""

    def normalize(self, value: str) -> str:
        return value.upper() if self.uppercase else value


@dataclass(frozen=True)
class ReportTemplate:
    key: str
    name: str
    site: str
    currency: str
    fields: tuple[Field, ...]
    metrics: tuple[MetricSpec, ...]
    # Templates are grouped in the interface by this label, so one deployment
    # can hold reports from several sources without them competing in one flat
    # list. Keep it stable: stored dashboards are grouped by it.
    category: str = "未分类"
    # One line shown beside the template in the picker, so the choice is
    # meaningful before a file is uploaded.
    description: str = ""
    # Version stamp for the analysis rules that apply to this template. It used
    # to be one global constant, which claimed every report followed the
    # Amazon rules. Empty means "inherit the analysis default".
    rules_version: str = ""
    ratios: tuple[RatioSpec, ...] = ()
    diagnostics: Diagnostics | None = None
    entity: EntitySpec = EntitySpec("asin", "子 ASIN", r"[A-Z0-9]{10}")
    title_field: str = "title"
    parent_field: str = "parent_asin"
    marketplace_field: str = ""
    currency_field: str = "currency"
    date_field: str = ""
    link_metric: str = ""
    # How daily rows collapse into one period value. Flow metrics (sales,
    # sessions) add up; stock levels (inventory) do not, so they take the last
    # recorded day for each entity in the period.
    aggregation: str = "sum"
    # Source columns that may repeat for one entity on one day and must be
    # summed into a single row. The advertised-product report has one row per
    # ad group, so the same ASIN appears several times per day.
    rollup_field: str = ""
    # Sample CSV pair (current, previous) under samples/, used by "载入示例数据".
    # Templates without sample files simply omit it.
    demo: tuple[str, str] = ()

    @property
    def daily(self) -> bool:
        return bool(self.date_field)

    @property
    def linkable_metric(self) -> str:
        """Metric exposed when this report is joined with another."""
        return self.link_metric or (self.diagnostics.primary if self.diagnostics else "")

    def markets(self) -> set[str]:
        """Spellings accepted in the source's marketplace column.

        Unknown marketplaces fall back to the literal code, so a new template is
        usable without first editing a global table.
        """

        return MARKETS.get(self.site) or {self.site.lower()}

    def currencies(self) -> set[str]:
        return CURRENCIES.get(self.currency) or {self.currency.lower()}

    @property
    def metric_keys(self) -> tuple[str, ...]:
        return tuple(spec.key for spec in self.metrics)

    @property
    def definitions(self) -> dict[str, str]:
        return {spec.key: spec.definition for spec in (*self.metrics, *self.ratios)}

    @property
    def labels(self) -> dict[str, str]:
        return {spec.key: spec.label for spec in (*self.metrics, *self.ratios)}


AMAZON_US = ReportTemplate(
    key="amazon-us-sales-traffic-v1",
    name="亚马逊美国站商品周报",
    category="亚马逊美国站",
    description="按子 ASIN 汇总两期销售、流量与转化，适合周度复盘。",
    rules_version="amazon-us-v1",
    demo=("amazon-us-current.csv", "amazon-us-previous.csv"),
    site="US",
    currency="USD",
    marketplace_field="site",
    fields=(
        Field("asin", "子 ASIN", True, ("(Child) ASIN", "Child ASIN", "子 ASIN", "（子）ASIN", "（子 ASIN）")),
        Field("sales_cents", "订购商品销售额", True, ("Ordered Product Sales", "订购商品销售额", "已订购商品销售额")),
        Field("units", "订购件数", True, ("Units Ordered", "订购件数", "已订购商品数量", "已订购件数")),
        Field("sessions", "商品会话数", True, ("Sessions - Total", "Sessions", "会话数 - 总计", "会话数 – 总计", "商品会话数", "会话数")),
        Field("title", "商品名称", False, ("Title", "Product Title", "商品名称", "标题")),
        Field("parent_asin", "父 ASIN", False, ("(Parent) ASIN", "Parent ASIN", "父 ASIN", "（父）ASIN", "（父 ASIN）")),
        Field("site", "站点", False, ("Marketplace", "Marketplace ID", "站点", "商城")),
        Field("currency", "币种", False, ("Currency", "Currency Code", "币种", "货币")),
    ),
    metrics=(
        MetricSpec("sales_cents", "销售额", "money", "两期分别汇总子 ASIN 的订购商品销售额。以美分保存，显示为美元。"),
        MetricSpec("units", "订购件数", "count", "两期分别汇总全部子 ASIN 的订购件数。"),
        MetricSpec("sessions", "访问会话", "count", "两期分别汇总全部子 ASIN 的商品会话数，包含所有会话渠道。"),
    ),
    ratios=(
        RatioSpec("conversion", "单位会话销量比", "units", "sessions", "订购件数 ÷ 商品会话数。整体口径为合计件数 ÷ 合计会话数。零会话时无值。"),
    ),
    diagnostics=Diagnostics("sales_cents", "sessions", "conversion", "sales_cents", "units"),
)

AMAZON_ADS = ReportTemplate(
    key="amazon-ads-campaign-v1",
    name="亚马逊美国站广告活动周报",
    category="亚马逊美国站",
    description="按广告活动对比花费、归因销售额、ACOS 与点击转化。",
    rules_version="amazon-us-v1",
    demo=("amazon-ads-current.csv", "amazon-ads-previous.csv"),
    site="US",
    currency="USD",
    entity=EntitySpec("campaign", "广告活动", r"[^\x00-\x1f]{1,150}", uppercase=False),
    title_field="campaign",
    parent_field="",
    marketplace_field="site",
    fields=(
        Field("campaign", "广告活动", True, ("Campaign Name", "Campaign", "广告活动名称", "广告活动")),
        Field("spend_cents", "广告花费", True, ("Spend", "Cost", "广告花费", "花费")),
        Field("sales_cents", "广告销售额", True, ("7 Day Total Sales", "Sales", "广告销售额", "销售额")),
        Field("clicks", "点击量", True, ("Clicks", "点击量", "点击次数")),
        Field("impressions", "曝光量", True, ("Impressions", "曝光量", "展示次数")),
        Field("units", "广告订单件数", True, ("7 Day Total Units (#)", "Total Units", "Units", "广告订单件数")),
        Field("site", "站点", False, ("Marketplace", "站点", "商城")),
        Field("currency", "币种", False, ("Currency", "币种", "货币")),
    ),
    metrics=(
        MetricSpec("spend_cents", "广告花费", "money", "两期分别汇总广告活动的花费，以美分保存。"),
        MetricSpec("sales_cents", "广告销售额", "money", "两期分别汇总广告活动带来的销售额，以美分保存。"),
        MetricSpec("clicks", "点击量", "count", "两期分别汇总广告点击次数。"),
        MetricSpec("impressions", "曝光量", "count", "两期分别汇总广告曝光次数。"),
        MetricSpec("units", "广告订单件数", "count", "两期分别汇总广告带来的订单件数。"),
    ),
    ratios=(
        RatioSpec("acos", "ACOS", "spend_cents", "sales_cents", "广告花费 ÷ 广告销售额。销售额为 0 时无值。"),
        RatioSpec("ctr", "点击率", "clicks", "impressions", "点击量 ÷ 曝光量。曝光为 0 时无值。"),
        RatioSpec("cvr", "点击转化率", "units", "clicks", "订单件数 ÷ 点击量。点击为 0 时无值。"),
    ),
    diagnostics=Diagnostics("sales_cents", "impressions", "ctr", "spend_cents", "clicks"),
)

AMAZON_DAILY = ReportTemplate(
    key="amazon-us-daily-v1",
    name="亚马逊美国站每日明细",
    category="亚马逊美国站",
    description="按子 ASIN 与日期记录销售和会话，支持两期按日对照。",
    rules_version="amazon-us-v1",
    demo=("amazon-daily-current.csv", "amazon-daily-previous.csv"),
    site="US",
    currency="USD",
    marketplace_field="site",
    fields=(
        Field("asin", "子 ASIN", True, ("(Child) ASIN", "Child ASIN", "子 ASIN", "（子）ASIN", "（子 ASIN）")),
        Field("date", "日期", True, ("Date", "Day", "Report Date", "日期")),
        Field("sales_cents", "订购商品销售额", True, ("Ordered Product Sales", "订购商品销售额", "已订购商品销售额")),
        Field("units", "订购件数", True, ("Units Ordered", "订购件数", "已订购商品数量", "已订购件数")),
        Field("sessions", "商品会话数", True, ("Sessions - Total", "Sessions", "会话数 - 总计", "会话数 – 总计", "商品会话数", "会话数")),
        Field("title", "商品名称", False, ("Title", "Product Title", "商品名称", "标题")),
        Field("site", "站点", False, ("Marketplace", "Marketplace ID", "站点", "商城")),
        Field("currency", "币种", False, ("Currency", "Currency Code", "币种", "货币")),
    ),
    metrics=(
        MetricSpec("sales_cents", "销售额", "money", "按日汇总子 ASIN 的订购商品销售额，以美分保存。"),
        MetricSpec("units", "订购件数", "count", "按日汇总订购件数。"),
        MetricSpec("sessions", "访问会话", "count", "按日汇总商品会话数。"),
    ),
    ratios=(
        RatioSpec("conversion", "单位会话销量比", "units", "sessions", "订购件数 ÷ 商品会话数。零会话时无值。"),
    ),
    diagnostics=Diagnostics("sales_cents", "sessions", "conversion", "sales_cents", "units"),
    date_field="date",
    parent_field="",
    link_metric="sales_cents",
)

AMAZON_ADS_PRODUCT = ReportTemplate(
    key="amazon-ads-product-v1",
    name="亚马逊美国站广告商品日报",
    category="亚马逊美国站",
    description="按广告 ASIN 与日期汇总投放数据，可与销售或库存看板联动。",
    rules_version="amazon-us-v1",
    demo=("amazon-ads-product-current.csv", "amazon-ads-product-previous.csv"),
    site="US",
    currency="USD",
    entity=EntitySpec("asin", "子 ASIN", r"[A-Z0-9]{10}"),
    title_field="",
    parent_field="",
    marketplace_field="site",
    currency_field="currency",
    date_field="date",
    link_metric="spend_cents",
    fields=(
        Field("date", "日期", True, ("Date", "日期", "开始日期")),
        Field("asin", "子 ASIN", True, (
            "Advertised ASIN", "Advertised ASIN (Informational only)", "广告 ASIN", "推广 ASIN",
        )),
        Field("spend_cents", "广告花费", True, ("Spend", "Cost", "广告花费", "花费")),
        Field("sales_cents", "广告销售额", True, (
            "7 Day Total Sales ", "Sales", "广告销售额", "销售额", "7天总销售额",
        )),
        Field("clicks", "点击量", True, ("Clicks", "点击量", "点击次数")),
        Field("impressions", "曝光量", True, ("Impressions", "曝光量", "展示次数")),
        Field("units", "广告订单件数", True, (
            "7 Day Total Units (#)", "Units", "广告订单件数", "7天总件数",
        )),
        Field("ad_group", "广告组", False, ("Ad Group Name", "Ad group", "广告组", "广告组名称")),
        Field("site", "站点", False, ("Marketplace", "Marketplace ID", "站点", "商城")),
        Field("currency", "币种", False, ("Currency", "币种", "货币")),
    ),
    metrics=(
        MetricSpec("spend_cents", "广告花费", "money", "按 ASIN 与日期汇总广告花费，以美分保存。"),
        MetricSpec(
            "sales_cents", "广告销售额", "money",
            "按 ASIN 与日期汇总的广告归因销售额，以美分保存。归因按广告点击日期统计，"
            "可能与商品报表的销售额口径不同。",
        ),
        MetricSpec("clicks", "点击量", "count", "按 ASIN 与日期汇总广告点击次数。"),
        MetricSpec("impressions", "曝光量", "count", "按 ASIN 与日期汇总广告曝光次数。"),
        MetricSpec("units", "广告订单件数", "count", "按 ASIN 与日期汇总广告带来的订单件数。"),
    ),
    ratios=(
        RatioSpec("acos", "ACOS", "spend_cents", "sales_cents", "广告花费 ÷ 广告销售额。销售额为 0 时无值。"),
        RatioSpec("ctr", "点击率", "clicks", "impressions", "点击量 ÷ 曝光量。曝光为 0 时无值。"),
        RatioSpec("cvr", "点击转化率", "units", "clicks", "订单件数 ÷ 点击量。点击为 0 时无值。"),
    ),
    # Traffic is impressions, conversion is CTR, and cost per click explains
    # spend movement; ACOS is derived from spend over attributed sales.
    diagnostics=Diagnostics("spend_cents", "impressions", "ctr", "spend_cents", "clicks"),
    # One row per ad group: the same ASIN appears several times on one day.
    rollup_field="ad_group",
)


AMAZON_INVENTORY = ReportTemplate(
    key="amazon-us-inventory-v1",
    name="亚马逊美国站每日库存",
    category="亚马逊美国站",
    description="按子 ASIN 与日期记录可售与在途库存，取期末快照汇总。",
    rules_version="amazon-us-v1",
    demo=("amazon-inventory-current.csv", "amazon-inventory-previous.csv"),
    site="US",
    currency="USD",
    entity=EntitySpec("asin", "子 ASIN", r"[A-Z0-9]{10}"),
    title_field="title",
    parent_field="",
    marketplace_field="site",
    date_field="date",
    fields=(
        Field("asin", "子 ASIN", True, ("(Child) ASIN", "Child ASIN", "子 ASIN", "（子）ASIN", "（子 ASIN）")),
        Field("date", "日期", True, ("Date", "Day", "Report Date", "日期")),
        Field("available", "可售库存", True, ("Available", "Available Quantity", "可售库存", "可用库存")),
        Field("inbound", "在途库存", True, ("Inbound", "Inbound Quantity", "在途库存", "入库中")),
        Field("title", "商品名称", False, ("Title", "Product Title", "商品名称", "标题")),
        Field("site", "站点", False, ("Marketplace", "Marketplace ID", "站点", "商城")),
    ),
    metrics=(
        MetricSpec("available", "可售库存", "count", "按日记录的可售库存件数。"),
        MetricSpec("inbound", "在途库存", "count", "按日记录的入库在途件数。"),
    ),
    ratios=(),
    diagnostics=None,
    currency_field="",
    link_metric="available",
    aggregation="last",
)

# Storefront exports can name either sales basis explicitly. Generic aliases
# remain accepted for sources and saved mappings that omit the distinction.
STOREFRONT_SALES_BASES = {
    "net": ("Net Sales", "净销售额"),
    "gross": ("Gross Sales", "毛销售额"),
}

STOREFRONT_SKU_DAILY = ReportTemplate(
    key="storefront-sku-daily-v1",
    name="独立站 SKU 销售日报",
    category="独立站与自营渠道",
    description="按 SKU 与日期汇总自营店铺的成交金额与销量。",
    rules_version="storefront-v1",
    demo=("storefront-current.csv", "storefront-previous.csv"),
    site="US",
    currency="USD",
    entity=EntitySpec("sku", "SKU", r"[A-Za-z0-9_-]{1,40}", uppercase=False),
    title_field="title",
    parent_field="",
    marketplace_field="site",
    currency_field="currency",
    date_field="date",
    link_metric="sales_cents",
    fields=(
        Field("sku", "SKU", True, ("SKU", "Variant SKU", "商家编码", "商品编码")),
        Field("date", "日期", True, ("Date", "Day", "日期")),
        Field("sales_cents", "成交金额", True, (
            *STOREFRONT_SALES_BASES["net"], *STOREFRONT_SALES_BASES["gross"], "成交金额", "销售额",
        )),
        Field("units", "销量", True, ("Units", "Quantity", "销量", "件数")),
        Field("orders", "订单数", True, ("Orders", "Order Count", "订单数", "订单量")),
        Field("title", "商品名称", False, ("Title", "Product Title", "商品名称", "标题")),
        Field("site", "站点", False, ("Marketplace", "Channel", "站点", "渠道")),
        Field("currency", "币种", False, ("Currency", "币种", "货币")),
    ),
    metrics=(
        MetricSpec("sales_cents", "成交金额", "money", "按 SKU 与日期汇总的成交金额，以美分保存。"),
        MetricSpec("units", "销量", "count", "按 SKU 与日期汇总的售出件数。"),
        MetricSpec("orders", "订单数", "count", "按 SKU 与日期汇总的订单笔数。"),
    ),
    ratios=(
        # Average order value is money per order, so it is a mean: rendered as
        # currency and compared as a relative change, never as a percentage.
        RatioSpec("average_order", "客单价", "sales_cents", "orders",
                  "成交金额 ÷ 订单数。订单数为 0 时无值。", kind="mean", unit="money"),
    ),
    # The decline narrative needs a share to point at, and this source has
    # none, so it stays off rather than narrating an average.
    diagnostics=None,
)


TEMPLATES: dict[str, ReportTemplate] = {
    AMAZON_US.key: AMAZON_US,
    AMAZON_ADS.key: AMAZON_ADS,
    AMAZON_DAILY.key: AMAZON_DAILY,
    AMAZON_INVENTORY.key: AMAZON_INVENTORY,
    AMAZON_ADS_PRODUCT.key: AMAZON_ADS_PRODUCT,
    STOREFRONT_SKU_DAILY.key: STOREFRONT_SKU_DAILY,
}


def template_for(key: str) -> ReportTemplate:
    try:
        return TEMPLATES[key]
    except KeyError:
        raise UnknownTemplateError(key) from None


@dataclass(frozen=True)
class PeriodInput:
    start: date
    end: date
    filename: str
    contents: bytes


class UnknownTemplateError(ValueError):
    def __init__(self, key: str):
        super().__init__(f"未知的报表明细模板：{key}")
        self.key = key


class ReportValidationError(ValueError):
    def __init__(self, errors: list[dict]):
        super().__init__("报表校验失败，请修正后重新预览。")
        self.errors = errors[:MAX_ERRORS]


def issue(period: str, message: str, *, row: int | None = None, field: str | None = None) -> dict:
    details = {"period": period, "message": message}
    if row is not None:
        details["row"] = row
    if field is not None:
        details["field"] = field
    return details


def _header_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).replace("–", "-").replace("—", "-")
    return " ".join(normalized.casefold().split())


def sales_basis(template: ReportTemplate, fields: list[dict]) -> str | None:
    """Read an explicitly named storefront sales basis from a field mapping."""

    if template.key != STOREFRONT_SKU_DAILY.key:
        return None
    header = next((field.get("header") for field in fields if field.get("key") == "sales_cents"), None)
    if not isinstance(header, str):
        return None
    normalized = _header_key(header)
    return next((
        basis for basis, aliases in STOREFRONT_SALES_BASES.items()
        if any(normalized == _header_key(alias) for alias in aliases)
    ), None)


def validate_comparison_fields(
    template: ReportTemplate, current_fields: list[dict], previous_fields: list[dict],
) -> None:
    current = sales_basis(template, current_fields)
    previous = sales_basis(template, previous_fields)
    if current is not None and previous is not None and current != previous:
        labels = {"net": "净销售额", "gross": "毛销售额"}
        raise ReportValidationError([issue(
            "both", f"本期使用{labels[current]}，对照期使用{labels[previous]}，请使用同一口径的成交金额。",
            field="成交金额",
        )])


def _decode(contents: bytes) -> str:
    if contents.startswith((b"\xff\xfe", b"\xfe\xff")):
        return contents.decode("utf-16")
    try:
        return contents.decode("utf-8-sig")
    except UnicodeDecodeError:
        return contents.decode("cp1252")


def _merge_rows(rows: list[ProductRow]) -> list[ProductRow]:
    """Sum rows that share an entity and a day into one row.

    Used by templates whose source lists one row per ad group, so the same
    ASIN legitimately appears several times on one day. Merging happens after
    parsing, so the values are already integers and simply add up; text
    columns keep their first occurrence because a repeated ASIN carries the
    same title on every row.
    """

    merged: dict[tuple[str, date | None], ProductRow] = {}
    for row in rows:
        key = (row.entity, row.day)
        seen = merged.get(key)
        if seen is None:
            merged[key] = ProductRow(
                row.entity, row.title, row.parent_asin, dict(row.metrics), row.day,
            )
        else:
            seen.metrics.update({
                metric: seen.metrics.get(metric, 0) + value
                for metric, value in row.metrics.items()
            })
    return list(merged.values())


def _read_csv(contents: bytes, period: str) -> tuple[list[str], list[list[str]], list[int]]:
    if len(contents) > MAX_FILE_BYTES:
        raise ReportValidationError([issue(period, "文件超过 12 MB，请缩小导出范围。")])
    try:
        decoded = _decode(contents)
    except UnicodeDecodeError:
        raise ReportValidationError([issue(period, "无法读取文件编码，请重新导出 UTF-8 CSV。")]) from None
    if "\x00" in decoded:
        raise ReportValidationError([issue(period, "文件包含无效字符，请确认是 CSV。")])
    reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
    try:
        headers = [item.strip() for item in next(reader, [])]
        if not headers:
            raise ReportValidationError([issue(period, "CSV 为空，请导出包含表头和商品数据的报表。")])
        rows, row_numbers, errors = [], [], []
        for values in reader:
            if not any(value.strip() for value in values):
                continue
            if len(values) != len(headers):
                errors.append(issue(period, f"预期 {len(headers)} 列，实际 {len(values)} 列。含逗号的值需要双引号。", row=reader.line_num))
                if len(errors) >= MAX_ERRORS:
                    break
                continue
            rows.append(values)
            row_numbers.append(reader.line_num)
            if len(rows) > MAX_ROWS:
                errors.append(issue(period, f"单个 CSV 最多支持 {MAX_ROWS:,} 行数据。"))
                break
        if errors:
            raise ReportValidationError(errors)
    except csv.Error as error:
        raise ReportValidationError([issue(period, f"CSV 格式错误（{error}）。", row=reader.line_num)]) from None
    return headers, rows, row_numbers


def _map_fields(headers: list[str], template: ReportTemplate, period: str) -> tuple[list[dict], dict]:
    mapped = {}
    confirm_fields = []
    errors = []
    header_keys = [_header_key(item) for item in headers]
    for field in template.fields:
        aliases = {_header_key(value) for value in field.aliases}
        matches = [index for index, name in enumerate(header_keys) if name in aliases]
        if len(matches) > 1:
            candidates = "、".join(headers[i] for i in matches)
            advice = "请保留所选销售额口径的一列。" if (
                template.key == STOREFRONT_SKU_DAILY.key and field.key == "sales_cents"
            ) else "请保留其中一列。"
            errors.append(issue(period, f"找到多个候选列（{candidates}），{advice}", field=field.label))
        elif matches:
            mapped[field.key] = matches[0]
        elif field.required:
            errors.append(issue(period, f"缺少必需列，请检查表头是否包含 {field.aliases[0]}。", field=field.label))
        confirm_fields.append({
            "key": field.key, "label": field.label, "required": field.required,
            "header": headers[matches[0]] if len(matches) == 1 else None,
        })
    if errors:
        raise ReportValidationError(errors)
    return confirm_fields, mapped


def _integer(value: str) -> int:
    if not re.fullmatch(INTEGER_PATTERN, value):
        raise ValueError("请填写非负整数，例如 1234 或 1,234。")
    digits = value.replace(",", "")
    if len(digits.lstrip("0")) > 16:
        raise ValueError("数值过大。")
    number = int(digits.lstrip("0") or "0")
    if number > MAX_INTEGER:
        raise ValueError("数值过大。")
    return number


def _money(value: str) -> int:
    match = MONEY_PATTERN.fullmatch(value)
    if not match or (match[1] and match[4]):
        raise ValueError("请填写非负 USD 金额，最多两位小数，例如 $1,234.56。")
    cents = _integer(match[2]) * 100 + int((match[3] or "").ljust(2, "0"))
    if cents > MAX_INTEGER:
        raise ValueError("金额过大。")
    return cents


def _percent(value: str) -> int:
    """Parse a percentage into hundredths of a percent (12.5% == 1250).

    The scale matches the other metric kinds: one integer unit is one
    hundredth of the display unit, so 12.5% is stored as 1250 and rendered
    back as 12.5%.
    """

    match = re.fullmatch(rf"({INTEGER_PATTERN}(?:\.[0-9]{{1,2}})?)\s*%?", value.strip())
    if not match:
        raise ValueError("请填写百分比，例如 12.5% 或 12.5。")
    whole, _, fraction = match[1].partition(".")
    scaled = _integer(whole) * 100 + int((fraction or "").ljust(2, "0")[:2])
    if scaled > MAX_INTEGER:
        raise ValueError("数值过大。")
    return scaled


def _decimal(value: str) -> int:
    """Parse a decimal into hundredths, used for averages such as CPC."""

    match = re.fullmatch(rf"({INTEGER_PATTERN}(?:\.[0-9]{{1,2}})?)", value.strip())
    if not match:
        raise ValueError("请填写数值，最多两位小数，例如 0.85。")
    whole, _, fraction = match[1].partition(".")
    scaled = _integer(whole) * 100 + int((fraction or "").ljust(2, "0")[:2])
    if scaled > MAX_INTEGER:
        raise ValueError("数值过大。")
    return scaled


DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%Y%m%d")
METRIC_KINDS = {"money", "count", "ratio", "decimal"}
AGGREGATIONS = {"sum", "last"}


def _parse_day(value: str, period: str) -> date:
    """Parse a date cell.

    A blank cell is an error, not a missing value: dropping the day would make
    the row count and the daily series disagree, and two blank cells for the
    same entity used to collide in the duplicate lookup.
    """

    text = (value or "").strip()
    if not text:
        raise ReportValidationError(
            [issue(period, "日期列不能为空。", field="日期")]
        )
    for pattern in DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise ReportValidationError(
        [issue(period, f"无法识别日期「{text}」，请使用 YYYY-MM-DD 格式。", field="日期")]
    )


def _check_template(template: ReportTemplate) -> None:
    field_keys = {field.key for field in template.fields}
    unknown = [spec.key for spec in template.metrics if spec.key not in field_keys]
    if unknown:
        raise ValueError(f"Template {template.key} declares metrics without matching fields: {', '.join(unknown)}")
    referenced = {
        template.entity.key, template.title_field, template.parent_field,
        template.marketplace_field, template.currency_field, template.date_field,
    }
    if template.link_metric and template.link_metric not in template.metric_keys:
        raise ValueError(
            f"Template {template.key} declares an unknown link metric: {template.link_metric}"
        )
    missing = sorted(item for item in referenced if item and item not in field_keys)
    if missing:
        raise ValueError(f"Template {template.key} references undeclared fields: {', '.join(missing)}")
    for spec in template.ratios:
        if spec.kind not in DERIVED_KINDS:
            raise ValueError(
                f"Template {template.key} declares an unknown derived kind for {spec.key}: {spec.kind}"
            )
        if spec.unit not in ("money", "count"):
            raise ValueError(
                f"Template {template.key} declares an unknown unit for {spec.key}: {spec.unit}"
            )
    if template.diagnostics is not None:
        used = {
            template.diagnostics.primary, template.diagnostics.traffic,
            template.diagnostics.unit_price_numerator, template.diagnostics.unit_price_denominator,
        }
        missing = sorted(used - set(template.metric_keys))
        # The conversion step of the decline narrative must be a share: an
        # average per unit does not explain why volume moved.
        shares = {spec.key for spec in template.ratios if spec.is_ratio}
        if template.diagnostics.conversion not in shares:
            missing.append(template.diagnostics.conversion)
        if missing:
            raise ValueError(f"Template {template.key} diagnostics reference unknown metrics: {', '.join(missing)}")
    # A ratio whose numerator/denominator is not a declared metric would parse
    # fine and then silently yield a null ratio at runtime.
    known = set(template.metric_keys)
    broken_ratios = [
        spec.key for spec in template.ratios
        if spec.numerator not in known or spec.denominator not in known
    ]
    if broken_ratios:
        raise ValueError(
            f"Template {template.key} ratios reference unknown metrics: {', '.join(broken_ratios)}"
        )
    unknown_kinds = sorted({spec.kind for spec in template.metrics} - METRIC_KINDS)
    if unknown_kinds:
        raise ValueError(
            f"Template {template.key} declares unknown metric kinds: {', '.join(unknown_kinds)}"
        )
    if template.aggregation not in AGGREGATIONS:
        raise ValueError(
            f"Template {template.key} declares an unknown aggregation: {template.aggregation}"
        )


def _parse_period(source: PeriodInput, template: ReportTemplate, period: str) -> tuple[Period, list[dict]]:
    import pandas as pd

    headers, input_rows, row_numbers = _read_csv(source.contents, period)
    confirm_fields, mapped = _map_fields(headers, template, period)
    if not input_rows:
        raise ReportValidationError([issue(period, "没有可分析的商品行。")])
    raw = pd.DataFrame(input_rows, index=row_numbers, columns=range(len(headers)))
    columns = {
        field.key: raw[mapped[field.key]].str.strip() if field.key in mapped else ""
        for field in template.fields
    }
    values = pd.DataFrame(columns, index=raw.index)
    entity = template.entity
    values[entity.key] = values[entity.key].map(entity.normalize)
    days = {}
    if template.daily:
        parsed_dates = {}
        date_errors: list[dict] = []
        for row_number, text in values[template.date_field].items():
            try:
                parsed_dates[row_number] = _parse_day(text, period)
            except ReportValidationError as error:
                for item in error.errors:
                    date_errors.append({**item, "row": int(row_number)})
                parsed_dates[row_number] = None
        if date_errors:
            raise ReportValidationError(date_errors[:MAX_ERRORS])
        values[template.date_field] = values.index.map(parsed_dates)
        days = parsed_dates
        # A template with a rollup column reports one row per ad group, so a
        # repeated entity/day is expected and merged after parsing instead.
        duplicate_rows = values.duplicated(
            subset=[entity.key, template.date_field], keep="first",
        ) & False if template.rollup_field else values.duplicated(
            subset=[entity.key, template.date_field], keep="first",
        )
    else:
        duplicate_rows = values[entity.key].duplicated(keep="first")
    first_rows = values.loc[~duplicate_rows].reset_index().set_index(
        [entity.key, template.date_field] if template.daily else [entity.key]
    )["index"].to_dict()
    errors: list[dict] = []
    rows: list[ProductRow] = []
    field_labels = {field.key: field.label for field in template.fields}
    for record in values.itertuples():
        row_number = int(record.Index)
        key = getattr(record, entity.key)
        day = days.get(row_number) if template.daily else None
        if not re.fullmatch(entity.pattern, key):
            errors.append(issue(period, f"{entity.label}格式不正确。", row=row_number, field=field_labels[entity.key]))
        elif duplicate_rows.at[row_number]:
            lookup = (key, day) if template.daily else key
            scope = f"{key} 在 {day} 与第 {first_rows[lookup]} 行重复" if template.daily else f"{key} 与第 {first_rows[lookup]} 行重复"
            errors.append(issue(period, f"{scope}，请确认每{inline_label(entity.label)}每天只出现一次。", row=row_number, field=field_labels[entity.key]))
        if template.marketplace_field and getattr(record, template.marketplace_field, ""):
            if _header_key(getattr(record, template.marketplace_field)) not in template.markets():
                accepted = "、".join(sorted(template.markets())) or template.site
                errors.append(issue(
                    period, f"此模板只接受 {template.site} 站报表（可识别：{accepted}）。",
                    row=row_number, field=field_labels[template.marketplace_field],
                ))
        if template.currency_field and getattr(record, template.currency_field, ""):
            if _header_key(getattr(record, template.currency_field)) not in template.currencies():
                errors.append(issue(period, f"两期报表都必须使用 {template.currency}。", row=row_number, field=field_labels[template.currency_field]))

        parsed = {}
        for spec in template.metrics:
            try:
                parsed[spec.key] = spec.parse(getattr(record, spec.key))
            except ValueError as error:
                errors.append(issue(period, str(error), row=row_number, field=field_labels[spec.key]))
        if len(errors) >= MAX_ERRORS:
            break
        if len(parsed) == len(template.metrics):
            title = getattr(record, template.title_field, "") if template.title_field else ""
            parent = getattr(record, template.parent_field, "") if template.parent_field else ""
            rows.append(ProductRow(key, title, parent.upper() if parent else "", parsed, day))
    if errors:
        raise ReportValidationError(errors)
    if template.rollup_field:
        rows = _merge_rows(rows)
    for spec in template.metrics:
        if sum(row.metrics.get(spec.key, 0) for row in rows) > MAX_INTEGER:
            errors.append(issue(period, "列合计过大，请检查导出数据。", field=field_labels[spec.key]))
    if template.daily:
        outside = sorted({row.day for row in rows if row.day and not source.start <= row.day <= source.end})
        if outside:
            shown = "、".join(day.isoformat() for day in outside[:3])
            more = "" if len(outside) <= 3 else f" 等 {len(outside)} 天"
            errors.append(issue(period, f"明细日期 {shown}{more} 不在所选周期内，请核对日期范围。", field="日期"))
    if errors:
        raise ReportValidationError(errors)
    filename = PureWindowsPath(source.filename).name or f"{period}.csv"
    return Period(source.start, source.end, filename, rows), confirm_fields


def _input_errors(
    template: ReportTemplate, site: str | None, currency: str | None, **sources: PeriodInput,
) -> list[dict]:
    _check_template(template)
    errors = []
    if site not in (None, template.site) or currency not in (None, template.currency):
        errors.append(issue(
            "both", f"此模板只接受 {template.site} 站、{template.currency} 币种的报表。",
            field="站点与币种",
        ))
    for key, source in sources.items():
        if source.start > source.end:
            errors.append(issue(key, "结束日期须为开始日期当天或之后。", field="日期范围"))
    return errors


def parse_batch(
    source: PeriodInput, *, template: ReportTemplate, site: str | None = None, currency: str | None = None,
) -> tuple[Period, list[dict]]:
    """Validate and normalize one period for reuse in the report library."""

    errors = _input_errors(template, site, currency, current=source)
    if errors:
        raise ReportValidationError(errors)
    return _parse_period(source, template, "current")


def parse_report(
    current_input: PeriodInput,
    previous_input: PeriodInput,
    *,
    site: str | None = None,
    currency: str | None = None,
    is_demo: bool = False,
    template: ReportTemplate = AMAZON_US,
) -> Report:
    sources = {"current": current_input, "previous": previous_input}
    errors = _input_errors(template, site, currency, **sources)
    if not errors:
        if (current_input.end - current_input.start) != (previous_input.end - previous_input.start):
            errors.append(issue("both", "两期长度必须相同，开始和结束日期均计入周期。", field="日期范围"))
        if previous_input.end >= current_input.start:
            errors.append(issue("both", "上期结束日期必须早于本期开始日期，两期不可重叠。", field="日期范围"))
    if errors:
        raise ReportValidationError(errors)

    periods, fields = {}, {}
    for key, period_input in sources.items():
        try:
            periods[key], fields[key] = _parse_period(period_input, template, key)
        except ReportValidationError as error:
            errors.extend(error.errors)
    if errors:
        raise ReportValidationError(errors)

    validate_comparison_fields(template, fields["current"], fields["previous"])
    current, previous = periods["current"], periods["previous"]
    return Report(
        template.key, template.site, template.currency, is_demo, current, previous, fields,
        comparison_warnings(current, previous, template),
    )


def comparison_warnings(current: Period, previous: Period, template: ReportTemplate) -> list[str]:
    """Warnings that depend on both periods together.

    Building a dashboard from stored batches must produce exactly the same
    warnings as parsing the same files, so both paths call this function.
    """

    from .analysis import _aggregate

    entity_label = inline_label(template.entity.label)
    current_keys = {row.entity for row in current.rows}
    previous_keys = {row.entity for row in previous.rows}
    warnings = []
    if current_keys != previous_keys:
        warnings.append(
            f"仅本期出现 {len(current_keys - previous_keys)} 个{entity_label}，"
            f"仅上期出现 {len(previous_keys - current_keys)} 个{entity_label}。缺少的一期在加总时按 0 处理。"
        )
    if template.ratios:
        for label, period in (("本期", current), ("上期", previous)):
            rows_by_entity: dict[str, list[ProductRow]] = {}
            for row in period.rows:
                rows_by_entity.setdefault(row.entity, []).append(row)
            aggregates = [_aggregate(rows, template).metrics for rows in rows_by_entity.values()]
            for spec in template.ratios:
                blank = sum(not metrics.get(spec.denominator, 0) for metrics in aggregates)
                if blank:
                    warnings.append(
                        f"{label}有 {blank} 个{entity_label}的{spec.label}因分母为 0 而显示为无值。"
                    )
    return warnings


DEMO_DATES = ((date(2026, 11, 23), date(2026, 11, 29)), (date(2026, 11, 16), date(2026, 11, 22)))


class DemoUnavailableError(ValueError):
    """Raised when a template ships no sample files to preview."""

    def __init__(self, key: str):
        super().__init__(f"模板 {key} 没有可用的示例数据，请上传自己的 CSV。")
        self.key = key


def demo_report(template: ReportTemplate = AMAZON_US) -> Report:
    directory = Path(__file__).resolve().parent.parent / "samples"
    if not template.demo:
        raise DemoUnavailableError(template.key)
    current_name, previous_name = template.demo
    (current_start, current_end), (previous_start, previous_end) = DEMO_DATES
    return parse_report(
        PeriodInput(current_start, current_end, current_name, (directory / current_name).read_bytes()),
        PeriodInput(previous_start, previous_end, previous_name, (directory / previous_name).read_bytes()),
        is_demo=True, template=template,
    )
