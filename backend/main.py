from __future__ import annotations

import logging
from collections import OrderedDict
from datetime import date
from functools import lru_cache
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

import duckdb
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .analysis import (
    _declines, analysis_summary, batch_compatibility, consecutive_batches, dashboard_view,
    default_config, entity_rows, joined_series, primary_metric, query_entities, trend_series,
)
from .models import Period, Report
from .reports import (
    MAX_FILE_BYTES, TEMPLATES, DemoUnavailableError, PeriodInput, ReportTemplate,
    ReportValidationError, UnknownTemplateError, comparison_warnings, demo_report, issue,
    parse_batch, parse_report, sales_basis, template_for, validate_comparison_fields,
)
from .export import comparison_csv, joined_csv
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
            # Expired entries can sit anywhere in the order, so sweep them all
            # instead of only evicting the head.
            for key in [key for key, (expiry, _) in self._items.items() if expiry <= now]:
                del self._items[key]
            while len(self._items) >= MAX_PENDING_PREVIEWS:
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
    explore_metric: str | None = Field(default=None, max_length=64)
    explore_chart: Literal["bar", "pie"] | None = None


class LinkPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dashboard_id: str = Field(min_length=1, max_length=64)


class DashboardUpdate(ChartConfig):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=80)


class EntityQuery(BaseModel):
    """Filters for the paged entity detail list."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    search: str = Field(default="", max_length=120)
    presence: Literal["all", "decline", "current_only", "previous_only"] = "all"
    sort: Literal["current", "change", "relative", "entity", "title"] = "current"
    direction: Literal["asc", "desc"] = "desc"
    metric: str | None = Field(default=None, max_length=64)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=200)


class SaveBatchPayload(BaseModel):
    """Store one period of a preview so it can be reused later."""

    model_config = ConfigDict(extra="forbid")
    preview_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    period: Literal["current", "previous"] = "current"


class BatchSavePayload(BaseModel):
    """Create a dashboard from two stored batches."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    current_batch: str = Field(min_length=1, max_length=64)
    previous_batch: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    config: ChartConfig = Field(default_factory=ChartConfig)


class TrendQuery(BaseModel):
    """Multi-period trend over consecutive stored batches."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    end_batch: str = Field(min_length=1, max_length=64)
    periods: Literal[4, 12] = 4
    metric: str | None = Field(default=None, max_length=64)
    baseline: Literal["previous", "first"] = "previous"


class SavePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    preview_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    config: ChartConfig = Field(default_factory=ChartConfig)


def self_labels(template: ReportTemplate, key: str) -> dict:
    """Return the display metadata for one metric of a template."""

    for spec in (*template.metrics, *template.ratios):
        if spec.key == key:
            derived = spec in template.ratios
            kind = ("ratio" if spec.is_ratio else spec.unit) if derived else spec.kind
            return {"key": spec.key, "label": spec.label, "kind": kind, "ratio": derived and spec.is_ratio}
    return {"key": key, "label": key, "kind": "count", "ratio": False}


def _error(status: int, message: str) -> HTTPException:
    return HTTPException(status, detail={"message": message})


def _period_dates(*periods: tuple[str, str, str]) -> tuple[date, ...]:
    errors, dates = [], []
    for period, start, end in periods:
        for field, value in (("开始日期", start), ("结束日期", end)):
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

    @lru_cache(maxsize=1)
    def detail_data(dashboard_id: str) -> tuple[Report, ReportTemplate, list[dict]]:
        # Saved report data is immutable. Keep the current dashboard's rows
        # ready for repeated search, summary and paging requests.
        record = storage.report_record(dashboard_id)
        if record is None:
            raise _error(404, "找不到所选看板。")
        _, report = record
        template = template_for(report.template)
        return report, template, entity_rows(report, template)

    def show_preview(report: Report, template: ReportTemplate) -> dict:
        return {
            "preview_id": previews.add(report),
            "template_key": template.key,
            **dashboard_view(report, template.name, default_config(template), template),
        }

    @app.exception_handler(ReportValidationError)
    async def report_error(_request: Request, error: ReportValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": {"message": str(error), "errors": error.errors}})

    @app.exception_handler(DemoUnavailableError)
    async def demo_unavailable(_request: Request, error: DemoUnavailableError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": {
            "message": str(error),
            "errors": [issue("both", str(error), field="示例数据")],
        }})

    @app.exception_handler(UnknownTemplateError)
    async def template_error(_request: Request, error: UnknownTemplateError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": {
            "message": "请选择支持的报表模板。",
            "errors": [issue("both", f"未知模板 {error.key}。", field="报表模板")],
        }})

    @app.exception_handler(RequestValidationError)
    async def input_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        labels = {
            "file_current": ("current", "CSV 文件"),
            "file_previous": ("previous", "CSV 文件"),
            "file": ("current", "CSV 文件"),
            "start": ("current", "开始日期"),
            "end": ("current", "结束日期"),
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
        template: Annotated[str, Form()] = next(iter(TEMPLATES)),
        site: Annotated[str | None, Form()] = None,
        currency: Annotated[str | None, Form()] = None,
    ) -> dict:
        chosen = template_for(template.strip().lower())
        now_start, now_end, before_start, before_end = _period_dates(
            ("current", current_start, current_end), ("previous", previous_start, previous_end),
        )
        report = parse_report(
            PeriodInput(now_start, now_end, file_current.filename or "", file_current.file.read(MAX_FILE_BYTES + 1)),
            PeriodInput(before_start, before_end, file_previous.filename or "", file_previous.file.read(MAX_FILE_BYTES + 1)),
            site=site.strip().upper() if site else None,
            currency=currency.strip().upper() if currency else None,
            template=chosen,
        )
        return show_preview(report, chosen)

    @app.post("/api/preview/demo")
    def load_demo(template: str = next(iter(TEMPLATES))) -> dict:
        chosen = template_for(template.strip().lower())
        return show_preview(demo_report(chosen), chosen)

    @app.get("/api/templates")
    def list_templates() -> dict:
        return {"templates": [
            {
                "key": item.key, "name": item.name, "site": item.site, "currency": item.currency,
                "category": item.category, "description": item.description,
                "demo": bool(item.demo),
                "metrics": [
                    {"key": spec.key, "label": spec.label, "kind": spec.kind, "ratio": False}
                    for spec in item.metrics
                ] + [
                    {"key": spec.key, "label": spec.label,
                     "kind": "ratio" if spec.is_ratio else spec.unit, "ratio": spec.is_ratio}
                    for spec in item.ratios
                ],
                "fields": [
                    {"key": field.key, "label": field.label, "required": field.required,
                     "header": field.aliases[0]}
                    for field in item.fields
                ],
            }
            for item in TEMPLATES.values()
        ]}

    @app.get("/api/batches")
    def list_batches() -> dict:
        return {"batches": storage.batches()}

    @app.get("/api/batches/{batch_id}")
    def get_batch(batch_id: str) -> dict:
        saved = storage.batch(batch_id)
        if saved is None:
            raise _error(404, "找不到该报表批次。")
        return {key: value for key, value in saved.items() if key != "period"}

    @app.post("/api/batches", status_code=201)
    def save_batch(payload: SaveBatchPayload) -> dict:
        """Store one period of a preview as a reusable batch."""

        report = previews.get(payload.preview_id)
        if report is None:
            raise _error(404, "预览已过期，请重新导入或载入模拟数据。")
        batch_id = storage.save_batch(report, payload.period)
        return storage.batch(batch_id)

    @app.post("/api/batches/import", status_code=201)
    def import_batch(
        file: Annotated[UploadFile, File()],
        start: Annotated[str, Form()],
        end: Annotated[str, Form()],
        template: Annotated[str, Form()] = next(iter(TEMPLATES)),
    ) -> dict:
        chosen = template_for(template.strip().lower())
        first_day, last_day = _period_dates(("current", start, end))
        period, fields = parse_batch(
            PeriodInput(first_day, last_day, file.filename or "", file.file.read(MAX_FILE_BYTES + 1)),
            template=chosen,
        )
        batch_id = storage.save_period(
            period, template=chosen.key, site=chosen.site, currency=chosen.currency,
            is_demo=False, fields=fields,
        )
        return get_batch(batch_id)

    @app.post("/api/batches/trend")
    def batch_trend(query: TrendQuery) -> dict:
        """Compare the last N consecutive periods ending at the chosen batch.

        Periods are matched on the batch table alone, so a trend needs no
        dashboard: the same stored reports that feed a two-period comparison
        can be lined up over 4 or 12 weeks.
        """

        stored = storage.batch(query.end_batch)
        if stored is None:
            raise _error(404, "找不到所选报表批次。")
        template = template_for(stored["template"])
        metric = query.metric or primary_metric(template)
        if metric not in template.metric_keys and metric not in {spec.key for spec in template.ratios}:
            raise _error(422, "请选择该模板支持的指标。")
        siblings = [
            item for item in storage.batches()
            if item["template"] == template.key
            and item["site"] == stored["site"]
            and item["currency"] == stored["currency"]
        ]
        try:
            chosen, notes = consecutive_batches(siblings, query.end_batch, query.periods)
        except ValueError as error:
            raise _error(404, str(error)) from None
        loaded = []
        for item in chosen:
            found = storage.batch_period(item["id"])
            if found is None:
                raise _error(404, "找不到所选报表批次。")
            loaded.append(found)
        bases = {sales_basis(template, meta["fields"]) for meta, _ in loaded} - {None}
        if len(bases) > 1:
            raise _error(422, "所选趋势包含净销售额和毛销售额，请使用同一口径的报表。")
        series = trend_series(loaded, template, metric, query.baseline)
        series.update({
            "template": template.key,
            "template_name": template.name,
            "site": stored["site"],
            "currency": stored["currency"],
            "notes": notes,
            "requested": query.periods,
            "metrics": [self_labels(template, key) for key in template.metric_keys],
            "ratios": [self_labels(template, spec.key) for spec in template.ratios],
        })
        return series

    @app.post("/api/dashboards/from-batches", status_code=201)
    def save_from_batches(payload: BatchSavePayload) -> dict:
        """Build a dashboard from two batches, e.g. this week plus a stored one."""

        current = storage.batch(payload.current_batch)
        previous = storage.batch(payload.previous_batch)
        if current is None or previous is None:
            raise _error(404, "找不到所选报表批次。")
        problems = batch_compatibility(current, previous)
        if problems:
            raise _error(422, "两张报表无法对比：" + "；".join(problems) + "。")
        template = template_for(current["template"])
        validate_comparison_fields(template, current["fields"], previous["fields"])
        report = Report(
            template.key, current["site"], current["currency"],
            current["is_demo"] or previous["is_demo"],
            current["period"], previous["period"],
            {"current": current["fields"], "previous": previous["fields"]},
            comparison_warnings(current["period"], previous["period"], template),
        )
        updates = _check_metric(payload.config.model_dump(exclude_none=True), template)
        config = {**default_config(template), **updates}
        dashboard = storage.save_from_batches(
            payload.current_batch, payload.previous_batch, report,
            payload.name or template.name, config,
        )
        return dashboard

    @app.get("/api/dashboards")
    def list_dashboards() -> dict:
        return {"dashboards": storage.list()}

    @app.get("/api/dashboards/{dashboard_id}")
    def get_dashboard(dashboard_id: str) -> dict:
        dashboard = storage.get(dashboard_id)
        if dashboard is None:
            raise _error(404, "找不到所选看板。")
        return dashboard

    @app.post("/api/dashboards/{dashboard_id}/summary")
    def dashboard_summary_for(dashboard_id: str, query: EntityQuery | None = None) -> dict:
        """Chart and attribution rows for one metric, without the entity list."""

        _, template, rows = detail_data(dashboard_id)
        query = query or EntityQuery()
        metric = query.metric or primary_metric(template)
        if metric not in template.metric_keys and metric not in {spec.key for spec in template.ratios}:
            raise _error(422, "请选择该模板支持的指标。")
        summary = analysis_summary(rows, _declines(rows, metric), metric, additive=metric in template.metric_keys)
        summary["metric"] = metric
        return summary

    def _csv_response(body: str, filename: str) -> Response:
        # A filename with Chinese characters needs RFC 5987 encoding; the
        # ASCII fallback keeps older clients from showing a mangled name.
        from urllib.parse import quote

        ascii_name = "".join(
            char if char.isascii() and char not in '"\\' else "_" for char in filename
        ) or "export.csv"
        return Response(
            content=body.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition":
                     f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"},
        )

    @app.post("/api/dashboards/{dashboard_id}/export")
    def export_entities(dashboard_id: str, query: EntityQuery | None = None) -> Response:
        """Export the filtered comparison, covering every page of the filter."""

        record = storage.report_record(dashboard_id)
        if record is None:
            raise _error(404, "找不到所选看板。")
        saved, report = record
        template = template_for(saved["template"])
        query = query or EntityQuery()
        try:
            result = query_entities(
                report, template,
                search=query.search, presence=query.presence, sort=query.sort,
                direction=query.direction, metric=query.metric,
                offset=0, limit=len(report.current.rows) + len(report.previous.rows),
            )
        except ValueError as error:
            raise _error(422, f"无法导出：{error}。") from None
        body = comparison_csv(report, result["items"], template)
        return _csv_response(body, f"{saved['name']}-对比.csv")

    @app.get("/api/dashboards/{dashboard_id}/joined/{other_id}/export")
    def export_joined(dashboard_id: str, other_id: str) -> Response:
        left = storage.get(dashboard_id)
        right = storage.get(other_id)
        if left is None or right is None:
            raise _error(404, "找不到要关联的看板。")
        left_template = _link_template(left, "左侧")
        right_template = _link_template(right, "右侧")
        _check_link_scope(left, right)
        join = joined_series(
            storage.period_rows(dashboard_id, "current"),
            storage.period_rows(other_id, "current"),
            left_metric=left_template.linkable_metric,
            right_metric=right_template.linkable_metric,
            left_site=left["site"], right_site=right["site"],
        )
        join["left_label"] = self_labels(left_template, left_template.linkable_metric)
        join["right_label"] = self_labels(right_template, right_template.linkable_metric)
        body = joined_csv(join, left, right)
        return _csv_response(body, f"{left['name']}-{right['name']}-联动.csv")

    @app.post("/api/dashboards/{dashboard_id}/entities")
    def list_entities(dashboard_id: str, query: EntityQuery | None = None) -> dict:
        """Page the entity detail list without loading every row into the browser."""

        report, template, products = detail_data(dashboard_id)
        query = query or EntityQuery()
        try:
            return query_entities(
                report, template,
                search=query.search, presence=query.presence, sort=query.sort,
                direction=query.direction, metric=query.metric,
                offset=query.offset, limit=query.limit, products=products,
            )
        except ValueError as error:
            raise _error(422, f"无法读取明细：{error}。") from None

    @app.get("/api/dashboards/{dashboard_id}/entity")
    def get_entity(dashboard_id: str, entity: str) -> dict:
        record = storage.report_record(dashboard_id, entity=entity)
        if record is None:
            raise _error(404, "找不到所选看板。")
        _, report = record
        products = entity_rows(report)
        if not products:
            raise _error(404, "找不到该实体。")
        return products[0]

    @app.post("/api/dashboards", status_code=201)
    def save_dashboard(payload: SavePayload) -> dict:
        report = previews.get(payload.preview_id)
        if report is None:
            existing = storage.get(payload.preview_id)
            if existing is not None:
                # Retrying a save is idempotent, but the retry may carry a new
                # name; keep the stored dashboard and apply the rename.
                if payload.name and payload.name != existing["name"]:
                    return storage.update(payload.preview_id, name=payload.name) or existing
                return existing
            raise _error(404, "预览已过期，请重新导入或载入模拟数据。")
        template = template_for(report.template)
        updates = _check_metric(payload.config.model_dump(exclude_none=True), template)
        config = {**default_config(template), **updates}
        dashboard = storage.save(payload.preview_id, report, payload.name or template.name, config)
        previews.discard(payload.preview_id)
        return dashboard

    def _check_metric(values: dict, template: ReportTemplate) -> dict:
        """Accept raw metrics and per-unit averages in Explore."""

        metric = values.get("explore_metric")
        if metric is not None and metric not in default_config(template)["explore_metrics"]:
            raise ReportValidationError([issue("both", "请选择该模板支持的探索指标。", field="探索指标")])
        return values

    @app.patch("/api/dashboards/{dashboard_id}/config")
    def update_config(dashboard_id: str, config: ChartConfig) -> dict:
        current = storage.get(dashboard_id)
        if current is None:
            raise _error(404, "找不到所选看板。")
        values = _check_metric(config.model_dump(exclude_none=True), template_for(current["template"]))
        dashboard = storage.update(dashboard_id, updates=values)
        if dashboard is None:
            raise _error(404, "找不到所选看板。")
        return dashboard

    @app.get("/api/dashboards/{dashboard_id}/links")
    def list_links(dashboard_id: str) -> dict:
        if storage.get(dashboard_id) is None:
            raise _error(404, "找不到所选看板。")
        return {"links": storage.links(dashboard_id)}

    def _link_template(view: dict, side: str) -> ReportTemplate:
        template = template_for(view["template"])
        if not template.daily or not view["analysis"]["timeseries"]["available"]:
            raise _error(422, f"{side}看板不是按日明细，无法按日期关联。")
        if not template.linkable_metric:
            raise _error(422, f"{side}看板的模板没有可关联的指标。")
        return template

    def _check_link_scope(left: dict, right: dict) -> None:
        """Refuse a join whose sides cannot share a (site, entity, day) key."""

        for label, key in (("站点", "site"), ("币种", "currency")):
            if left[key] != right[key]:
                raise _error(
                    422,
                    f"两张看板的{label}不一致（{left[key]} 与 {right[key]}），无法按日期关联。",
                )
        if left["entity"]["key"] != right["entity"]["key"]:
            raise _error(
                422,
                f"两张看板使用不同的实体编号（{left['entity']['label']} 与 {right['entity']['label']}），无法关联。",
            )

    @app.post("/api/dashboards/{dashboard_id}/links", status_code=201)
    def create_link(dashboard_id: str, payload: LinkPayload) -> dict:
        left = storage.get(dashboard_id)
        right = storage.get(payload.dashboard_id)
        if left is None or right is None:
            raise _error(404, "找不到要关联的看板。")
        if dashboard_id == payload.dashboard_id:
            raise _error(422, "不能关联同一张看板。")
        _link_template(left, "左侧")
        _link_template(right, "右侧")
        _check_link_scope(left, right)
        link = storage.link(dashboard_id, payload.dashboard_id)
        if link is None:
            raise _error(404, "找不到要关联的看板。")
        return link

    @app.delete("/api/links/{link_id}", status_code=204)
    def delete_link(link_id: str) -> Response:
        if not storage.unlink(link_id):
            raise _error(404, "找不到该关联。")
        return Response(status_code=204)

    @app.get("/api/dashboards/{dashboard_id}/joined/{other_id}")
    def joined_view(dashboard_id: str, other_id: str) -> dict:
        left = storage.get(dashboard_id)
        right = storage.get(other_id)
        if left is None or right is None:
            raise _error(404, "找不到要关联的看板。")
        left_template = _link_template(left, "左侧")
        right_template = _link_template(right, "右侧")
        _check_link_scope(left, right)
        left_metric = left_template.linkable_metric
        right_metric = right_template.linkable_metric
        join = joined_series(
            storage.period_rows(dashboard_id, "current"),
            storage.period_rows(other_id, "current"),
            left_metric=left_metric,
            right_metric=right_metric,
            left_site=left["site"],
            right_site=right["site"],
        )
        join["left_label"] = self_labels(left_template, left_metric)
        join["right_label"] = self_labels(right_template, right_metric)
        return {"left": left, "right": right, "join": join}

    @app.patch("/api/dashboards/{dashboard_id}")
    def update_dashboard(dashboard_id: str, payload: DashboardUpdate) -> dict:
        values = payload.model_dump(exclude_none=True, mode="python")
        name = values.pop("name", None)
        if values:
            current = storage.get(dashboard_id)
            if current is None:
                raise _error(404, "找不到所选看板。")
            values = _check_metric(values, template_for(current["template"]))
        dashboard = storage.update(dashboard_id, name=name, updates=values or None)
        if dashboard is None:
            raise _error(404, "找不到所选看板。")
        return dashboard

    return app


app = create_app()
