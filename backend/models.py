from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Optional


def inline_label(label: str) -> str:
    """Keep Chinese prose from running into an ASCII-ending label such as 子 ASIN."""

    return f"{label} " if label and label[-1].isascii() and label[-1].isalnum() else label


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


@dataclass(frozen=True)
class RatioSpec:
    """A metric derived from two imported metrics of the same row."""

    key: str
    label: str
    numerator: str
    denominator: str
    definition: str = ""

    def compute(self, values: Mapping[str, int]) -> Optional[Fraction]:
        denominator = values.get(self.denominator, 0)
        if not denominator:
            return None
        return Fraction(values.get(self.numerator, 0), denominator)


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
