# 览数

览数在 Windows 本机比较亚马逊美国站的两期商品销售及流量报表。前端使用 React、TypeScript、Vite 和 Apache ECharts，后端使用 Python 3.11、FastAPI、pandas 和 DuckDB。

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

## 导入和保存

1. 选择两份美国站、美元计价、按子 ASIN 导出的销售及流量 CSV，填写各自的起止日期。日期包含首尾两天，上期须早于本期，两期必须等长且彼此不重叠。
2. 点击**预览报表**，核对来源文件、日期、字段识别和两期指标。检查通过后在**看板名称**中填写名称（留空则使用默认名称加本期日期），再点击**保存并生成看板**，随后可从看板查看商品详情和数据探索。已保存的看板可在看板页的**看板名称**输入框中改写，按回车或点击其他位置生效。
3. 也可以选择**使用示例数据**，预览仓库自带的两个模拟周期。界面会标注示例数据，可按相同流程保存。

模板需要子 ASIN、商品会话数、订购件数和已订购商品销售额。对应的英文列名为 `(Child) ASIN`、`Sessions - Total`、`Units Ordered` 和 `Ordered Product Sales`。商品标题和父 ASIN 可用于补充明细。优先使用 UTF-8 格式的亚马逊原始导出，也支持带 BOM 的 UTF-16 和 Windows-1252。

## 扩展报表模板

导入、指标计算、图表和存储四层相互独立，报表模板只负责声明自己的字段与指标。

- **字段**：`backend/reports.py` 中 `ReportTemplate.fields` 声明列名别名，导入时按别名匹配并校验必需列。
- **指标**：`metrics` 声明直接导入的指标（`kind="money"` 按分保存，`kind="count"` 按整数），`ratios` 用两个指标推导比值，零分母时该值为「无值」。
- **归因**：`diagnostics` 指定主指标、流量指标、转化指标和客单价分子分母，下滑归因据此生成可观察变化与待核查原因。
- **存储**：指标以长表 `report_metrics` 保存，新增指标不需要改表结构。
- **前端**：指标标签、顺序与格式由接口返回的 `metrics` 驱动，无需为每个模板改界面。

- **实体**：`entity` 声明行以哪一列作为键（默认是子 ASIN），以及该键的校验规则；`title_field`、`parent_field` 和 `marketplace_field` 指定标题、上级与站点列。广告模板按广告活动聚合，因此以活动名称作为实体。

新增一个模板只需在 `TEMPLATES` 中注册，并在 `/api/preview` 请求中传入 `template` 键。`GET /api/templates` 返回已注册模板及其指标。旧版 `report_rows` 数据库会在首次读取时自动迁移到新结构。

- **日粒度**：模板设置 `date_field` 后即按日解析，每行带日期，同一实体每天只允许一行，且明细日期必须落在所选周期内。看板会据此显示每日趋势折线图；未设置该字段的模板按整期汇总，不显示趋势图。

仓库内置四个模板：按子 ASIN 汇总的**亚马逊商品周报**、按广告活动汇总的**亚马逊广告活动周报**（花费、销售额、点击、曝光、订单件数，以及 ACOS、点击率、点击转化率）、按日期展开的**亚马逊美国站每日明细**（看板带每日趋势折线图），以及**亚马逊美国站每日库存**。四者共用同一套导入、分析、存储和界面代码，导入页可选择模板，示例数据会载入对应模板的模拟报表。

## 报表关联

两份按日明细可以关联，用于观察不同指标之间的联动。关联按 `(子 ASIN, 日期)` 匹配：在任一看板点击「关联其他看板」即可建立关联并打开联动视图，视图中以双轴折线展示销售与库存，并可解除关联。

只有按日明细的看板可以关联；整期汇总的看板会返回 422 并说明原因。一侧缺少的另一侧数据点不会被当作 0 处理，而是在视图中单独提示，因为「没有库存快照」与「库存为零」是不同的事实。

本模板采用美元。销售额按整数分计算，商品按子 ASIN 对齐。仅在一期出现的商品仍会显示在明细中。零会话时单位会话销量比显示为无可计算值。整体单位会话销量比用合计件数除以合计会话数。排查建议基于指标变化列出可观察到的现象与需要进一步核查的原因。

DuckDB 默认路径是 `%LOCALAPPDATA%\Lanshu\lanshu.duckdb`。点击保存后，数据库会保存规范化后的报表数据、来源文件名、站点、日期、指标口径及图表设置。真实报表和本地数据库应保留在本机。

可在启动后端前设置 `LANSHU_DATA_DIR` 来覆盖数据目录。重启时使用相同目录即可读取之前保存的看板。

```powershell
$env:LANSHU_DATA_DIR = 'D:\LanshuData'
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

## 验证

在仓库根目录执行以下检查。首次运行需要先按上面的步骤安装依赖。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend\tests -v
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

### 浏览器检查

1. 建议在独立目录中验证持久化。在后端窗口设置 `$env:LANSHU_DATA_DIR = Join-Path (Get-Location) '.verify-data'`，然后启动后端。从前端载入模拟数据，检查预览标识和字段识别，保存并进入看板。
2. 核对本期为 2026 年 11 月 23 日至 29 日，上期为 2026 年 11 月 16 日至 22 日。本期销售额为 `$5,399.16`、订购件数为 `323`、会话数为 `4,000`。上期对应值为 `$6,451.09`、`386` 和 `4,244`。单位会话销量比可分别用 `323 / 4000` 和 `386 / 4244` 核对。
3. 查看变化条形图、本期构成饼图和下滑归纳。商品明细应有 8 个子 ASIN。打开桌面理线夹 `B0DEMO1006` 的商品详情核对本期零会话，检查 `B0DEMO1007` 和 `B0DEMO1008` 各自只出现在一期。
4. 打开数据探索，切换销售额与订购件数、条形图与饼图。重启后端并刷新网页，检查保存的看板和图表设置是否恢复。
5. 若要测试真实上传入口，可手动选择 `samples\amazon-us-current.csv` 和 `samples\amazon-us-previous.csv`。分别试用重叠日期、缺少必需列的副本和含重复子 ASIN 的副本，核对页面显示的校验错误。
6. 在看板页修改**看板名称**，刷新网页确认名称已保存；当保存了多个看板时，标题右侧的下拉列表按名称列出。

也可以在仓库根目录运行 Chromium 自动检查。它会在临时数据目录中启动服务、验证上传和保存、重命名看板、重启后端并检查名称与图表配置。运行之前先关闭占用 8000 和 5173 端口的服务；如需避开已占用的端口，可设置 `LANSHU_API_PORT` 和 `LANSHU_WEB_PORT`。脚本默认使用 Playwright 自带的 Chromium，找不到时会自动回退到 `ms-playwright` 目录中已下载的版本，也可用 `LANSHU_CHROME` 指定可执行文件。

```powershell
$browserTools = Join-Path (Get-Location) '.verify-browser'
npm.cmd install --prefix $browserTools --no-package-lock --no-audit --no-fund playwright@1.59.1
$env:LANSHU_PLAYWRIGHT_MODULE = Join-Path $browserTools 'node_modules/playwright'
$env:LANSHU_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
node (Join-Path $env:LANSHU_PLAYWRIGHT_MODULE 'cli.js') install chromium
node checks/browser.mjs
```
