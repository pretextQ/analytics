# 览数 · 运营报表分析

导入亚马逊美国站或独立站的两期 CSV，查看销售、流量、广告和库存如何变化。可以从看板下钻到单个商品或广告活动，查看下滑提示，也可以把每日销售与库存放在同一张图上。

仓库名为 `analytics`，应用名称为览数。前端使用 React、TypeScript、Vite 和 Apache ECharts，后端使用 Python、FastAPI 和 pandas。应用在 Windows 上运行，已保存的看板写入本机 DuckDB。

[本地打开](#本地打开) · [报表模板](#它包含什么) · [示例分析](#用示例数据走一遍) · [构建与验证](#构建与验证) · [项目文档](docs/PROJECT.md)

左侧导航提供分析看板、导入 CSV、报表库和数据探索四个入口。看板顶部显示两期汇总和变化，往下可查看趋势、下滑提示和分页明细。

![览数商品周报看板，显示两期指标及销售额变化和构成](docs/images/dashboard.jpg)

## 它包含什么

内置六种报表模板，每种都附两份示例 CSV。模板按**来源分类**组织，一份部署可以同时放多个数据源，导入页和报表库都按分类分组显示。 [示例文件](samples/)

| 分类 | 模板 | 分析对象 | 粒度 | 主要指标 |
|---|---|---|---|---|
| 亚马逊美国站 | 商品周报 | 子 ASIN | 整期汇总 | 销售额、订购件数、访问会话、单位会话销量比 |
| 亚马逊美国站 | 广告活动周报 | 广告活动 | 整期汇总 | 花费、广告销售额、点击、曝光、广告订单件数、ACOS、点击率、点击转化率 |
| 亚马逊美国站 | 每日明细 | 子 ASIN | 每日 | 销售额、订购件数、访问会话、单位会话销量比 |
| 亚马逊美国站 | 每日库存 | 子 ASIN | 每日 | 可售库存、在途库存 |
| 亚马逊美国站 | 广告商品日报 | 子 ASIN | 每日 | 广告花费、广告销售额、点击、曝光、广告订单件数、ACOS、点击率、点击转化率 |
| 独立站与自营渠道 | 独立站 SKU 销售日报 | SKU | 每日 | 成交金额、销量、订单数、客单价 |

模板由 `backend/reports.py` 中的 `ReportTemplate` 声明，分类、说明、规则版本和示例文件都写在模板上。新增一个数据源只需要追加一个模板并注册进 `TEMPLATES`，不需要改校验、分析或界面代码。 [模板定义](backend/reports.py)

- **导入与预览**。选择模板、上传两期 CSV 和填写日期后，可先核对识别的表头、来源文件、汇总指标和提示，再保存看板。
- **对比看板与明细**。查看两期变化，选择商品或广告活动下钻。每日模板还提供两期对照趋势，缺报日期留空。明细表支持按编号或名称搜索、按变化量或变化率排序，以及筛选下滑、仅本期或仅对照期的实体；筛选与分页只作用于明细，顶部合计始终基于两期完整报表。
- **下滑归因**。销售和广告模板会标出下滑实体，首句直接给出两期的实际值与变化率，随后列出可观察变化及需要核查的因素。
- **数据探索**。用条形图比较两期数据，或用饼图查看可加总指标的本期构成。客单价可用条形图对比。图表配置随看板保存。
- **报表库与上期复用**。每期报表可单独存入报表库。下一周只需导入新的一期，对照期从库中选取，两期模板、站点、币种、长度或日期不匹配时会直接给出提示。同一份报表可以支撑多个看板。
- **多期趋势**。在报表库中按连续周期查看近 4 期或近 12 期走势，可选环比或对比最早一期。缺期与周期长度变化会在该处截断并说明原因。
- **按日联动**。两张看板须使用同一站点、币种和实体编号类型。本期记录按实体编号和实际日期对齐。选择实体后可查看双轴折线和分页明细。商品广告日报可以与每日销售或每日库存联动，对照广告花费与销售额、库存。
- **导出 CSV**。对比导出覆盖当前筛选的所有页，带上两期日期、来源文件和指标。联动导出包含所有实体的逐日记录，带上左右看板各自的本期日期和来源文件。金额写成不带货币符号的十进制，缺值留空，真实零值保留 `0`。

## 从哪里开始

- **第一次使用**。启动应用后，在「导入 CSV」选择商品周报，再点「使用示例数据」。确认报表后点击「保存并生成看板」。 [启动步骤](#本地打开)
- **核对自己的报表**。准备两份同站点、同币种、等长且互不重叠的 CSV。日期包含首尾两天，对照期须早于本期。预览时核对两期的来源文件、日期和字段。
- **比较每日销售与库存**。分别保存每日明细和每日库存看板，在任一按日看板选择「关联其他看板」，打开联动后选择要查看的子 ASIN。
- **复用上一期报表**。在「导入 CSV」切换到「单期入库」，上传本期文件并填写日期。入库后打开「报表库」，选取已保存的对照期并生成看板。
- **看一段走势**。每期都存进报表库后，在「多期趋势」选最近的周期和「近 4 期」，就能看到连续四周的变化。只有两期时会显示两个点并说明周期不足。
- **把广告和销售放在一起看**。用「亚马逊美国站广告商品日报」保存广告看板，再与每日销售或每日库存看板联动。同一 ASIN 在同一天的多个广告组会先汇总成一行，再按 ASIN 与日期对齐。广告销售额是归因口径，按广告点击日期统计，可能与商品报表的销售额不同。

商品周报的必需列是 `(Child) ASIN`、`Sessions - Total`、`Units Ordered` 和 `Ordered Product Sales`。广告商品日报的必需列是 `Date`、`Advertised ASIN`、`Impressions`、`Clicks`、`Spend`、`7 Day Total Sales` 和 `7 Day Total Units (#)`。模板也支持对应的中文列名，商品标题、父 ASIN 和广告组为可选列。 [字段定义](backend/reports.py)

## 用示例数据走一遍

两期分别是 2026 年 11 月 23–29 日和 11 月 16–22 日。以下结果均来自仓库内的模拟 CSV，可以在应用里复现。 [商品周报本期](samples/amazon-us-current.csv) · [商品周报对照期](samples/amazon-us-previous.csv)

- **先看整体变化**。商品周报销售额从 **\$6,451.09** 降到 **\$5,399.16**，减少 **16.31%**。订购件数从 **386** 降到 **323**，单位会话销量比从 **9.1%** 降到 **8.08%**。
- **再定位商品**。硅胶餐垫（`B0DEMO1003`）的销售额减少 **\$474.30**，是示例里降额最大的商品。访问会话从 **750** 增至 **805**，单位会话销量比从 **8.93%** 降至 **6.21%**。看板提示核查价格、促销、购物车占有率和详情页变化。
- **最后查看日粒度联动**。每日销售与每日库存的本期数据有 **21 个匹配点**。例如防漏水杯（`B0DEMO1001`）在 11 月 23 日的销售额为 **\$194.37**，可售库存为 **820 件**。库存看板本期合计 **1,430 件**，来自三个商品各自最近一次快照。 [每日销售样例](samples/amazon-daily-current.csv) · [每日库存样例](samples/amazon-inventory-current.csv)

![每日库存与销售联动，显示防漏水杯的双轴趋势及每日明细](docs/images/linked.jpg)

- **再看商品级广告**。广告商品日报按 ASIN 与日期汇总，同一 ASIN 当天出现在多个广告组时会先合并。示例本期广告花费 **$227.43**、归因销售额 **$5,628.29**、ACOS **4.04%**，其中硅胶餐垫花费 **$121.91** 最高。该看板可与每日销售或每日库存联动，对照广告花费与销售额、库存。 [广告商品样例](samples/amazon-ads-product-current.csv)

## 看板与导航

![硅胶餐垫详情，显示两期指标和下滑核查要点](docs/images/detail.jpg)

- 「分析看板」可通过顶部下拉菜单切换已保存的报表。看板名称修改后，按回车或点击其他位置保存。
- 点击商品或广告活动名称进入明细，查看对照期、本期、变化和来源文件。
- 联动结果按实体浏览，明细支持翻页。在联动页或看板的关联列表中可解除已保存的关联。
- 明细表上方可以搜索编号或名称、按指标筛选下滑／仅本期／仅对照期，并按本期值、变化量、变化率、名称或编号排序。「导出 CSV」导出当前筛选的全部行。

## 报表库

![报表库，按模板列出已保存的单期报表并用两份报表生成看板](docs/images/library.jpg)

可以直接上传单份 CSV 入库，也可以把已预览的两期报表分别入库。在「报表库」选定本期，再从同一模板下更早的一期里选择对照期，即可生成看板。

- 同一份报表可以支撑多个看板；重新导入完全相同的内容会复用已有批次，不会重复累计。
- 生成前会校验模板、站点、币种、两期长度和日期是否重叠，不一致时直接说明是哪一项、两侧分别是什么。
- 由批次生成的看板保存独立的数据副本，因此重新导入更正后的报表不会改变历史看板。

### 多期趋势

![报表库中的多期趋势，当前存有两个连续周，显示销售额折线、环比与对比最早一期的变化](docs/images/trend.jpg)

在「报表库」选一个周期作为结束点，再选「近 4 期」或「近 12 期」，就能看到这段连续的走势。对周报来说，一期就是一周。

- 只连**连续**的周期。遇到缺期或周期长度变化时会在该处截断，并说明是哪两期之间断开，不会把中间的空洞悄悄连成一条线。
- 所选批次作为趋势终点。同一历史周期有多个版本时，趋势采用最近保存的同长度版本。
- 周期不够时按实际数量显示，例如请求 12 期但只存了 6 期，就画 6 个点并注明原因。
- 「对比基期」可选环比（上一个周期）或对比最早一期。切换会更新图表提示并突出表格对应列，表格始终保留两种变化。
- 趋势点与两期看板使用同一套汇总逻辑，所以同一周期在两个地方的数字一定相同。

## 本地打开

在 Windows 上准备 64 位 Python 3.11、Node.js 22 和启用 JavaScript 的浏览器。首次使用时克隆仓库，已有本地副本可直接进入仓库根目录。

```powershell
git clone https://github.com/pretextQ/analytics.git
Set-Location analytics
```

在第一个 PowerShell 窗口中启动后端。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

如果 `py` 启动器找不到已安装的 Python 3.11，用该版本的 `python.exe -m venv .venv` 创建虚拟环境。

打开第二个 PowerShell 窗口，进入同一个仓库根目录并启动前端。

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev
```

浏览器打开后即可使用。前端会将 `/api` 转发到本机的 `8000` 端口。在相应的 PowerShell 窗口按 `Ctrl + C` 可停止服务。 [本地览数](http://127.0.0.1:5173)

## 构建与验证

安装依赖后，在仓库根目录运行以下命令。静态检查使用 Python 标准库，后端测试覆盖解析、计算、API 和 DuckDB 保存及迁移。Windows CI 还运行独立趋势复核、前端依赖审计和浏览器回归。 [Windows CI 工作流](.github/workflows/windows.yml)

```powershell
.\.venv\Scripts\python.exe checks\lint.py
.\.venv\Scripts\python.exe -m unittest discover -s backend\tests -v
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

构建文件输出到 `frontend/dist/`。保持后端运行后，可执行 `npm.cmd --prefix frontend run preview` 查看生产构建。 [本地构建预览](http://127.0.0.1:4173)

### 浏览器回归

浏览器检查会使用临时数据目录启动两项服务，验证导入、保存、明细、探索、联动和重启恢复。运行前确保默认的 `8000` 和 `5173` 端口空闲，也可设置 `LANSHU_API_PORT` 和 `LANSHU_WEB_PORT` 使用其他端口。

```powershell
$browserTools = Join-Path (Get-Location) '.verify-browser'
npm.cmd install --prefix $browserTools --no-package-lock --no-audit --no-fund playwright@1.59.1
$env:LANSHU_PLAYWRIGHT_MODULE = Join-Path $browserTools 'node_modules/playwright'
$env:LANSHU_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
node (Join-Path $env:LANSHU_PLAYWRIGHT_MODULE 'cli.js') install chromium
node checks/browser.mjs
```

已有 Chromium 时，可设置 `LANSHU_CHROME` 指向该浏览器的可执行文件。

性能基准使用项目已安装的后端依赖，可重跑文档中的测试场景。

```powershell
.\.venv\Scripts\python.exe checks\bench.py
.\.venv\Scripts\python.exe checks\bench_entities.py
```

多期趋势的独立复核脚本用标准库直接累加 CSV，再把结果与接口返回的每期合计、环比、基期变化和极值逐项比对。

```powershell
.\.venv\Scripts\python.exe checks\verify_trend.py
```

`samples/` 里还有六份连续的周报（`amazon-week-2026-*.csv`，2026-10-19 起连续六周），用来演示多期趋势，可用 `checks/make_weeks.py` 重新生成。

## 目录结构

```text
.
├── backend/
│   ├── main.py            # FastAPI 路由和预览流程
│   ├── reports.py         # 报表模板、CSV 解析与校验
│   ├── models.py          # 报表与指标的数据结构
│   ├── analysis.py        # 汇总、对比、归因和联动
│   ├── storage.py         # DuckDB 读写、批次与迁移
│   ├── export.py          # CSV 导出
│   └── tests/             # 解析、分析、批次、导出及 API 测试
├── frontend/
│   ├── src/
│   │   ├── App.tsx        # 页面路由和看板状态
│   │   ├── ImportFlow.tsx # 导入、预览与保存
│   │   ├── BatchLibrary.tsx # 报表库、上期复用与多期趋势
│   │   ├── EntityTable.tsx # 明细分页、搜索与导出
│   │   ├── ReportViews.tsx # 看板、明细、探索和联动
│   │   └── Charts.tsx     # ECharts 图表
│   └── vite.config.ts     # 本地开发代理和构建
├── samples/               # 六种模板的两期示例 CSV 和连续周样例
├── checks/
│   ├── lint.py            # Python 静态检查
│   ├── bench.py           # 趋势聚合基准
│   ├── bench_entities.py  # 大报表明细负载基准
│   ├── verify_trend.py    # 多期趋势的独立数值复核
│   ├── make_weeks.py      # 生成连续周示例数据
│   ├── shots.mjs         # 生成文档截图
│   └── browser.mjs        # Chromium 端到端回归
└── docs/
    ├── PROJECT.md         # 架构、API 与数据模型
    └── images/            # README 的示例截图
```

## 扩展模板

在 `backend/reports.py` 定义 `ReportTemplate` 并注册到 `TEMPLATES`。字段别名和实体键决定 CSV 如何导入，`metrics` 与 `ratios` 决定看板显示哪些指标。按日报表需要声明 `date_field`，并通过 `aggregation` 选择逐日求和或汇总各实体最近一次快照。可按需要设置 `diagnostics` 和 `link_metric`。 [模板定义](backend/reports.py) · [架构与数据模型](docs/PROJECT.md)

在 `samples/` 添加两份符合示例日期范围的 CSV，在 `ReportTemplate.demo` 依次填写本期与对照期文件名。覆盖表头识别、指标汇总和预览保存后，运行后端测试与浏览器回归。 [API 测试](backend/tests/test_api.py) · [浏览器回归](checks/browser.mjs)

## 数据与隐私

CSV 由本机服务处理。保存看板后，DuckDB 会保留规范化指标、来源文件名、周期、字段映射和图表配置。Windows 默认数据库路径为 `%LOCALAPPDATA%\Lanshu\lanshu.duckdb`。

启动后端前可设置 `LANSHU_DATA_DIR` 指向其他目录。备份时先停掉后端，再复制数据库文件。恢复时将备份放回数据目录，并使用同一个目录启动后端。仓库内的示例 CSV 与截图均使用模拟数据。

## 分析口径

- 内置模板使用美国站和美元。单个 CSV 最多 12 MB、20,000 行，支持 UTF-8、带 BOM 的 UTF-16 和 Windows-1252。
- 金额按整数美分保存。单位会话销量比等整体比率用合计分子除以合计分母，分母为 0 时显示无值。库存按各实体在所选周期内最近一次有记录的快照汇总，早于期末的记录会有提示。
- 独立站报表的净销售额和毛销售额应分别对比。表头明确区分这两种口径时，对比看板和多期趋势会检查是否一致。
- 归因中的观察来自已导入的报表。待核查项需要结合价格、活动、详情页和实际库存记录进一步确认。
