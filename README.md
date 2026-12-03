# 览数 · 运营报表分析

览数是一款在 Windows 上运行的本地报表分析工具。导入亚马逊美国站或独立站的 CSV，可以对比两期指标、追踪连续周期走势，以及把同一商品的每日销售、库存或广告数据放在一张图里。看板和报表库保存在本机 DuckDB。

[本地打开](#本地打开) · [导入与复用](#导入与复用) · [报表模板](#报表模板) · [多期趋势](#多期趋势) · [按日联动与 CSV 导出](#按日联动与-csv-导出) · [构建与验证](#构建与验证) · [项目文档](docs/PROJECT.md)

## 本地打开

准备 64 位 Python 3.11、Node.js 22 和启用 JavaScript 的浏览器。首次使用时克隆仓库，已有本地副本可直接进入仓库根目录。

```powershell
git clone https://github.com/pretextQ/analytics.git
Set-Location analytics
```

在第一个 PowerShell 窗口安装依赖并启动后端。首次创建虚拟环境时，如果 `py` 启动器找不到 Python 3.11，可用对应的 `python.exe -m venv .venv`。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

在第二个 PowerShell 窗口进入仓库根目录，安装前端依赖并启动 Vite。

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

应用在本机 `5173` 端口打开。Vite 将 `/api` 转发到后端的 `8000` 端口。如果页面无法读取报表，可先打开后端健康检查，确认返回 `{"status":"ok"}`。在对应 PowerShell 窗口按 `Ctrl+C` 停止服务。 [打开览数](http://127.0.0.1:5173) · [后端健康检查](http://127.0.0.1:8000/api/health)

首次使用时，在「导入 CSV」选择「亚马逊美国站商品周报」，点击「使用示例数据」，再点「保存并生成看板」。示例使用 2026 年 11 月 23–29 日作为本期，11 月 16–22 日作为对照期。

## 导入与复用

### 两期对比

1. 在「导入 CSV」选择「两期对比」和对应的报表模板，分别上传对照期和本期的 CSV，填写各期起止日期。
2. 点击「预览报表」，核对来源文件、日期和识别到的字段。展开「两期数据预览」查看汇总值。如需下次复用某一期，展开「存入报表库（可选）」，点击「存入本期报表」或「存入对照期报表」。
3. 填写看板名称或使用默认名称，点击「保存并生成看板」。保存看板会清除这份预览，因此请先存好需要复用的报表。预览最多保留 1 小时，后端重启后需重新预览。

### 单期入库

1. 在「导入 CSV」切换到「单期入库」，选择模板，上传一份 CSV，填写该期起止日期。
2. 点击「导入并存入报表库」，再点「前往报表库」。新批次会预选为「本期报表」。也可稍后在报表库手动选择本期。
3. 在「用两份报表生成看板」选择已入库的「对照期报表」，再点「生成看板」。报表须使用同一模板、站点和币种。两期长度相同，起止日均计入周期。对照期须在本期开始前结束，可以与本期相隔。

同一批次可用于多个看板。同一模板、站点、币种和周期内，销售口径与规范化内容相同的重复导入会复用已有批次。更正数据会另存批次，历史看板仍使用保存时的数据副本。

![报表库按亚马逊美国站和独立站分组，选中 11 月 23–29 日和 11 月 16–22 日的商品周报](docs/images/library.jpg)

## 报表模板

六种内置模板按来源分组，每种提供本期和对照期的示例 CSV。 [示例文件](samples/)

| 来源 | 模板 | 分析对象 | 粒度 | 主要指标 |
|---|---|---|---|---|
| 亚马逊美国站 | 商品周报 | 子 ASIN | 整期 | 销售额、订购件数、访问会话、单位会话销量比 |
| 亚马逊美国站 | 广告活动周报 | 广告活动 | 整期 | 广告花费、归因销售额、点击、曝光、广告订单件数、ACOS、点击率、点击转化率 |
| 亚马逊美国站 | 每日明细 | 子 ASIN | 按日 | 销售额、订购件数、访问会话、单位会话销量比 |
| 亚马逊美国站 | 每日库存 | 子 ASIN | 按日 | 可售库存、在途库存 |
| 亚马逊美国站 | 广告商品日报 | 子 ASIN | 按日 | 广告花费、归因销售额、点击、曝光、广告订单件数、ACOS、点击率、点击转化率 |
| 独立站与自营渠道 | 独立站 SKU 销售日报 | SKU | 按日 | 成交金额、销量、订单数、客单价 |

### CSV 要求

- 内置模板使用美国站（US）和美元（USD）。请使用带表头、以逗号分隔的 CSV。每个文件最多 12 MiB 和 20,000 行数据，支持 UTF-8、带 BOM 的 UTF-16 和 Windows-1252。金额须为非负值，最多两位小数。使用千位逗号时，用双引号包住整个金额字段。
- 按日报表的明细日期须落在对应周期内，推荐使用 `YYYY-MM-DD`。整期报表每个实体一行，按日报表每个实体每天一行。广告商品日报允许同一子 ASIN 同日出现多次，应用会先汇总各广告组的指标。
- 商品周报需要 `(Child) ASIN`、`Sessions - Total`、`Units Ordered` 和 `Ordered Product Sales`。广告商品日报需要 `Date`、`Advertised ASIN`、`Impressions`、`Clicks`、`Spend`、`7 Day Total Sales` 和 `7 Day Total Units (#)`。模板也支持对应的中文列名。 [完整字段定义](backend/reports.py)
- 独立站 SKU 销售日报需要 SKU、日期、成交金额、销量和订单数。每份 CSV 只保留一列成交金额。同一两期对比或多期趋势只采用一种明确的销售口径。净额表头为 `Net Sales` 或 `净销售额`，毛额表头为 `Gross Sales` 或 `毛销售额`。使用 `成交金额` 等通用表头时，请按来源报表核对实际口径。

## 看板与导航

「分析看板」顶部可切换已保存的看板。修改名称后按回车，或点击其他区域保存。点击商品、SKU 或广告活动可打开两期明细，查看变化及来源文件。

明细可按编号、名称或报表中已有的父 ASIN 搜索，筛选下滑、仅本期或仅对照期，并按本期值、变化量、变化率、名称或编号排序。顶部合计和下滑分析基于完整报表。按日看板从两期各自的起始日期按天对齐，缺报日留空。

「数据探索」提供两期条形图及可加总指标的构成图，客单价可用条形图比较。图表配置随看板保存。

- **亚马逊商品周报**。示例销售额由 **$6,451.09** 降至 **$5,399.16**，下降 **16.31%**。订购件数由 **386** 降至 **323**，单位会话销量比由 **9.1%** 降至 **8.08%**。 [本期 CSV](samples/amazon-us-current.csv) · [对照期 CSV](samples/amazon-us-previous.csv)

![亚马逊美国站商品周报看板，显示两期指标、销售额变化及本期构成](docs/images/dashboard.jpg)

- **商品明细**。硅胶餐垫（`B0DEMO1003`）销售额减少 **$474.30**，是示例里降额最大的商品。访问会话从 **750** 增至 **805**，单位会话销量比从 **8.93%** 降至 **6.21%**。看板列出观察到的变化，并提示核查价格、促销、购物车占有率和详情页变化。

![硅胶餐垫详情，显示两期指标、来源文件及待核查因素](docs/images/detail.jpg)

- **独立站 SKU 销售日报**。示例成交金额由 **$39,320.55** 降至 **$33,322.50**，订单数由 **1,314** 降至 **1,143**，客单价由 **$29.92** 降至 **$29.15**。 [本期 CSV](samples/storefront-current.csv) · [对照期 CSV](samples/storefront-previous.csv)

![独立站 SKU 销售日报看板，显示 $29.15 客单价及两期成交金额的每日走势](docs/images/storefront.jpg)

## 多期趋势

在「报表库」的「多期趋势」选定「结束周期」和指标，选择「近 4 期」或「近 12 期」，再点「查看趋势」。趋势直接使用已入库报表。终点采用选中的批次，向前查找同模板、同站点、同币种的等长连续周期。历史周期有多个版本时，采用最近保存的版本。

画面会显示实际可用的连续周期数。遇到缺期或周期长度变化时会截断并提示。选择环比时对照上一个周期，选择「对比最早一期」时对照图中的第一个周期。切换基期会更新图表提示和表格重点列，两列变化都会保留。

下图选用连续周报样例中的 2026 年 11 月 2 日至 11 月 29 日四期，终点为 11 月 23–29 日，指标为销售额，基期为最早一期。销售额从 $7,020.35 变为 $5,399.16，较最早一期下降 23.09%。复现时按文件名中的周一日期导入单期，结束日为当周周日。 [11 月 2 日](samples/amazon-week-2026-11-02.csv) · [11 月 9 日](samples/amazon-week-2026-11-09.csv) · [11 月 16 日](samples/amazon-week-2026-11-16.csv) · [11 月 23 日](samples/amazon-week-2026-11-23.csv)

![连续四周的销售额折线图及趋势表，突出对比最早一期](docs/images/trend.jpg)

## 按日联动与 CSV 导出

分别保存两张按日看板，在其中一张的「关联其他看板」点击要关联的对象。两侧须使用同一站点、币种和实体编号类型，例如子 ASIN。联动按实体编号和实际日期匹配各看板的本期记录。只有一侧有记录时，另一侧的值留空。选定实体后可查看双轴折线、分页明细或解除关联。

- **销售与库存**。每日明细与每日库存示例有 **21 个匹配点**。防漏水杯（`B0DEMO1001`）在 11 月 23 日销售额为 **$194.37**，可售库存为 **820 件**。库存看板汇总各商品最近一次快照，本期共 **1,430 件**。 [每日销售](samples/amazon-daily-current.csv) · [每日库存](samples/amazon-inventory-current.csv)
- **广告与销售或库存**。广告商品日报可与每日明细、每日库存联动。示例广告花费为 **$227.43**，归因销售额为 **$5,628.29**，ACOS 为 **4.04%**。广告归因金额和商品销售金额采用不同统计口径。 [广告商品日报](samples/amazon-ads-product-current.csv)

![每日库存和每日销售联动，显示防漏水杯的双轴折线及本期逐日明细](docs/images/linked.jpg)

对比明细中的「导出 CSV」会导出筛选结果的所有页，包含两期日期、来源文件和指标。「导出联动明细 CSV」包含所有实体的逐日记录，以及左右看板各自的本期起止日期和来源文件。两类导出均使用带 BOM 的 UTF-8。金额用无币种符号的十进制表示，缺值为空，真实零值保留为数字。

## 数据与隐私

CSV 由本机服务处理。保存后，DuckDB 记录规范化数据、日期、来源文件名、字段映射和看板配置。Windows 默认数据库路径为 `%LOCALAPPDATA%\Lanshu\lanshu.duckdb`。示例 CSV 和截图均使用模拟数据。

启动后端前可设置 `LANSHU_DATA_DIR` 使用其他数据目录。备份时先停止后端，再复制数据库文件。恢复时在后端停止期间将备份放回数据目录，然后使用同一目录启动。

金额以整数美分保存。汇总比率和客单价用汇总分子除以汇总分母，分母为零时显示空值。库存取各实体在周期内最近一次快照，快照早于期末时会有提示。

## 构建与验证

依赖已安装后，在仓库根目录执行以下命令。Windows CI 在推送和手动触发时运行 Python 静态检查、后端单测、独立趋势数值复核、前端依赖审计、类型检查、生产构建和 Chromium 回归。 [Windows CI 工作流](.github/workflows/windows.yml)

```powershell
.\.venv\Scripts\python.exe checks\lint.py
.\.venv\Scripts\python.exe -m unittest discover -s backend\tests -v
.\.venv\Scripts\python.exe checks\verify_trend.py
npm.cmd --prefix .\frontend audit --audit-level=high
npm.cmd --prefix .\frontend run typecheck
npm.cmd --prefix .\frontend run build
```

独立趋势脚本用标准库直接累加 CSV，复核每期合计、环比、基期变化、极值和模板隔离。构建输出位于 `frontend/dist/`。保持后端运行后，可用 `npm.cmd --prefix .\frontend run preview` 查看构建结果。 [本地构建预览](http://127.0.0.1:4173)

### 浏览器回归与截图

浏览器回归使用临时数据库，覆盖导入、单期入库与复用、趋势切换、明细、探索、联动导出和重启恢复。运行前留出 `8000` 和 `5173` 端口，或设置 `LANSHU_API_PORT` 和 `LANSHU_WEB_PORT` 使用空闲端口。

```powershell
$browserTools = Join-Path (Get-Location) '.verify-browser'
npm.cmd install --prefix $browserTools --no-package-lock --no-audit --no-fund playwright@1.59.1
$env:LANSHU_PLAYWRIGHT_MODULE = Join-Path $browserTools 'node_modules/playwright'
$env:LANSHU_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
node (Join-Path $env:LANSHU_PLAYWRIGHT_MODULE 'cli.js') install chromium
node checks/browser.mjs
```

如使用已安装的 Chromium，可将 `LANSHU_CHROME` 设为浏览器的可执行文件路径。 [浏览器回归](checks/browser.mjs)

沿用上面的 Playwright 和 Python 环境变量，运行以下命令可用仓库样例重建 `docs/images/` 下的六张截图。截图使用临时数据库，运行前留出 `8211` 和 `5211` 端口。 [截图脚本](checks/shots.mjs)

```powershell
node checks/shots.mjs
```

### 维护入口

- `backend/` 包含 FastAPI、pandas 报表解析、分析、DuckDB 持久化和测试。`frontend/` 使用 React、TypeScript、Vite 和 Apache ECharts。
- 扩展模板时，在 `TEMPLATES` 注册 `ReportTemplate`，配置字段别名、指标和实体键。按日报表还需配置日期字段及汇总方式。用 `ReportTemplate.demo` 依次登记本期与对照期样例。 [模板定义](backend/reports.py) · [架构、API 和数据模型](docs/PROJECT.md)
- 性能基准可运行 `checks/bench.py` 和 `checks/bench_entities.py`。六份连续周报覆盖 2026 年 10 月 19 日至 11 月 29 日，可用 `checks/make_weeks.py` 重新生成。 [聚合基准](checks/bench.py) · [明细基准](checks/bench_entities.py) · [样例生成](checks/make_weeks.py)
