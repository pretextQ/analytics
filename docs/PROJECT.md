# 览数 · 项目文档

面向代码审查和维护。操作步骤见 [README](../README.md)。

## 1. 目标与边界

览数对比亚马逊美国站和独立站的运营报表。在支持归因的模板中，它标出指标下滑的实体，并给出**可观察的现象**与**待核查的原因**。

本地单人使用，分析数据保存在本机 DuckDB。六个内置模板均使用美国站和美元，分为「亚马逊美国站」的五个模板和「独立站与自营渠道」的 SKU 销售日报。模板各自声明站点、币种和规则版本。

## 2. 分层架构

```text
React / ECharts ── HTTP ── FastAPI
                             ├─ reports.py  ── CSV → Period / Report
                             ├─ analysis.py ── Report → 看板、明细、趋势
                             ├─ storage.py  ── Report / Period ↔ DuckDB
                             └─ export.py   ── 对比、联动明细 → CSV
```

| 文件 | 职责 |
|---|---|
| `models.py` | 领域对象、指标规格与金额舍入 |
| `reports.py` | 注册模板，解析和校验单期或两期 CSV，从字段映射识别独立站销售口径 |
| `analysis.py` | 汇总指标、对齐两期、计算变化与归因、选择连续批次、连接每日数据 |
| `storage.py` | 持久化、迁移、批次去重、看板关联和按实体读取。读取看板时使用当前模板重新计算视图 |
| `main.py` | 路由、接口参数与错误格式、预览缓存和明细缓存 |
| `export.py` | 按指标规格写 CSV，保留来源和缺值，处理有公式前缀的文本 |

## 3. 核心设计决策

### 3.1 模板声明报表口径

早期版本把 `sales_cents`/`units`/`sessions` 硬编码在模型、分析、存储和界面四处。加第二个报表模板时这个设计直接失效。

现在模板声明 `metrics` 与 `ratios`，解析、计算和视图据此处理字段：

```python
metrics=(MetricSpec("sales_cents", "销售额", "money"), ...),
ratios=(RatioSpec("conversion", "单位会话销量比", "units", "sessions"), ...),
```

`MetricSpec.parse` 按 `kind` 分派解析器，`RatioSpec.compute` 用声明的分子和分母计算。看板的主指标来自 `diagnostics.primary`，无归因配置时取首个原始指标。图表、摘要和明细首列沿用同一看板主指标。

派生指标的展示和变化口径由 `RatioSpec.kind` 决定。

| kind | 含义 | 渲染 | 变化的口径 |
|---|---|---|---|
| `ratio`（默认） | 比率，如点击率和 ACOS | 百分比 | 指标卡用百分点 |
| `mean` | 每单位均值，如客单价 | 按 `unit` 显示金额或数量 | 指标卡用相对百分比 |

客单价 `sales_cents ÷ orders` 的单位是美分／单。独立站样例的本期客单价为 `$29.15`，较对照期变化 `−2.58%`。探索页支持原始指标和每单位均值，构成图只用于原始指标。均值切换为条形图后，所选指标可随看板配置保存。

`diagnostics.conversion` 要求引用 `ratio`。启用归因的模板用导入数据描述主指标变化，并按模板指定的流量、转化率和每单位金额列出观察与待核查项。

模板用 `aggregation` 声明整期口径。销售、流量等指标用 `sum` 累加每天的记录，库存用 `last` 取各实体在周期内最后一次有记录的快照并汇总。库存明细保留快照日期，预览和看板提示有多少实体使用了早于期末的快照。按日序列独立汇总当天有记录的行，所以期末库存合计可能与最后一天的图点不同。

### 3.2 金额用整数分

`_money()` 把 `$1,234.56` 解析为 `123456`。导入的金额用整数美分保存并累加，避免浮点累加误差。

派生指标以 `Fraction` 计算。整期均值先保留到分子单位的百分之一，输出 JSON 时变为数值。金额在界面和 CSV 中舍入到整美分，半美分向远离零的方向取整。变化率以舍入显示前的指标值为基础。

### 3.3 指标长表存储

`report_metrics(dashboard_id, period, entity, day, metric, value)` 而非固定列。新增指标不需要改表结构，这是 3.1 能成立的前提。

`day` 参与主键以支持日粒度。整期汇总的模板没有行级日期，写入哨兵日期 `0001-01-01`，读取时还原为 `None`，API 层永远看不到哨兵值。

### 3.4 缺值和真实零值

`RatioSpec.compute` 在分母为 0 时返回 `None`，JSON 中为 `null`，界面显示为 `—`。整期比率用合计分子和合计分母计算，零分母提醒按实体的整期口径计数。对比时缺席实体的原始指标按 0 参与汇总，与零基数比较的相对变化留空。

联动中只有一侧有记录的实体日期点保留另一侧的缺值，并单独计数。CSV 以空单元格表示缺值，真实零值按指标格式输出。

### 3.5 预览不落盘

`POST /api/preview` 和示例预览把 `Report` 放入进程内的 `PreviewCache`。有效期 1 小时，最多 8 条，满时先淘汰最早插入项。之后可从预览保存单期批次，或把整个预览保存为看板。两种保存会写入 DuckDB。

用户可以反复调整日期和文件。测试在未保存时断言数据目录仍未创建。

直接保存看板时以 `preview_id` 作为看板 ID，保存成功后清除对应的预览缓存。需要复用的批次应先从预览入库。重复提交已成功保存的 ID 返回已有看板，带新名称时应用改名。从两个批次生成看板时每次分配新的看板 ID。

单期导入通过 `POST /api/batches/import` 接收 multipart 字段 `file`、`start`、`end` 和 `template`。服务校验表头、行内容与日期，再把该期规范化数据存为批次。

### 3.6 模板自检

`parse_batch` 和 `parse_report` 在解析 CSV 前调用 `_check_template`。它检查指标对应输入列、派生指标及归因引用、指标与聚合类型，以及实体和日期等字段引用。

每份 CSV 上限为 12 MiB 和 20,000 个非空数据行。两期预览要求周期等长、对照期早于本期，按日明细的行日期须在所选周期内。独立站每份 CSV 需要选定一列成交金额。两期明确使用不同的净销售额、毛销售额口径时拒绝对比。「成交金额」「销售额」等通用列名仍可用于历史数据。

### 3.7 日粒度下的整期口径

按日模板提供各期的每日趋势和整期合计。

- 趋势先按日汇总各项原始指标，再计算该日的派生指标。
- 整期对比先按模板口径汇总实体的全部记录，再求各期总量和派生指标。按日实体使用最近一条非空标题和上级编号，本期缺失时可用对照期的数据。

早期实现使用 `{entity: row}` 存放按日行，同一实体只留下最后一天。如今回归测试把明细里各实体的原始指标逐项相加，对照整期合计，确保两条计算路径一致。

## 4. 数据模型

### 4.1 领域对象

```python
ProductRow(entity, title, parent_asin, metrics: Mapping[str,int], day: date | None)
Period(start, end, filename, rows: list[ProductRow])
Report(template, site, currency, is_demo, current, previous, fields, warnings)
```

`ProductRow.entity` 存放模板声明的键值，可以是子 ASIN、广告活动名或独立站 SKU。API 使用 `entity` 字段返回该值，界面从 `template.entity.label` 读取显示名。

`day` 为 `None` 表示整期汇总行。

### 4.2 存储表

| 表 | 主键 | 说明 |
|---|---|---|
| `dashboards` | `id` | 看板元数据、两期字段映射、警告、配置和可选的批次来源 |
| `report_entities` | `(dashboard_id, period, entity, day)` | 实体与其标题/上级 |
| `report_metrics` | `(dashboard_id, period, entity, day, metric)` | 指标值 |
| `dashboard_links` | `id` | 看板关联。存储保留首次建立时的方向，反向请求复用同一条记录 |
| `batches` | `id` | 单期报表元数据、字段映射及唯一内容指纹 |
| `batch_entities` | `(batch_id, entity, day)` | 单期报表的实体、名称和上级编号 |
| `batch_metrics` | `(batch_id, entity, day, metric)` | 单期报表的指标值 |

`config` 是 JSON 列，保存 `explore_metric`、`explore_chart`、`rules_version` 及由模板派生的指标元数据。

Windows 默认使用 `%LOCALAPPDATA%\Lanshu\lanshu.duckdb`。`LANSHU_DATA_DIR` 可指定数据目录，适合让浏览器验证和截图使用各自的临时库。

### 4.3 迁移

`_prepare()` 在每次连接后按固定顺序执行：

1. `_ensure_day_column` —— 为缺少 `day` 列的旧表重建表结构（DuckDB 不支持给主键加列）
2. 执行 `SCHEMA` —— 创建缺失的表
3. `_ensure_batch_columns` —— 给旧看板补充批次来源列
4. `_migrate_legacy` —— 把更早的 `report_rows` 宽表折叠进长表并删除

`_migrate_legacy` 依赖长表已就绪。迁移测试覆盖宽表升级，以及从遗留的 `_preday` 备份恢复两张日粒度表。

配置中的陈旧键（旧版硬编码的 `metric_definitions` 等）在 `_merge_config` 中丢弃，改由当前模板重新生成。

## 5. API

错误响应通过 `detail.message` 描述失败。校验问题通过 `detail.errors` 提供周期、行号、字段及原因。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/templates` | 已注册模板及其指标、字段 |
| POST | `/api/preview` | 上传两份 CSV 解析预览，不落盘 |
| POST | `/api/preview/demo` | 载入指定模板的示例数据 |
| GET | `/api/batches` | 报表库批次列表 |
| GET | `/api/batches/{id}` | 单期批次元数据 |
| POST | `/api/batches` | 从预览存入一期报表 |
| POST | `/api/batches/import` | 上传一份 CSV 并存入报表库 |
| POST | `/api/batches/trend` | 查询连续 4 期或 12 期趋势 |
| GET | `/api/dashboards` | 看板列表 |
| GET | `/api/dashboards/{id}` | 看板详情 |
| POST | `/api/dashboards` | 保存预览为看板 |
| POST | `/api/dashboards/from-batches` | 选择两个已存批次生成看板 |
| POST | `/api/dashboards/{id}/summary` | 获取指定指标的图表摘要 |
| POST | `/api/dashboards/{id}/entities` | 分页、筛选和排序对比明细 |
| GET | `/api/dashboards/{id}/entity?entity=…` | 查询单个实体的对比明细 |
| POST | `/api/dashboards/{id}/export` | 导出筛选后的所有对比明细 |
| PATCH | `/api/dashboards/{id}` | 修改名称或图表配置 |
| PATCH | `/api/dashboards/{id}/config` | 改图表配置 |
| GET/POST | `/api/dashboards/{id}/links` | 列出/建立关联 |
| DELETE | `/api/links/{link_id}` | 解除关联 |
| GET | `/api/dashboards/{id}/joined/{other}` | 按日连接两份明细 |
| GET | `/api/dashboards/{id}/joined/{other}/export` | 导出两张看板的按日联动明细 |

`422` 表示输入校验失败或报表彼此不兼容，`404` 表示所需对象不存在或预览已过期。本地数据访问失败时返回 `500`。

## 6. 前端结构

```
App.tsx          路由（#/page/id/entity）、看板加载、配置与关联的状态编排
api.ts           全部类型定义 + fetch 封装 + ApiError
format.ts        金额/百分比/计数格式化，按 MetricSpec.kind 分派
ImportFlow.tsx   模板选择、两期预览和单期入库
BatchLibrary.tsx 批次复用、来源分组和多期趋势
EntityTable.tsx  明细分页、筛选和对比导出
ReportViews.tsx  Overview / ProductDetail / Explore / Linked 四个视图
Charts.tsx       ECharts 封装：Change/Composition/Compare/Trend/DualAxis
```

路由使用 URL hash。`App` 管理当前看板和全局操作，各视图按需加载明细、摘要或批次数据。

图表 option 用 `useMemo` 按数据与规格缓存，避免父组件重渲染触发 `setOption(..., true)` 全量替换。

图表容器使用 `role="img"` 和 `aria-label` 提供无障碍信息。ECharts 可能更新 `aria-label`，浏览器检查通过 `data-chart-label` 定位图表。

## 7. 测试策略

| 文件 | 覆盖 |
|---|---|
| `test_reports.py` | 编码、引号与表头映射、金额与日期解析、独立站净额和毛额校验、零分母提示 |
| `test_analysis.py` | 对齐、加权转化率、归因阈值与数值句式、站点分隔的关联键、第二模板通用性、模板自检 |
| `test_api.py` | API、预览与持久化、保存重试与改名、旧库迁移和恢复、精确实体读取、库存快照与联动校验 |
| `test_ads_product.py`、`test_entities.py`、`test_export.py` | 商品广告合并、明细查询和导出 |
| `test_batches.py`、`test_trend.py` | 单期入库、批次复用和多期趋势 |
| `checks/verify_trend.py` | 从原始 CSV 独立复算趋势数值并检查模板隔离 |
| `checks/browser.mjs` | 真实 Chromium 走完整用户流程，含重启后恢复 |

测试使用仓库示例和边界用例生成的 CSV。Windows CI 使用 Python 3.11、Node.js 22 和 Playwright Chromium，运行 Python 源码检查、单测、趋势复核、前端依赖审计、类型检查、构建和浏览器回归。 [Windows CI](../.github/workflows/windows.yml)

### README 截图

按 README 配置 Python、Playwright 和 Chromium 后，在仓库根目录运行 `node checks/shots.mjs`。脚本启动本地 FastAPI 和 Vite，使用独立临时数据库和仓库合成样例，默认把六张图写入 `docs/images/`。 [脚本](../checks/shots.mjs) · [运行环境](../README.md)

| 截图 | 界面 |
|---|---|
| [dashboard.jpg](images/dashboard.jpg) | 亚马逊商品周报的两期看板 |
| [detail.jpg](images/detail.jpg) | 单个子 ASIN 的变化和归因 |
| [linked.jpg](images/linked.jpg) | 每日销售与库存的联动折线和明细 |
| [storefront.jpg](images/storefront.jpg) | 独立站 SKU 销售日报 |
| [library.jpg](images/library.jpg) | 按来源分组的亚马逊和独立站报表批次 |
| [trend.jpg](images/trend.jpg) | 亚马逊商品周报近四期销售额，以最早一期为比较基期 |

## 8. 设计边界与已解决债务

### 使用范围

- 单机、单人、单文件 DuckDB。一个 `DashboardStore` 实例用进程内锁串行访问数据库。
- 模板固定声明站点、币种及可识别的列值，内置模板统一为 US/USD。
- 归因规则输出可观察的指标变化和待核查项。

**仍存在的实现取舍**

- 趋势折线图从两期各自的开始日期按自然日对齐，横轴显示本期日期，缺失点留空。这是为了让两周趋势在相同宽度内可比，代价是无法按绝对日期读图。
- `parent_asin` 保留 Amazon 源列的命名。没有该列的模板在 API 中返回 `null`，界面据此省略上级行。

**已解决的早期债务**

- **保存幂等且可改名**。`test_repeated_save_applies_the_new_name` 验证重复保存返回同一个看板并应用新名称。
- **归因首句由数据驱动**。首个观察句不再使用固定句式，而是渲染两期的实际值与变化率，例如「本期销售额为 $1,395.00，上期为 $1,869.30，下降 25.37%。」。上升时同一句式陈述「持平或上升」，不会把上升描述成下滑。句式由 `diagnostics.primary` 决定，指标按 `MetricSpec.kind` 格式化。
- **关联范围一致**。两侧都须为按日报表，并具有相同的站点、币种和实体编号类型。兼容的看板以 `(站点, 实体, 日期)` 匹配，站点、币种或编号类型冲突时返回 422。
- **关联指标由模板声明**。指标对来自 `link_metric`，不再硬编码 `available`。
- **归因文案按模板泛化**。由 `diagnostics` 与模板标签驱动，四个模板共用同一套规则。
- **实体命名统一**。`ProductRow` 与 API 的 `asin` 键已重命名为 `entity`，与实体语义一致。

## 9. 已实现的功能与性能改进

性能基准使用合成数据。旧实现的结果来自历史记录，当前实现可用仓库检查脚本测量。

### 9.1 按日期一次聚合

旧实现为每个日期和指标反复扫描两期明细，是日期数乘以指标数的重复遍历。现在 `_period_series` 每期只遍历一次，先按日期累加原始指标，再用当日汇总的分子和分母计算派生比率。日期按升序输出，零分母保留空值，缺报日继续由图表留空。 [趋势计算](../backend/analysis.py)

基准为两期各 50 个 ASIN，每个 ASIN 每天一条记录，每隔 30 天设置一天零会话。`python checks/bench.py` 可用相同输入测量当前代码。

| 每期天数 | 每期行数 | 旧实现 | 一次聚合 |
|---|---:|---:|---:|
| 91 | 4,550 | 178.1 毫秒 | 2.2 毫秒 |
| 365 | 18,250 | 2,869.1 毫秒 | 9.8 毫秒 |

输出等价由 `test_single_pass_series_matches_the_reference_scan` 保证：该测试保留旧的逐日重扫实现作为参照，对含零会话日、缺失实体和不等长日序列的输入断言两者完全一致。现有销售与库存示例的两期趋势仍由 API 测试覆盖。

### 9.2 明细按需加载、搜索和筛选

旧实现把全部实体放进看板详情。两期各 10,000 条商品周报、两期 ASIN 互不重叠时，看板详情序列化为 18.6 MB。 [分析视图](../backend/analysis.py) · [明细表](../frontend/src/EntityTable.tsx)

现在看板详情只带首屏需要的切片：`analysis.summary` 含实体总数、下滑数量与合计、前 2 条下滑、变化最大的 8 条（条形图）以及前 5 条加其余合计（环形图）。明细由 `POST /api/dashboards/{id}/entities` 分页读取，支持搜索、筛选和排序。

| 请求 | 旧实现 | 当前实测 |
|---|---:|---:|
| 看板详情 | 18,594,007 字节 | 12,960 字节 |
| 明细首页 50 条 | — | 33,031 字节 |
| 搜索「商品 9999」 | — | 1,542 字节 |

当前响应体大小来自 2026 年 12 月 3 日运行的 `python checks/bench_entities.py`。

- 搜索匹配实体编号、商品名称和父 ASIN，大小写不敏感。
- 筛选支持全部、下滑、仅本期、仅对照期；排序支持本期值、变化量、变化率、名称和编号，可正序或倒序。
- 排序键以实体编号结尾，相同数值的行不会在翻页时互换位置；空值在两种方向下都排在最后，不会被当成 0。
- 筛选和分页只作用于明细。顶部合计、图表和归因摘要仍基于两期完整报表，因此 `summary` 里的下滑数量与合计覆盖全部实体，而不是当前页。
- 商品详情页改为按实体查询单条明细，不再依赖前端持有全量列表。

探索页切换指标时调用 `POST /api/dashboards/{id}/summary` 取该指标的图表摘要，明细表同步以该指标为主列。摘要和明细分页复用最近一次读取的已保存看板明细。 [接口实现](../backend/main.py)

联动先读取两张看板来校验粒度、站点、币种和实体编号类型，再取两张看板各自的本期行参与匹配。底层 `period_rows` 载入整张看板后选出指定周期。 [联动入口](../backend/main.py) · [周期读取](../backend/storage.py)

### 9.3 CSV 导出

`POST /api/dashboards/{id}/export` 导出当前筛选下的全部对比行，`GET /api/dashboards/{id}/joined/{other}/export` 导出联动明细。两个接口复用看板自身的计算路径，因此导出的数字与界面一致。 [导出模块](../backend/export.py)

导出口径：

- **覆盖筛选结果的所有页**。导出忽略 `limit` 与 `offset`，按当前搜索、筛选和排序导出全部命中行；界面上的「导出 CSV」按钮就位于同一组筛选控件旁。
- **每行自带上下文**。对比导出包含两期起止日期、来源文件、周期覆盖及各指标的对照期值、本期值和变化量。库存模板额外带两期快照日期。联动导出带左右看板各自的本期起止日期和来源文件。
- **金额用不带货币符号的十进制**，如 `1395.00`；比率写成百分比，如 `6.21%`。这样表格可以直接求和与排序。
- **缺值是空单元格，真实零值按单位输出**。零会话的转化率导出为空，销售额和销量为零时分别导出 `0.00` 和 `0`。
- **文本列防公式注入**。以 `=`、`+`、`-`、`@`、制表符或回车开头的标题与活动名会加一个前导单引号，表格显示不变但不会被当作公式执行。商品标题来自上传的 CSV，属于不可信输入。
- **文件名带中文**。响应同时给出 ASCII 回退名和 `filename*=UTF-8''` 的 RFC 5987 编码名，浏览器据此显示中文文件名。
- 文件带 UTF-8 BOM，Excel 直接打开中文不乱码；行尾为 CRLF。

验收由 `test_export.py` 覆盖：导出行数与筛选结果一致、金额与看板口径一致、空值与零值区分、公式前缀被中和、联动导出覆盖全部 21 个匹配点。浏览器回归会真实下载一次并校验行数与关键数值。

### 9.4 报表库、上期复用与多期趋势

单期报表现在可以独立保存为**批次**，对比看板引用两个批次，因此新的一周只需上传当期文件，对照期直接从报表库选取。 [批次读写](../backend/storage.py) · [报表库界面](../frontend/src/BatchLibrary.tsx)

- **批次表**。`batches` 记录模板、站点、币种、起止日期、来源文件名、行数和内容指纹，`batch_entities`／`batch_metrics` 存规范化行。看板新增 `current_batch`／`previous_batch` 记录来源，旧库通过 `_ensure_batch_columns` 补列，已有看板不受影响。
- **内容指纹去重**。SHA-256 指纹包含模板、站点、币种、日期范围、已明确的独立站销售口径及按实体和日期排序后的规范化行。只改列序或引号风格会复用同一批次，指标值或明确的销售口径发生变化会产生新批次。遇到旧指纹时会复核规范化内容。
- **看板保留导入时的行**。从批次生成看板时会保存来源 ID 并复制明细。后续上传更正版本可生成新的看板，已有看板继续使用创建时的行。同一批次可供多个看板复用。
- **兼容性在生成前校验**。批次对比检查模板、站点、币种、周期长度和先后顺序。独立站对比和多期趋势要求明确声明的销售口径一致。
- **警告口径一致**。批次复用与直接导入共用 `comparison_warnings`，因此「仅本期出现 N 个子 ASIN」与零分母提示完全相同。
- **界面**。「报表库」按来源和模板列出批次，选定本期和对照期后生成看板。导入页可直接上传一期，也可在两期预览后保存其中一期。

- **多期趋势**。`POST /api/batches/trend` 从一个结束周期向前取 4 期或 12 期**连续**报表，逐期给出总量、环比与对比最早一期的变化。趋势只读批次表，不需要先建看板。

`samples/` 中的 `amazon-week-2026-*.csv` 是连续六周的示例周报，由 `checks/make_weeks.py` 生成，用于演示与截图。

`test_batches.py` 验证批次去重、兼容性、警告和持久化。`test_trend.py` 验证连续选择、缺期与长度变化截断、两种对比基期，以及趋势和看板同口径。浏览器回归验证单期入库后复用已存对照期并核对看板与趋势。

#### 多期趋势的取舍

- **只在连续周期上画线**。从结束周期向前走，遇到日期不连续或周期长度变化就停下，并把原因写在返回的 `notes` 里。跨过缺期连起来会让人以为中间没有中断，而实际那一周的下降可能只是没上传报表。
- **周期不足时降级而不是报错**。请求 12 期但库里只有 6 期时，返回 6 个点并说明「只有 6 个连续周期」，因为部分趋势仍然有信息量；只有结束周期本身不存在时才返回 404。
- **两种对比基期**。`previous` 比较相邻周期，`first` 比较最早一期。接口返回两列变化，前端切换基期时更新图表提示和表格强调列。最早一期的指标缺值时，所有与它比较的变化留空。
- **趋势值与看板合计同源**。趋势点走 `period_totals`，与两期看板共用 `_total` 和 `_row_metrics`，所以同一周期在趋势里和在看板里是同一个数字；`test_totals_match_the_two_period_dashboard_numbers` 守住这一点。
- **只比同一模板、站点与币种的批次**。其他模板的批次不会混进候选集，避免把广告花费和销售额放在同一条线上。
- **同一历史周期只显示一个批次**。所选批次作为终点，之前的周期采用最近保存的同长度版本。
- **比率序列化成数字**。比率内部是 `Fraction`，`period_totals` 与 `_comparison` 一样在返回前转成 `float`。这条曾经漏掉，接口返回 `"2/49"` 字符串而看板返回数字，由 `test_ratios_are_floats_like_the_dashboard` 守住。

数值复核不依赖项目自身的聚合代码：`checks/verify_trend.py` 用标准库直接累加 CSV，再逐项比对每期合计、环比、基期变化、极值、比率和截断行为，覆盖 14 个连续周、缺期、长度变化、周期不足与其他模板混入。

### 9.5 商品级广告联动

新增 `amazon-ads-product-v1`「亚马逊美国站广告商品日报」模板，以 Amazon Ads 的 Advertised product 报表为输入，按 **ASIN 与日期** 汇总广告花费、广告销售额、点击、曝光和订单件数，并提供 ACOS、点击率、点击转化率三个派生比率。 [模板定义](../backend/reports.py) · [样例数据](../samples/amazon-ads-product-current.csv)

**同一 ASIN 同日多行**。商品广告报表每个广告组一行，同一 ASIN 在同一天会重复出现。模板声明 `rollup_field` 后，解析阶段不再把重复的实体／日期当作错误，而是在解析完成、金额已转成整数之后按 `(实体, 日期)` 合并：可加指标相加，文本列取首次出现的值。比率由合并后的分子分母计算，不是逐行比率的平均值。没有声明 `rollup_field` 的模板仍然拒绝重复行，原有校验没有放松。

**联动**。站点和币种一致时，商品广告看板可与每日销售、每日库存看板按子 ASIN 和日期联动，形成「广告花费 × 销售额」和「广告花费 × 可售库存」两种双轴视图。样例有三个子 ASIN，各有 7 日数据，两种联动都是 21 个匹配点。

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
