# 览数 · 项目文档

面向代码 review 与后续维护。README 讲怎么用，本文讲为什么这样写。

## 1. 目标与边界

览数解决的问题是：把亚马逊美国站导出的两期报表做对比，指出哪些商品的哪个指标在下滑，并给出**可观察的现象**与**待核查的原因**两级信息。

明确的边界：

- 单机、单人工具。没有账号、权限、多租户或并发写入设计。
- 只做对比与归因，不做预测，不自动下结论。所有建议都表述为「需核查」，不宣称因果。
- 数据不出本机。

## 2. 分层架构

```
                 ┌─────────────────────────────┐
   CSV  ────────►│ reports.py   解析与校验      │
                 └──────────────┬──────────────┘
                                │ Report / Period / ProductRow
                 ┌──────────────▼──────────────┐
                 │ analysis.py  计算与归因      │
                 └──────────────┬──────────────┘
                                │ dict（视图模型）
                 ┌──────────────▼──────────────┐
                 │ storage.py   DuckDB 持久化   │
                 └──────────────┬──────────────┘
                                │ JSON
                 ┌──────────────▼──────────────┐
                 │ main.py      FastAPI 路由    │
                 └──────────────┬──────────────┘
                                │ HTTP
                 ┌──────────────▼──────────────┐
                 │ frontend/src React + ECharts │
                 └─────────────────────────────┘
```

依赖方向单向向下。`models.py` 是唯一的共享数据结构层，不依赖其他模块。

### 模块职责

| 文件 | 职责 | 不做什么 |
|---|---|---|
| `models.py` | 数据类与指标规格（`MetricSpec`、`RatioSpec`、`ProductRow`、`Period`、`Report`） | 不含业务规则 |
| `reports.py` | 模板注册、CSV 解码、字段映射、逐行校验、构建 `Report` | 不做跨期比较 |
| `analysis.py` | 两期对齐、指标计算、变化与归因、时间序列、表连接 | 不碰 IO |
| `storage.py` | DuckDB schema、读写、迁移、看板关联 | 不做指标计算 |
| `main.py` | 路由、请求校验、错误映射、预览缓存 | 不含业务逻辑 |

## 3. 核心设计决策

### 3.1 指标是数据，不是代码

早期版本把 `sales_cents`/`units`/`sessions` 硬编码在模型、分析、存储和界面四处。加第二个报表模板时这个设计直接失效。

现在模板声明 `metrics` 与 `ratios`，下游全部迭代模板：

```python
metrics=(MetricSpec("sales_cents", "销售额", "money"), ...),
ratios=(RatioSpec("conversion", "单位会话销量比", "units", "sessions"), ...),
```

`MetricSpec.parse` 按 `kind` 分派解析器，`RatioSpec.compute` 在两个指标间做除法。加入广告模板和库存模板时，分析和存储代码**零改动**。

按日模板把每天一行折回整期值时，不能假定所有指标都可加。模板用 `aggregation` 声明口径：流量型指标用 `sum`（默认）逐日累加，库存这类时点存量用 `last` 取期末快照。缺少这条声明时，库存看板的「本期可售库存」会把七天的快照相加，得到一个没有任何业务含义的数字。

### 3.2 金额用整数分

`_money()` 把 `$1,234.56` 解析为 `123456`，全链路以分存储与计算，只在渲染时除以 100。避免了浮点累加误差——报表合计对不上账是这类工具最不能犯的错。

比率则用 `Fraction` 精算，仅在序列化时转 `float`，保证 `323/4000` 这类比较精确。

### 3.3 指标长表存储

`report_metrics(dashboard_id, period, entity, day, metric, value)` 而非固定列。新增指标不需要改表结构，这是 3.1 能成立的前提。

`day` 参与主键以支持日粒度。整期汇总的模板没有行级日期，写入哨兵日期 `0001-01-01`，读取时还原为 `None`，API 层永远看不到哨兵值。

### 3.4 零分母是「无值」，不是 0

`RatioSpec.compute` 在分母为 0 时返回 `None`，JSON 中为 `null`，界面显示为 `—`。把「零会话」当成「转化率为 0」会得出完全错误的结论。

同一原则贯穿表连接：缺失的库存快照不补 0，而是单独计数并提示。

### 3.5 预览不落盘

`/api/preview` 只把 `Report` 放进内存 `PreviewCache`（TTL 1 小时、最多 8 条、FIFO 淘汰），`POST /api/dashboards` 才写入 DuckDB。

这样用户可以先反复调整日期和文件而不产生垃圾数据。测试对此有强断言（`assertFalse(self.data_dir.exists())`）。

保存是幂等的：预览过期后重复提交同一 `preview_id` 会返回已存在的看板，而不是报错。

### 3.6 模板自检

`_check_template` 在加载时验证：每个 `metrics` 键有对应 `fields` 声明，`diagnostics` 与 `ratios` 引用的指标存在，`kind` 与 `aggregation` 取值合法，实体、`date_field` 与各 `*_field` 都有列声明。把「模板写错」从运行期故障提前成启动期错误。

### 3.7 日粒度下的整期口径

按日模板同时提供两种视图，两者必须能对上：

- **趋势**：逐日序列，本期与对照期各一条线。
- **整期合计**：按 `aggregation` 把每个实体的多行折成一个值，再对实体求和。

早期实现把按日行放进 `{entity: row}` 字典，同名实体只留下最后一天，导致商品明细与整期合计相差数倍，而测试只断言了合计与趋势，恰好绕过了出错的那条路径。现在 `_aggregate` 显式折叠每个实体的全部行，并且有回归测试断言「逐行相加 == 整期合计」。

## 4. 数据模型

### 4.1 领域对象

```python
ProductRow(entity, title, parent_asin, metrics: Mapping[str,int], day: date | None)
Period(start, end, filename, rows: list[ProductRow])
Report(template, site, currency, is_demo, current, previous, fields, warnings)
```

`ProductRow.entity` 存放模板声明的键值：商品模板中是子 ASIN，广告模板中是广告活动名。API 响应中的对应字段同样是 `entity`，界面上的显示名取 `template.entity.label`。

`day` 为 `None` 表示整期汇总行。

### 4.2 存储表

| 表 | 主键 | 说明 |
|---|---|---|
| `dashboards` | `id` | 看板头信息、两期元数据、字段映射、警告、配置 |
| `report_entities` | `(dashboard_id, period, entity, day)` | 实体与其标题/上级 |
| `report_metrics` | `(dashboard_id, period, entity, day, metric)` | 指标值 |
| `dashboard_links` | `id` + `UNIQUE(left_id, right_id)` | 看板关联，无序对 |

`config` 是 JSON 列，保存 `explore_metric`、`explore_chart`、`rules_version` 及由模板派生的指标元数据。

### 4.3 迁移

`_prepare()` 在每次连接后按固定顺序执行：

1. `_ensure_day_column` —— 为缺少 `day` 列的旧表重建表结构（DuckDB 不支持给主键加列）
2. 执行 `SCHEMA` —— 创建缺失的表
3. `_migrate_legacy` —— 把更早的 `report_rows` 宽表折叠进长表并删除

顺序不能调换：`_migrate_legacy` 依赖 `report_entities` 已存在。迁移测试 `test_legacy_report_rows_database_is_migrated_in_place` 会用真实旧库结构验证。

配置中的陈旧键（旧版硬编码的 `metric_definitions` 等）在 `_merge_config` 中丢弃，改由当前模板重新生成。

## 5. API

所有响应在出错时返回 `{"detail": {"message": str, "errors": [{period, row?, field?, message}]}}`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/templates` | 已注册模板及其指标、字段 |
| POST | `/api/preview` | 上传两份 CSV 解析预览，不落盘 |
| POST | `/api/preview/demo` | 载入指定模板的示例数据 |
| GET | `/api/dashboards` | 看板列表 |
| GET | `/api/dashboards/{id}` | 看板详情 |
| POST | `/api/dashboards` | 保存预览为看板 |
| PATCH | `/api/dashboards/{id}` | 改名称 |
| PATCH | `/api/dashboards/{id}/config` | 改图表配置 |
| GET/POST | `/api/dashboards/{id}/links` | 列出/建立关联 |
| DELETE | `/api/links/{link_id}` | 解除关联 |
| GET | `/api/dashboards/{id}/joined/{other}` | 按日连接两份明细 |

状态码约定：`422` 表示输入有问题（校验失败、模板不支持、粒度不匹配），`404` 表示对象不存在，`500` 表示本地数据读写失败。

## 6. 前端结构

```
App.tsx          路由（#/page/id/entity）、看板加载、配置与关联的状态编排
api.ts           全部类型定义 + fetch 封装 + ApiError
format.ts        金额/百分比/计数格式化，按 MetricSpec.kind 分派
ImportFlow.tsx   模板选择、双文件拖拽、字段确认
ReportViews.tsx  Overview / ProductDetail / Explore / Linked 四个视图
Charts.tsx       ECharts 封装：Change/Composition/Compare/Trend/DualAxis
```

路由用 URL hash，不引入 router 依赖。页面状态由 `App` 统一持有，视图组件无副作用。

图表 option 用 `useMemo` 按数据与规格缓存，避免父组件重渲染触发 `setOption(..., true)` 全量替换。

**已知陷阱**：ECharts 的 `aria.enabled` 会用生成的描述覆盖容器的 `aria-label`，因此图表额外带 `data-chart-label` 作为测试与无障碍钩子。

## 7. 测试策略

| 文件 | 覆盖 |
|---|---|
| `test_reports.py` | 编码嗅探、引号解析、表头歧义、金额与日期解析、样例数据口径 |
| `test_analysis.py` | 对齐、加权转化率、归因阈值、第二模板通用性、模板自检 |
| `test_api.py` | 端到端 API、预览不落盘、幂等保存、迁移、关联、日粒度校验 |
| `checks/browser.mjs` | 真实 Chromium 走完整用户流程，含重启后恢复 |

单元测试用真实示例 CSV 而非内联字符串，保证样例数据与文档口径一致。

## 8. 已知限制与后续方向

**当前限制**

- 只支持单一站点（US）与单一币种（USD）。`MARKETS`/`CURRENCIES` 是可扩展的表，但校验逻辑假定站点固定。
- 关联只按 `(实体, 日期)` 匹配，未纳入站点维度，因此同站多市场对比无法区分。
- 归因的首个观察句仍以「本期{主指标}低于上期」为固定句式，流量与转化两句已按模板标签生成。
- `parent_asin` 保留 Amazon 源列的命名，对没有该列的模板恒为空字符串。
- 单文件 DuckDB，无并发写入控制，超出单用户场景未验证。
- 趋势折线图把两期各自的第 1..N 天对齐到同一条横轴，未按日历日期对齐；两期天数相同时成立，天数不同时需要按日期对齐。
- 保存是幂等的，但重复提交同一 `preview_id` 时新填的看板名称会被忽略（沿用首次保存的名称）。

**已解决的早期债务**

- 关联的指标对已由模板的 `link_metric` 声明，不再硬编码 `available`。
- 归因文案已按 `diagnostics` 与模板标签泛化。
- `ProductRow` 与 API 的 `asin` 键已重命名为 `entity`，与实体语义一致。

**推荐顺序**

1. 若需要多市场，把 `site` 纳入关联键并放宽 `MARKETS` 校验。
2. 把归因的首个观察句也改为按 `presence`/`diagnostics` 生成。
3. 关联视图按 `(实体, 日期, 站点)` 分组，支持同站多市场对比。

## 9. Review 关注点

建议重点检查：

- `reports.py` 的 `_parse_period`：校验分支较多，注意 `MAX_ERRORS` 截断后的行为。
- `analysis.py` 的 `_fold`/`_aggregate`：按日行折叠成整期值的唯一入口，任何新的按日模板都要确认 `aggregation` 取值正确。
- `storage.py` 的 `_prepare`：迁移顺序与幂等性，重复打开是否稳定。
- `analysis.py` 的 `_diagnostics`：阈值比较用 `Fraction`，注意 `None` 分支。
- `main.py` 的 `joined_view`：粒度检查在前后两侧都做，错误信息需要能定位是哪一侧。
- `Charts.tsx`：`useMemo` 依赖数组是否完整，遗漏会导致图表不刷新。
