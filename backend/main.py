from __future__ import annotations

import logging
from collections import OrderedDict
from datetime import date
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

import duckdb
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .analysis import DEFAULT_CONFIG, dashboard_view
from .models import Report
from .reports import (
    AMAZON_US, MAX_FILE_BYTES, PeriodInput, ReportValidationError, demo_report, issue, parse_report,
)
from .storage import DashboardStore

logger = logging.getLogger(__name__)
PREVIEW_TTL_SECONDS = 3600
MAX_PENDING_PREVIEWS = 8


class PreviewCache:
    def __init__(self):
        self._lock = Lock()
        self._items: OrderedDict[str, tuple[float, Report]] = OrderedDict()

    def add(self, report: Report) -> str:
        identifier = uuid4().hex
        with self._lock:
            now = monotonic()
            while self._items and (len(self._items) >= MAX_PENDING_PREVIEWS or next(iter(self._items.values()))[0] <= now):
                self._items.popitem(last=False)
            self._items[identifier] = (now + PREVIEW_TTL_SECONDS, report)
        return identifier

    def get(self, identifier: str) -> Report | None:
        with self._lock:
            item = self._items.get(identifier)
            if item is not None and item[0] > monotonic():
                return item[1]
            self._items.pop(identifier, None)
        return None

    def discard(self, identifier: str) -> None:
        with self._lock:
            self._items.pop(identifier, None)


class ChartConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    explore_metric: Literal["sales", "units"] | None = None
    explore_chart: Literal["bar", "pie"] | None = None


class DashboardUpdate(ChartConfig):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=80)


class SavePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    preview_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    config: ChartConfig = Field(default_factory=ChartConfig)


def _error(status: int, message: str) -> HTTPException:
    return HTTPException(status, detail={"message": message})


def _period_dates(current_start: str, current_end: str, previous_start: str, previous_end: str) -> tuple[date, date, date, date]:
    errors, dates = [], []
    for period, field, value in (
        ("current", "开始日期", current_start), ("current", "结束日期", current_end),
        ("previous", "开始日期", previous_start), ("previous", "结束日期", previous_end),
    ):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError(value)
            dates.append(parsed)
        except ValueError:
            errors.append(issue(period, "请填写 YYYY-MM-DD 格式的有效日期。", field=field))
    if errors:
        raise ReportValidationError(errors)
    return tuple(dates)


def create_app(store: DashboardStore | None = None) -> FastAPI:
    app = FastAPI(title="览数", version="0.1.0")
    storage = store if store is not None else DashboardStore()
    previews = PreviewCache()

    def show_preview(report: Report) -> dict:
        return {"preview_id": previews.add(report), **dashboard_view(report, AMAZON_US.name, DEFAULT_CONFIG)}

    @app.exception_handler(ReportValidationError)
    async def report_error(_request: Request, error: ReportValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": {"message": str(error), "errors": error.errors}})

    @app.exception_handler(RequestValidationError)
    async def input_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        labels = {
            "file_current": ("current", "CSV 文件"),
            "file_previous": ("previous", "CSV 文件"),
            "current_start": ("current", "开始日期"),
            "current_end": ("current", "结束日期"),
            "previous_start": ("previous", "开始日期"),
            "previous_end": ("previous", "结束日期"),
            "name": ("both", "看板名称"),
            "explore_metric": ("both", "探索指标"),
            "explore_chart": ("both", "图表类型"),
        }
        errors = []
        for entry in error.errors():
            period, label = labels.get(entry["loc"][-1], ("both", "请求参数"))
            message = "请填写此项。" if entry["type"] == "missing" else "内容无效，请检查后重试。"
            errors.append(issue(period, message, field=label))
        return JSONResponse(status_code=422, content={"detail": {"message": "请检查输入。", "errors": errors}})

    @app.exception_handler(duckdb.Error)
    @app.exception_handler(OSError)
    async def persistence_error(_request: Request, error: Exception) -> JSONResponse:
        logger.error("Local data access failed", exc_info=error)
        return JSONResponse(
            status_code=500,
            content={"detail": {"message": "无法读写本地数据，请检查数据目录权限或环境变量 LANSHU_DATA_DIR。"}},
        )

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/api/preview")
    def preview(
        file_current: Annotated[UploadFile, File()],
        file_previous: Annotated[UploadFile, File()],
        current_start: Annotated[str, Form()],
        current_end: Annotated[str, Form()],
        previous_start: Annotated[str, Form()],
        previous_end: Annotated[str, Form()],
        site: Annotated[str, Form()] = "US",
        currency: Annotated[str, Form()] = "USD",
    ) -> dict:
        now_start, now_end, before_start, before_end = _period_dates(current_start, current_end, previous_start, previous_end)
        report = parse_report(
            PeriodInput(now_start, now_end, file_current.filename or "", file_current.file.read(MAX_FILE_BYTES + 1)),
            PeriodInput(before_start, before_end, file_previous.filename or "", file_previous.file.read(MAX_FILE_BYTES + 1)),
            site=site.strip().upper(), currency=currency.strip().upper(),
        )
        return show_preview(report)

    @app.post("/api/preview/demo")
    def load_demo() -> dict:
        return show_preview(demo_report())

    @app.get("/api/dashboards")
    def list_dashboards() -> dict:
        return {"dashboards": storage.list()}

    @app.get("/api/dashboards/{dashboard_id}")
    def get_dashboard(dashboard_id: str) -> dict:
        dashboard = storage.get(dashboard_id)
        if dashboard is None:
            raise _error(404, "找不到所选看板。")
        return dashboard

    @app.post("/api/dashboards", status_code=201)
    def save_dashboard(payload: SavePayload) -> dict:
        report = previews.get(payload.preview_id)
        if report is None:
            existing = storage.get(payload.preview_id)
            if existing is not None:
                return existing
            raise _error(404, "预览已过期，请重新导入或载入模拟数据。")
        config = {**DEFAULT_CONFIG, **payload.config.model_dump(exclude_none=True)}
        dashboard = storage.save(payload.preview_id, report, payload.name or AMAZON_US.name, config)
        previews.discard(payload.preview_id)
        return dashboard

    @app.patch("/api/dashboards/{dashboard_id}/config")
    def update_config(dashboard_id: str, config: ChartConfig) -> dict:
        dashboard = storage.update(dashboard_id, updates=config.model_dump(exclude_none=True))
        if dashboard is None:
            raise _error(404, "找不到所选看板。")
        return dashboard

    @app.patch("/api/dashboards/{dashboard_id}")
    def update_dashboard(dashboard_id: str, payload: DashboardUpdate) -> dict:
        values = payload.model_dump(exclude_none=True, mode="python")
        name = values.pop("name", None)
        dashboard = storage.update(dashboard_id, name=name, updates=values)
        if dashboard is None:
            raise _error(404, "找不到所选看板。")
        return dashboard

    return app


app = create_app()
