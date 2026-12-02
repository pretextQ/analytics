from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Optional


def inline_label(label: str) -> str:
    """Keep Chinese prose from running into an ASCII-ending label such as 子 ASIN."""

    return f"{label} " if label and label[-1].isascii() and label[-1].isalnum() else label


def round_money_cents(cents: int | float | Fraction) -> int:
    """Round fractional cents to whole cents, with ties away from zero."""

    if isinstance(cents, int):
        return cents
    amount = Fraction(str(cents)) if isinstance(cents, float) else cents
    magnitude = int(abs(amount) + Fraction(1, 2))
    return -magnitude if amount < 0 else magnitude


@dataclass(frozen=True)
class MetricSpec:
    """A metric imported directly from a source file."""

    key: str
    label: str
    kind: str
    definition: str = ""

    def parse(self, value: str) -> int:
        from .reports import _decimal, _integer, _money, _percent

        if self.kind == "money":
            return _money(value)
        if self.kind == "ratio":
            return _percent(value)
        if self.kind == "decimal":
            return _decimal(value)
        return _integer(value)


# How a derived metric is presented and compared.
#
#   ratio  - a share of the whole: rendered as a percentage, and its change is
#            shown in percentage points (单位会话销量比, ACOS, 点击率).
#   mean   - an average per unit: money per order, money per unit, units per SKU.
#            It uses the numerator's own unit, and its change is a relative
#            percentage, because "3 percentage points of an average price" means
#            nothing to a reader.
DERIVED_KINDS = ("ratio", "mean")


@dataclass(frozen=True)
class RatioSpec:
    """A metric derived from two imported metrics of the same row."""

    key: str
    label: str
    numerator: str
    denominator: str
    definition: str = ""
    # "ratio" for shares, "mean" for averages such as average order value.
    kind: str = "ratio"
    # Display unit of a mean: "money" renders cents as currency, anything else
    # renders a count. Ignored for ratios, which are always percentages.
    unit: str = "money"

    def compute(self, values: Mapping[str, int]) -> Optional[Fraction]:
        denominator = values.get(self.denominator, 0)
        if not denominator:
            return None
        return Fraction(values.get(self.numerator, 0), denominator)

    @property
    def is_ratio(self) -> bool:
        """True when the value is a share of a whole rather than an average."""

        return self.kind == "ratio"


class ZeroMetrics(Mapping[str, int]):
    """Metric mapping that reports 0 for every key, used for a missing row."""

    def __getitem__(self, key: str) -> int:
        return 0

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0


EMPTY_METRICS = ZeroMetrics()


@dataclass(frozen=True)
class ProductRow:
    """One report row, keyed by the template's entity column.

    `entity` holds whatever the template declares as its key: a child ASIN
    for the product templates, a campaign name for the ads template.
    `parent_asin` keeps its name because it mirrors the Amazon source
    column and is empty for templates without that column.
    """

    entity: str
    title: str
    parent_asin: str
    metrics: Mapping[str, int]
    day: date | None = None


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    filename: str
    rows: list[ProductRow]

    def metadata(self) -> dict:
        days = sorted({row.day for row in self.rows if row.day is not None})
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "filename": self.filename,
            "row_count": len(self.rows),
            "grain": "daily" if days else "period",
            "days": len(days),
        }


@dataclass(frozen=True)
class Report:
    template: str
    site: str
    currency: str
    is_demo: bool
    current: Period
    previous: Period
    fields: dict
    warnings: list[str]
