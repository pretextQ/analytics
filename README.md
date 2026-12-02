# 览数

览数在 Windows 本机比较亚马逊美国站的两期报表，产出对比看板、商品明细、下滑归因和数据探索。前端使用 React、TypeScript、Vite 和 Apache ECharts；后端使用 Python 3.11、FastAPI、pandas 和 DuckDB。

数据始终留在本机：CSV 只在本地方向解析，结果写入本地 DuckDB 文件，不经过任何网络服务。

## Windows 本地启动

准备 64 位 Python 3.11 和 Node.js 22。打开两个 PowerShell 窗口，分别启动后端和前端。

**窗口一 · 后端**

```powershell
Set-Location D:\projects\analytics
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

如果已安装 Python 3.11，而 `py -3.11 --version` 无法识别它，请用 Python 3.11 的 `python.exe` 执行 `-m venv .venv`。后续命令直接调用虚拟环境中的 Python。

**窗口二 · 前端**

```powershell
Set-Location D:\projects\analytics\frontend
npm.cmd ci
npm.cmd run dev
```

打开 [览数](http://127.0.0.1:5173)。前端将 `/api` 请求转发至本机的 8000 端口。关闭任一服务时，在对应窗口按 `Ctrl+C`。

## 使用流程

1. 在**导入 CSV**页选择**报表模板**，上传两份同一站点、同一币种、等长且不重叠周期的 CSV，填写各自的起止日期。日期包含首尾两天，上期须早于本期。
2. 点击**预览报表**，核对来源文件、日期、字段识别和两期指标。预览不会写入磁盘。检查通过后在看板名称中填写名称（留空则使用默认名称加本期日期），再点击**保存并生成看板**。
3. 也可以点击**使用示例数据**，载入当前模板的模拟周期，界面会标注示例数据。
4. 保存后可从看板查看商品（或广告活动等）明细、下滑归因和数据探索。已保存的看板名称可在看板页直接改写，按回车或点击其他位置生效。

## 内置模板

| 模板 | 实体 | 粒度 | 主要指标 |
|---|---|---|---|
| 亚马逊商品周报 | 子 ASIN | 整期汇总 | 销售额、订购件数、访问会话、单位会话销量比 |
| 亚马逊广告活动周报 | 广告活动 | 整期汇总 | 花费、销售额、点击、曝光、订单件数，ACOS、点击率、点击转化率 |
| 亚马逊美国站每日明细 | 子 ASIN | 每日 | 销售额、订购件数、访问会话、单位会话销量比 |
| 亚马逊美国站每日库存 | 子 ASIN | 每日 | 可售库存、在途库存 |

四个模板共用同一套导入、分析、存储和界面代码。按日模板的看板会额外显示每日趋势折线图。

商品周报需要子 ASIN、商品会话数、订购件数和已订购商品销售额，对应英文列为 `(Child) ASIN`、`Sessions - Total`、`Units Ordered` 和 `Ordered Product Sales`。商品标题和父 ASIN 可用于补充明细。优先使用 UTF-8 格式的亚马逊原始导出，也支持带 BOM 的 UTF-16 和 Windows-1252。

销售额按整数分保存与计算，避免浮点误差。商品按子 ASIN 对齐，仅在一期出现的商品仍显示在明细中。零会话时单位会话销量比显示为无值。整体单位会话销量比用合计件数除以合计会话数，而不是单品比值的平均。

## 报表关联

两份按日明细可以关联，用于观察不同指标之间的联动。关联按 `(实体, 日期)` 匹配：在任一看板点击**关联其他看板**即可建立关联并打开联动视图，视图中以双轴折线展示销售与库存，并可解除关联。

只有按日明细的看板可以关联，整期汇总的看板会返回 422 并说明原因。一侧缺失的数据点不会被当作 0 处理，而是在视图中单独提示——「没有库存快照」与「库存为零」是两个不同的事实。

## 扩展报表模板

导入、指标计算、图表和存储四层相互独立，模板只负责声明自己的字段与指标，新增模板不需要改动分析和存储代码。

新增模板的步骤是在 `backend/reports.py` 中构造一个 `ReportTemplate` 并注册到 `TEMPLATES`，然后为其准备示例 CSV 并登记到 `DEMO_FILES`。模板需要声明的部分：

- **字段**：`fields` 声明列名别名，导入时按别名匹配并校验必需列，支持 UTF-16 与 Windows-1252 编码。
- **指标**：`metrics` 声明直接导入的指标，`kind` 决定解析与显示方式——`money` 按分保存，`count` 按整数，`ratio` 按百分之一（12.5% 存为 1250），`decimal` 按百分之一。
- **派生比值**：`ratios` 用两个指标推导，零分母时该值为「无值」而不是 0。
- **实体**：`entity` 声明行以哪一列作为键及其校验规则；`title_field`、`parent_field`、`marketplace_field`、`currency_field` 指定标题、上级、站点与币种列（不需要时置空）。
- **日粒度**：设置 `date_field` 即按日解析。此时同一实体每天只允许一行，日期列不能为空，且明细日期必须落在所选周期内；看板会自动显示两期趋势折线图。
- **聚合方式**：`aggregation` 决定按日行如何折算成整期值。流量型指标（销售额、会话数）用默认的 `sum` 逐日累加；库存这类时点存量用 `last`，整期值取期末快照而不是把七天快照相加。无论哪种方式，商品明细逐行相加都等于看板顶部的整期合计。
- **归因**：`diagnostics` 指定主指标、流量指标、转化指标和客单价分子分母，下滑归因据此生成可观察变化与待核查原因，文案取模板的指标标签。不需要归因时置为 `None`。
- **关联**：`link_metric` 指定参与报表关联的指标，未设置时取归因主指标。关联视图会按两侧模板的指标标签显示。

模板在加载时会通过 `_check_template` 自检，确保指标、实体和各字段引用都有对应的列声明。

## 数据存储

DuckDB 默认路径是 `%LOCALAPPDATA%\Lanshu\lanshu.duckdb`。保存后数据库会保留规范化后的报表数据、来源文件名、站点、日期、指标口径及图表设置。

可在启动后端前设置 `LANSHU_DATA_DIR` 覆盖数据目录，重启时使用相同目录即可读取之前保存的看板。

```powershell
$env:LANSHU_DATA_DIR = 'D:\LanshuData'
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

真实报表和本地数据库应保留在本机，不要提交到仓库。

## 验证

在仓库根目录执行以下检查。首次运行需要先按上面的步骤安装依赖。

```powershell
.\.venv\Scripts\python.exe checks\lint.py
.\.venv\Scripts\python.exe -m unittest discover -s backend\tests -v
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

`checks/lint.py` 只依赖标准库，检查语法错误与未使用的导入，不需要额外安装工具。

### 浏览器检查

在仓库根目录运行 Chromium 自动检查。它会在临时数据目录中启动服务，依次验证上传错误、预览、保存、商品详情、数据探索、重命名、关联与重启恢复。运行之前先关闭占用 8000 和 5173 端口的服务；如需避开已占用的端口，可设置 `LANSHU_API_PORT` 和 `LANSHU_WEB_PORT`。脚本默认使用 Playwright 自带的 Chromium，找不到时会回退到 `ms-playwright` 目录中已下载的版本，也可用 `LANSHU_CHROME` 指定可执行文件。

```powershell
$browserTools = Join-Path (Get-Location) '.verify-browser'
npm.cmd install --prefix $browserTools --no-package-lock --no-audit --no-fund playwright@1.59.1
$env:LANSHU_PLAYWRIGHT_MODULE = Join-Path $browserTools 'node_modules/playwright'
$env:LANSHU_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
node (Join-Path $env:LANSHU_PLAYWRIGHT_MODULE 'cli.js') install chromium
node checks/browser.mjs
```

### 手动核对示例数据

商品周报模板的示例数据可用于核对计算口径：本期（2026-11-23 至 11-29）销售额 `$5,399.16`、订购件数 `323`、会话数 `4,000`；上期（11-16 至 11-22）为 `$6,451.09`、`386`、`4,244`。单位会话销量比可分别用 `323 / 4000` 与 `386 / 4244` 核对。明细应有 8 个子 ASIN，其中 `B0DEMO1006` 本期零会话，`B0DEMO1007` 与 `B0DEMO1008` 各自只出现在一期。

每日明细模板的示例数据为 3 个子 ASIN × 7 天，本期销售额合计 `$3,680.07`、订购件数 `194`、会话数 `2,818`，可与趋势折线图逐日累加核对。商品明细中三个子 ASIN 的销售额分别为 `$1,255.50`、`$1,254.57`、`$1,170.00`，相加同样等于 `$3,680.07`。

每日库存模板是时点存量，整期值取期末快照：本期可售库存为 `1,430`（`655 + 470 + 305`），而不是把七天快照相加得到的 `11,599`。

## 更多文档

架构、模块职责、数据模型与已知限制见 [docs/PROJECT.md](docs/PROJECT.md)。
