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

模板用 `aggregation` 声明按日行的汇总口径。流量指标用 `sum`（默认）逐日累加，库存等时点存量用 `last` 汇总各实体在所选周期内最近一次快照。明细提供快照日期，预览和看板提示各期有多少实体使用了早于期末的快照。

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

保存是幂等的：预览过期后重复提交同一 `preview_id` 会返回已存在的看板，而不是报错；请求里带了新名称时顺带应用改名，因此「重试保存」不会丢掉用户刚输入的名字。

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
| `test_analysis.py` | 对齐、加权转化率、归因阈值与数值句式、站点分隔的关联键、第二模板通用性、模板自检 |
| `test_api.py` | 端到端 API、预览不落盘、幂等保存与改名、迁移、关联与站点校验、日粒度校验 |
| `checks/browser.mjs` | 真实 Chromium 走完整用户流程，含重启后恢复 |

单元测试用真实示例 CSV 而非内联字符串，保证样例数据与文档口径一致。

## 8. 设计边界与已解决债务

**设计边界**（刻意不做，不是待办）

- 单机、单人、单文件 DuckDB。没有并发写入控制，超出单用户场景未验证。
- 只支持单一站点（US）与单一币种（USD）。`MARKETS`/`CURRENCIES` 是可扩展的表，但校验逻辑假定站点固定。
- 只做对比与归因，不做预测，不宣称因果。

**仍存在的实现取舍**

- 趋势折线图从两期各自的开始日期按自然日对齐，横轴显示本期日期，缺失点留空。这是为了让两周趋势在相同宽度内可比，代价是无法按绝对日期读图。
- `parent_asin` 保留 Amazon 源列的命名。没有该列的模板在 API 中返回 `null`，界面据此省略上级行。

**已解决的早期债务**

- **保存幂等且可改名**。重复提交同一 `preview_id` 会返回已存在的看板，并在请求带新名称时应用改名（回归测试 `test_repeated_save_applies_the_new_name`）。早期文档曾写「新名称被忽略」，该说法已随修复失效。
- **归因首句由数据驱动**。首个观察句不再使用固定句式，而是渲染两期的实际值与变化率，例如「本期销售额为 $1,395.00，上期为 $1,869.30，下降 25.37%。」。上升时同一句式陈述「持平或上升」，不会把上升描述成下滑。句式由 `diagnostics.primary` 决定，指标按 `MetricSpec.kind` 格式化。
- **关联键包含站点**。`joined_series` 以 `(站点, 实体, 日期)` 匹配，关联的创建与读取都会先校验两侧站点与币种一致，不一致返回 422。同一 ASIN 在两个站点的数据不会再被当成同一个序列。
- **关联指标由模板声明**。指标对来自 `link_metric`，不再硬编码 `available`。
- **归因文案按模板泛化**。由 `diagnostics` 与模板标签驱动，四个模板共用同一套规则。
- **实体命名统一**。`ProductRow` 与 API 的 `asin` 键已重命名为 `entity`，与实体语义一致。

优先开发的改动见[后续开发路线](#9-后续开发路线)。

## 9. 后续开发路线

以下为待开发事项。性能基准基于提交 `c1fafb6`，使用本机虚拟环境和合成数据。第一批依次做按日聚合、明细分页与筛选、CSV 导出，可沿用当前 DuckDB 表结构。之后先做报表批次复用，再做多期趋势和商品级广告联动。

### 9.1 按日期一次聚合 ✅ 已完成

旧实现为每个日期和指标反复扫描两期明细，是日期数乘以指标数的重复遍历。现在 `_period_series` 每期只遍历一次，先按日期累加原始指标，再用当日汇总的分子和分母计算派生比率。日期按升序输出，零分母保留空值，缺报日继续由图表留空。 [趋势计算](../backend/analysis.py)

基准为两期各 50 个 ASIN，每个 ASIN 每天一条记录，每隔 30 天设置一天零会话。`python checks/bench.py` 可复现。

| 每期天数 | 每期行数 | 旧实现 | 一次聚合 |
|---|---:|---:|---:|
| 91 | 4,550 | 178.1 毫秒 | 2.2 毫秒 |
| 365 | 18,250 | 2,869.1 毫秒 | 9.8 毫秒 |

输出等价由 `test_single_pass_series_matches_the_reference_scan` 保证：该测试保留旧的逐日重扫实现作为参照，对含零会话日、缺失实体和不等长日序列的输入断言两者完全一致。现有销售与库存示例的两期趋势仍由 API 测试覆盖。

### 9.2 明细按需加载、搜索和筛选 ✅ 已完成

旧实现把全部实体放进看板详情。两期各 10,000 条商品周报、两期 ASIN 互不重叠时，看板详情序列化为 18.6 MB。 [分析视图](../backend/analysis.py) · [明细表](../frontend/src/EntityTable.tsx)

现在看板详情只带首屏需要的切片：`analysis.summary` 含实体总数、下滑数量与合计、前 2 条下滑、变化最大的 8 条（条形图）以及前 5 条加其余合计（环形图）。明细由 `POST /api/dashboards/{id}/entities` 分页读取，支持搜索、筛选和排序。

| 请求 | 旧实现 | 现在 |
|---|---:|---:|
| 看板详情（含全部明细） | 18,594,007 字节 | 12,828 字节 |
| 明细首页 50 条 | — | 33,031 字节 |
| 搜索「商品 9999」 | — | 1,542 字节 |

`python checks/bench_entities.py` 可复现。明细接口的约束：

- 搜索匹配实体编号、商品名称和父 ASIN，大小写不敏感。
- 筛选支持全部、下滑、仅本期、仅对照期；排序支持本期值、变化量、变化率、名称和编号，可正序或倒序。
- 排序键以实体编号结尾，相同数值的行不会在翻页时互换位置；空值在两种方向下都排在最后，不会被当成 0。
- 筛选和分页只作用于明细。顶部合计、图表和归因摘要仍基于两期完整报表，因此 `summary` 里的下滑数量与合计覆盖全部实体，而不是当前页。
- 商品详情页改为按实体查询单条明细，不再依赖前端持有全量列表。

探索页切换指标时调用 `POST /api/dashboards/{id}/summary` 只取该指标的图表行，明细表同步以该指标为主列。 [联动入口](../backend/main.py) · [周期读取](../backend/storage.py)

联动仍会先生成两张完整看板再各自读取周期行。如果后续联动变慢，可按周期和指标增加查询；当前实现下联动只读取两期明细，未受影响。

### 9.3 CSV 导出 ✅ 已完成

`POST /api/dashboards/{id}/export` 导出当前筛选下的全部对比行，`GET /api/dashboards/{id}/joined/{other}/export` 导出联动明细。两个接口复用看板自身的计算路径，因此导出的数字与界面一致。 [导出模块](../backend/export.py)

导出口径：

- **覆盖筛选结果的所有页**。导出忽略 `limit` 与 `offset`，按当前搜索、筛选和排序导出全部命中行；界面上的「导出 CSV」按钮就位于同一组筛选控件旁。
- **每行自带两期上下文**。对比导出包含两期起止日期、来源文件名、周期覆盖，以及每个指标的对照期值、本期值和变化量；库存模板额外带两期的快照日期。
- **金额用不带货币符号的十进制**，如 `1395.00`；比率写成百分比，如 `6.21%`。这样表格可以直接求和与排序。
- **缺值是空单元格，真实零值保留 `0`**。零会话的转化率导出为空，而确实没有销量的商品导出 `0.00`。
- **文本列防公式注入**。以 `=`、`+`、`-`、`@`、制表符或回车开头的标题与活动名会加一个前导单引号，表格显示不变但不会被当作公式执行。商品标题来自上传的 CSV，属于不可信输入。
- **文件名带中文**。响应同时给出 ASCII 回退名和 `filename*=UTF-8''` 的 RFC 5987 编码名，浏览器据此显示中文文件名。
- 文件带 UTF-8 BOM，Excel 直接打开中文不乱码；行尾为 CRLF。

验收由 `test_export.py` 覆盖：导出行数与筛选结果一致、金额与看板口径一致、空值与零值区分、公式前缀被中和、联动导出覆盖全部 21 个匹配点。浏览器回归会真实下载一次并校验行数与关键数值。

### 9.4 报表库与上期复用 ✅ 已完成（多期趋势未做）

单期报表现在可以独立保存为**批次**，对比看板引用两个批次，因此新的一周只需上传当期文件，对照期直接从报表库选取。 [批次读写](../backend/storage.py) · [报表库界面](../frontend/src/BatchLibrary.tsx)

- **批次表**。`batches` 记录模板、站点、币种、起止日期、来源文件名、行数和内容指纹，`batch_entities`／`batch_metrics` 存规范化行。看板新增 `current_batch`／`previous_batch` 记录来源，旧库通过 `_ensure_batch_columns` 补列，已有看板不受影响。
- **内容指纹去重**。指纹对解析后的行（实体、日期、标题、父 ASIN、各指标值）排序后取 SHA-256，因此重新导出、换列序或换引号风格都会命中同一批次，而更正过数值的重报会成为新批次，不会重复累计。
- **复用不改写历史**。由批次生成看板时把行复制进看板自己的表，批次之后被删除或更正也不影响已生成的看板。同一批次可以支撑任意多个看板。
- **兼容性在生成前校验**。模板、站点、币种、两期重叠与等长逐项检查，错误信息同时给出两侧取值，例如「两期日期重叠（对照期结束于 2026-11-29，本期始于 2026-11-23）」。
- **警告口径一致**。批次复用与直接导入共用 `comparison_warnings`，因此「仅本期出现 N 个子 ASIN」与零分母提示完全相同。
- **界面**。新增「报表库」页，按模板分组列出已存批次，选定本期与对照期后生成看板；导入预览页提供「存入报表库」。

验收由 `test_batches.py` 覆盖：同一批次支撑两个看板且数值一致、重复导入复用批次、模板与日期不匹配被拒、警告与直接导入相同、重启后仍可用。浏览器回归会真实走一遍「存入两期 → 报表库生成看板 → 核对合计」。

**未完成**：4 周或 12 周多期趋势。批次模型已经能按 `start_date` 排序取连续周期，但趋势图、按周期切换的对比基期和对应接口都还没有实现，属于下一阶段工作。

### 9.5 商品级广告联动 ✅ 已完成

新增 `amazon-ads-product-v1`「亚马逊美国站广告商品日报」模板，以 Amazon Ads 的 Advertised product 报表为输入，按 **ASIN 与日期** 汇总广告花费、广告销售额、点击、曝光和订单件数，并提供 ACOS、点击率、点击转化率三个派生比率。 [模板定义](../backend/reports.py) · [样例数据](../samples/amazon-ads-product-current.csv)

**同一 ASIN 同日多行**。商品广告报表每个广告组一行，同一 ASIN 在同一天会重复出现。模板声明 `rollup_field` 后，解析阶段不再把重复的实体／日期当作错误，而是在解析完成、金额已转成整数之后按 `(实体, 日期)` 合并：可加指标相加，文本列取首次出现的值。比率由合并后的分子分母计算，不是逐行比率的平均值。没有声明 `rollup_field` 的模板仍然拒绝重复行，原有校验没有放松。

**联动**。站点与币种一致时，广告看板可与每日销售、每日库存看板按 ASIN 与日期联动，形成「广告花费 × 销售额」与「广告花费 × 可售库存」两种双轴视图，也可与 CSV 导出配合做三期核对。示例数据三个 ASIN 各 7 天，两种联动都是 21 个匹配点。

**口径标注**。广告销售额是**归因销售**：按广告点击日期统计，且可能包含其他 ASIN 的成交，与商品报表的销售额口径不同。指标定义在界面的口径说明中展示，导出文件也保留原始数值不做换算。 [Amazon Ads 商品报表](https://advertising.amazon.com/help/GYNVHW8R4QPYUS9H) · [归因口径](https://advertising.amazon.com/help/GX7KDKHMWQYMJ385)

验收由 `test_ads_product.py` 覆盖：广告组行合并成每 ASIN 每天一行、可加指标等于各行之和、ACOS 由汇总值导出、无 `rollup_field` 的模板仍拒绝重复行、与销售和库存两种联动各有 21 个匹配点、导出包含广告指标。浏览器回归会真实导入该模板并保存看板。

## 10. Review 关注点

建议重点检查：

- `reports.py` 的 `_parse_period`：校验分支较多，注意 `MAX_ERRORS` 截断后的行为。
- `analysis.py` 的 `_aggregate`/`_total` 将按日行折成整期值。新增按日模板时，确认 `aggregation` 与报表口径一致。
- `storage.py` 的 `_prepare`：迁移顺序与幂等性，重复打开是否稳定。
- `analysis.py` 的 `_diagnostics`：阈值比较用 `Fraction`，注意 `None` 分支。
- `main.py` 的 `joined_view`：粒度检查在前后两侧都做，错误信息需要能定位是哪一侧。
- `Charts.tsx`：`useMemo` 依赖数组是否完整，遗漏会导致图表不刷新。
- `reports.py` 的 `_merge_rows`：只有声明 `rollup_field` 的模板才合并重复的实体／日期。改动合并时机时要确认金额已解析成整数，否则会变成字符串拼接。
- `analysis.py` 的 `query_entities`：排序键以实体编号结尾，空值排在最后。新增排序字段时保持这两点，否则翻页会出现重复或漏项。
- `storage.py` 的 `save_batch`／`save_from_batches`：批次按内容指纹去重，看板则复制行。修改其中一侧时确认另一侧的历史数据仍然可读。
- `export.py` 的 `safe_text`：导出的文本列来自上传文件，新增文本列时要经过它。
