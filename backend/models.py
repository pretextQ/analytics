from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ProductRow:
    asin: str
    title: str
    parent_asin: str
    sales_cents: int
    units: int
    sessions: int


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    filename: str
    rows: list[ProductRow]

    def metadata(self) -> dict:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "filename": self.filename,
            "row_count": len(self.rows),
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
