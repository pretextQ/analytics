import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readdir, readFile, rm, stat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require(process.env.LANSHU_PLAYWRIGHT_MODULE ?? 'playwright');
const webPort = Number(process.env.LANSHU_WEB_PORT ?? 5173);
const apiPort = Number(process.env.LANSHU_API_PORT ?? 8000);
const host = '127.0.0.1';
const base = `http://${host}:${webPort}`;
const api = `http://${host}:${apiPort}/api`;
const data = await mkdtemp(join(tmpdir(), 'lanshu-browser-'));
const env = { ...process.env, LANSHU_DATA_DIR: data, LANSHU_API_PORT: String(apiPort) };
const python = process.env.LANSHU_PYTHON ?? 'python';
let server;
let vite;
let browser;

function start(executable, args, cwd = root) {
  return spawn(executable, args, { cwd, env, stdio: 'inherit', windowsHide: true });
}

async function stop(child) {
  if (child?.pid && child.exitCode === null && child.signalCode === null) {
    const exited = once(child, 'exit');
    child.kill();
    await exited;
  }
}

async function ready(url, child) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    assert.equal(child.exitCode, null, `Process exited before ${url} was ready`);
    try {
      if ((await fetch(url, { signal: AbortSignal.timeout(1000) })).ok) return;
    } catch (error) {
      if (!(error instanceof TypeError) && error.name !== 'TimeoutError') throw error;
    }
    await delay(250);
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function startApi() {
  server = start(python, ['-m', 'uvicorn', 'backend.main:app', '--host', host, '--port', String(apiPort)]);
  await ready(`${api}/health`, server);
}

const exists = (path) => stat(path).then(() => true, () => false);

async function launchOptions() {
  if (process.env.LANSHU_CHROME) return { executablePath: process.env.LANSHU_CHROME };
  let expected;
  try {
    expected = chromium.executablePath();
  } catch {
    expected = undefined;
  }
  if (expected && await exists(expected)) return { executablePath: expected };
  const browsers = process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'ms-playwright');
  if (!browsers) return {};
  const candidates = (await readdir(browsers).catch(() => []))
    .filter((entry) => entry.startsWith('chromium-'))
    .sort()
    .reverse();
  for (const entry of candidates) {
    const candidate = join(browsers, entry, 'chrome-win64', 'chrome.exe');
    if (await exists(candidate)) return { executablePath: candidate };
  }
  return {};
}

async function saved() {
  const response = await fetch(`${api}/dashboards`);
  assert.ok(response.ok);
  return (await response.json()).dashboards;
}

try {
  await startApi();
  vite = start(process.execPath, ['node_modules/vite/bin/vite.js', '--strictPort', '--port', String(webPort)], join(root, 'frontend'));
  await ready(base, vite);
  browser = await chromium.launch(await launchOptions());
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  page.setDefaultTimeout(12_000);
  const crashes = [];
  let echartsModule;
  page.on('pageerror', (error) => crashes.push(error.message));
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.endsWith('/echarts_core.js')) echartsModule = response.url();
  });
  await page.goto(base);
  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('对照期开始日期').fill('2026-11-16');
  await page.getByLabel('对照期结束日期').fill('2026-11-22');
  await page.getByLabel('本期开始日期').fill('2026-11-23');
  await page.getByLabel('本期结束日期').fill('2026-11-29');
  await page.getByLabel('对照期 CSV').setInputFiles(join(root, 'samples', 'amazon-us-previous.csv'));
  await page.getByLabel('本期 CSV').setInputFiles({
    name: 'missing-asin.csv', mimeType: 'text/csv', buffer: Buffer.from('Units Ordered,Sessions - Total,Ordered Product Sales\n10,100,25.00\n'),
  });
  const previewButton = page.getByRole('button', { name: '预览报表' });
  await previewButton.click();
  await page.getByRole('alert').getByText(/子 ASIN/).first().waitFor();
  await page.getByLabel('本期 CSV').setInputFiles(join(root, 'samples', 'amazon-us-current.csv'));
  await previewButton.click();
  await page.getByRole('heading', { name: '确认报表' }).waitFor();
  await page.getByText('(Child) ASIN', { exact: true }).first().waitFor();
  assert.equal((await saved()).length, 0, 'CSV preview wrote a dashboard');
  await page.getByRole('button', { name: '返回导入' }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站商品周报' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-us-current\.csv/).first().waitFor();
  assert.equal((await saved()).length, 0, 'Preview wrote a dashboard');
  assert.deepEqual(await readdir(data), [], 'Preview wrote local data');
  const nameField = page.getByLabel('看板名称');
  assert.ok((await nameField.inputValue()).includes('2026-11-23'), 'default dashboard name should carry the current period');
  await nameField.fill('示例周报验收');
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: '示例周报验收', exact: true }).waitFor();
  await page.getByText(/示例数据|模拟数据/).first().waitFor();
  await page.getByText('$5,399.16', { exact: true }).first().waitFor();
  const boards = await saved();
  assert.equal(boards.length, 1);
  assert.equal(boards[0].name, '示例周报验收', 'custom dashboard name was not persisted');
  await page.getByRole('table').getByRole('button', { name: '桌面理线夹', exact: true }).click();
  await page.getByRole('heading', { name: /两期指标对比/ }).waitFor();
  await page.getByText(/至少一期访问会话为 0/).waitFor();
  await page.getByRole('navigation').getByRole('link', { name: '分析看板', exact: true }).click();
  await page.getByRole('heading', { name: '示例周报验收', exact: true }).waitFor();
  const renameField = page.getByLabel('看板名称').last();
  await renameField.fill('重命名核对');
  await renameField.press('Enter');
  await page.getByRole('heading', { name: '重命名核对', exact: true }).waitFor();
  await renameField.fill('   ');
  await renameField.press('Enter');
  assert.equal(await renameField.inputValue(), '重命名核对', 'blank rename should revert');
  assert.equal((await saved())[0].name, '重命名核对', 'rename was not persisted');
  await page.getByRole('link', { name: '数据探索' }).click();
  await page.getByRole('button', { name: '订购件数' }).click();
  await Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/config') && response.ok()
      && response.request().postDataJSON()?.explore_chart === 'pie'),
    page.getByRole('button', { name: '饼图' }).click(),
  ]);
  const getBoard = async () => (await fetch(`${api}/dashboards/${boards[0].id}`)).json();
  const assertConfig = async () => {
    const { config } = await getBoard();
    assert.equal(config.explore_metric, 'units');
    assert.equal(config.explore_chart, 'pie');
  };
  await assertConfig();

  // Export the filtered comparison and check the file against the dashboard.
  await page.getByRole('navigation').getByRole('link', { name: '分析看板', exact: true }).click();
  await page.getByRole('heading', { name: '重命名核对', exact: true }).waitFor();
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: '导出 CSV' }).click(),
  ]);
  assert.match(download.suggestedFilename(), /\.csv$/);
  const exportPath = await download.path();
  const exported = await readFile(exportPath, 'utf8');
  const exportedLines = exported.replace(/^\uFEFF/, '').trim().split(/\r?\n/);
  assert.equal(exportedLines.length, 1 + 8, 'export must cover every entity, not just the page');
  assert.ok(exportedLines[0].includes('本期销售额'), 'export header must name the metrics');
  assert.ok(exportedLines[1].includes('-474.30'), 'the largest decline must match the dashboard');
  const detailRows = page.locator('.entity-controls').locator('xpath=ancestor::section[1]').locator('tbody tr');
  const waitForRows = async (count) => {
    for (let attempt = 0; attempt < 60; attempt += 1) {
      if (await detailRows.count() === count) return;
      await delay(100);
    }
    assert.equal(await detailRows.count(), count, 'detail table row count did not settle');
  };
  await page.getByRole('searchbox').fill('餐垫');
  await waitForRows(1);
  assert.ok((await detailRows.first().innerText()).includes('B0DEMO1003'), 'search must narrow the table');
  await page.getByRole('searchbox').fill('');
  await waitForRows(8);

  // Store the prior period, then import only the new CSV and reuse the
  // earlier batch without re-uploading its file.
  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByRole('button', { name: '使用示例数据' }).click();
  await page.getByText('字段已识别').first().waitFor();
  await page.getByText('存入报表库（可选）').click();
  await page.getByRole('button', { name: '存入对照期报表' }).click();
  await page.getByRole('button', { name: '对照期已存入' }).waitFor();
  await page.getByRole('button', { name: '返回导入' }).click();
  await page.getByRole('button', { name: '单期入库', exact: true }).click();
  await page.getByLabel('单期开始日期').fill('2026-11-23');
  await page.getByLabel('单期结束日期').fill('2026-11-29');
  await page.getByLabel('单期 CSV').setInputFiles(join(root, 'samples', 'amazon-us-current.csv'));
  await page.getByRole('button', { name: '导入并存入报表库' }).click();
  await page.getByRole('link', { name: '前往报表库' }).click();
  await page.getByRole('heading', { name: '用两份报表生成看板' }).waitFor();
  assert.match(await page.getByLabel('本期报表').locator('option:checked').innerText(), /2026-11-23/,
    'the single imported batch should be selected as the current period');
  await page.getByLabel('对照期报表').selectOption({ index: 1 });
  await page.getByLabel('看板名称').fill('报表库复用');
  await page.getByRole('button', { name: '生成看板' }).click();
  await page.getByRole('heading', { name: '报表库复用', exact: true }).waitFor();
  assert.ok(await page.getByText('$5,399.16').first().isVisible(),
    'a dashboard built from stored batches must match a direct import');

  // Multi-period trend over the two stored weeks: only two exist, so the
  // series must truncate and say why instead of inventing periods.
  await page.getByRole('navigation').getByRole('link', { name: '报表库', exact: true }).click();
  await page.getByRole('heading', { name: '多期趋势' }).waitFor();
  const endPeriod = page.getByLabel('结束周期');
  const newestWeek = await endPeriod.locator('option', { hasText: '2026-11-23' }).first().getAttribute('value');
  await endPeriod.selectOption(newestWeek);
  await page.getByRole('button', { name: '近 4 期' }).click();
  await page.getByRole('button', { name: '查看趋势' }).click();
  const multiPeriodSelector = '[data-chart-label="多期趋势折线图"]';
  await page.locator(multiPeriodSelector).locator('canvas').first().waitFor();
  const summary = await page.locator('.trend-summary').innerText();
  assert.match(summary, /2 个周期/, 'both stored weeks must appear in the trend');
  assert.match(summary, /\$5,399\.16/, 'the newest period is the current sample total');
  assert.match(summary, /\$6,451\.09/, 'the earlier period is the previous sample total');
  assert.ok(await page.getByText(/只有 2 个连续周期/).isVisible(),
    'a short series must explain why it stopped');
  assert.equal(await page.locator('.trend-summary ~ .table-wrap tbody tr').count(), 2);
  let baselineRequests = 0;
  const countTrendRequest = (request) => {
    if (request.url().endsWith('/api/batches/trend')) baselineRequests += 1;
  };
  page.on('request', countTrendRequest);
  await page.getByLabel('对比基期').selectOption('first');
  assert.ok(echartsModule, 'ECharts module was not loaded');
  await page.waitForFunction(async ({ selector, moduleUrl }) => {
    const chart = (await import(moduleUrl)).getInstanceByDom(document.querySelector(selector));
    const formatter = chart?.getOption().tooltip[0].formatter;
    return formatter?.([{ dataIndex: 1 }]).includes('对比最早一期：−$1,051.93');
  }, { selector: multiPeriodSelector, moduleUrl: echartsModule });
  assert.equal(baselineRequests, 0, 'switching the chart baseline should reuse the loaded trend');
  page.off('request', countTrendRequest);

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站广告活动周报' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-ads-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站广告活动周报/ }).waitFor();
  await page.getByText(/广告花费/).first().waitFor();
  await page.getByText(/ACOS/).first().waitFor();
  await page.getByRole('heading', { name: /广告活动 明细/ }).waitFor();
  assert.equal((await saved()).length, 3, 'ads dashboard was not saved');
  await page.getByRole('link', { name: '数据探索' }).click();
  await Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/config') && response.ok()
      && response.request().postDataJSON()?.explore_metric === 'clicks'),
    page.getByRole('button', { name: '点击量' }).click(),
  ]);
  await page.getByRole('navigation').getByRole('link', { name: '分析看板', exact: true }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站广告活动周报/ }).waitFor();

  // Product-level ads: one ASIN appears in several ad groups per day and must
  // roll up into a single row before it can join sales or stock by day.
  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站广告商品日报' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-ads-product-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站广告商品日报/ }).waitFor();
  await page.getByRole('heading', { name: '子 ASIN 明细' }).waitFor();
  assert.equal((await saved()).length, 4, 'ads product dashboard was not saved');

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站每日明细' });
  await page.getByLabel('对照期开始日期').fill('2026-11-16');
  await page.getByLabel('对照期结束日期').fill('2026-11-22');
  await page.getByLabel('本期开始日期').fill('2026-11-23');
  await page.getByLabel('本期结束日期').fill('2026-11-29');
  const previousDaily = await readFile(join(root, 'samples', 'amazon-daily-previous.csv'), 'utf8');
  await page.getByLabel('对照期 CSV').setInputFiles({
    name: 'amazon-daily-previous-with-gap.csv', mimeType: 'text/csv',
    buffer: Buffer.from(previousDaily.split('\n').filter(line => !line.startsWith('2026-11-17,')).join('\n')),
  });
  await page.getByLabel('本期 CSV').setInputFiles(join(root, 'samples', 'amazon-daily-current.csv'));
  await previewButton.click();
  await page.getByRole('heading', { name: '确认报表' }).waitFor();
  await page.getByText(/amazon-daily-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站每日明细/ }).waitFor();
  await page.getByText(/每日趋势/).first().waitFor();
  const trend = page.locator('[data-chart-label="按日期的销售额趋势折线图"]');
  await trend.locator('canvas').first().waitFor();
  assert.ok(echartsModule, 'ECharts module was not loaded');
  const trendData = await trend.evaluate(async (element, moduleUrl) => {
    const chart = (await import(moduleUrl)).getInstanceByDom(element);
    const { series, tooltip } = chart.getOption();
    return { previous: series.find(item => item.name === '对照期').data,
      missing: tooltip[0].valueFormatter(null), zero: tooltip[0].valueFormatter(0) };
  }, echartsModule);
  assert.deepEqual(trendData.previous.slice(0, 3), [
    [Date.parse('2026-11-23'), 76218],
    [Date.parse('2026-11-24'), null],
    [Date.parse('2026-11-25'), 71661],
  ], 'previous sales must stay on the corresponding calendar day after a missing date');
  assert.equal(trendData.missing, '—');
  assert.equal(trendData.zero, '$0.00');
  assert.equal((await saved()).length, 5, 'daily dashboard was not saved');

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站每日库存' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-inventory-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站每日库存/ }).waitFor();
  const allBoards = await saved();
  assert.equal(allBoards.length, 6, 'inventory dashboard was not saved');
  const stockBoard = allBoards.find(item => item.template === 'amazon-us-inventory-v1');
  assert.ok(stockBoard, 'inventory dashboard was not found');
  assert.equal(await page.getByRole('button', { name: /关联「(?:重命名核对|亚马逊美国站广告活动周报)/ }).count(), 0,
    'weekly boards cannot be offered as link targets');

  const linkButton = page.getByRole('button', { name: /^关联「亚马逊美国站每日明细/ });
  await linkButton.click();
  await page.getByRole('heading', { name: /报表关联|·/ }).first().waitFor();
  await page.getByText(/与销售额联动/).waitFor();
  const joinedChart = page.locator('[data-chart-label$="联动折线图"]').first();
  await joinedChart.locator('canvas').first().waitFor();
  const linkedNumbers = await joinedChart.evaluate(async (element, moduleUrl) => {
    const chart = (await import(moduleUrl)).getInstanceByDom(element);
    const { series, yAxis } = chart.getOption();
    return {
      axis: yAxis[1].axisLabel.formatter(10000),
      inventory: series[0].tooltip.valueFormatter(series[0].data[0]),
      sales: series[1].tooltip.valueFormatter(series[1].data[0]),
      missing: series[1].tooltip.valueFormatter(null),
    };
  }, echartsModule);
  assert.deepEqual(linkedNumbers, { axis: '$100', inventory: '820', sales: '$194.37', missing: '—' });
  await page.getByText(/共 21 个匹配点/).waitFor();
  assert.equal(await page.locator('[data-chart-label$="联动折线图"]').count(), 1,
    'only the selected entity should have a mounted chart');
  await page.getByLabel('查看子 ASIN').selectOption('B0DEMO1002');
  await page.locator('[data-chart-label^="B0DEMO1002的"][data-chart-label$="联动折线图"]').waitFor();
  assert.equal(await page.getByRole('rowheader', { name: 'B0DEMO1001', exact: true }).count(), 0);
  assert.equal(await page.getByRole('rowheader', { name: 'B0DEMO1002', exact: true }).count(), 7);
  const [linkedDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: '导出联动明细 CSV', exact: true }).click(),
  ]);
  const linkedCsv = (await readFile(await linkedDownload.path(), 'utf8')).trim().split(/\r?\n/);
  assert.equal(linkedCsv.length, 22, 'linked export should include all 21 rows across the three entities');
  assert.match(linkedCsv[0], /左看板本期开始,左看板本期结束,左看板本期文件,右看板本期开始,右看板本期结束,右看板本期文件/);
  assert.match(linkedCsv[1], /2026-11-23,2026-11-29,amazon-inventory-current\.csv,2026-11-23,2026-11-29,amazon-daily-current\.csv/);

  const salesBoard = allBoards.find(item => item.template === 'amazon-us-daily-v1');
  assert.ok(salesBoard);
  const altPreview = await fetch(`${api}/preview/demo?template=amazon-us-daily-v1`, { method: 'POST' });
  assert.ok(altPreview.ok);
  const altSave = await fetch(`${api}/dashboards`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preview_id: (await altPreview.json()).preview_id, name: '另一个销售看板' }),
  });
  assert.ok(altSave.ok);
  const alternate = await altSave.json();
  const linkListUrl = `${api}/dashboards/${stockBoard.id}/links`;
  assert.ok((await fetch(linkListUrl, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ dashboard_id: alternate.id }),
  })).ok);

  const pendingUrl = `${base}/api/dashboards/${stockBoard.id}/joined/${alternate.id}`;
  let releaseJoin;
  const holdJoin = new Promise(resolve => { releaseJoin = resolve; });
  const joinRequested = page.waitForRequest(pendingUrl);
  await page.route(pendingUrl, async request => {
    await holdJoin;
    await request.continue();
  });
  const openPair = (right) => page.evaluate(([left, right]) => {
    window.location.hash = `#/linked/${left}/${right}`;
  }, [stockBoard.id, right]);
  await openPair(alternate.id);
  try {
    await joinRequested;
    await page.getByText('正在关联看板…', { exact: true }).waitFor();
    assert.equal(await page.getByRole('heading', { name: `${stockBoard.name} · ${salesBoard.name}` }).count(), 0);
    assert.equal(await page.getByRole('button', { name: '解除关联', exact: true }).count(), 0);
  } finally {
    releaseJoin();
  }
  await page.getByRole('heading', { name: `${stockBoard.name} · ${alternate.name}` }).waitFor();
  await page.unroute(pendingUrl);
  await page.getByRole('button', { name: '解除关联', exact: true }).click();
  await page.getByRole('heading', { name: stockBoard.name, exact: true }).waitFor();
  const currentLinks = await fetch(linkListUrl);
  assert.ok(currentLinks.ok);
  assert.deepEqual((await currentLinks.json()).links.map(item => item.dashboard_id), [salesBoard.id]);

  await openPair('missing');
  await page.getByRole('alert').getByText('找不到要关联的看板。').waitFor();
  assert.equal(await page.getByRole('button', { name: '重试' }).count(), 1);
  await page.getByRole('link', { name: '返回看板' }).click();
  await page.getByRole('heading', { name: stockBoard.name, exact: true }).waitFor();

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '独立站 SKU 销售日报' });
  await page.getByRole('button', { name: '使用示例数据' }).click();
  await page.getByText(/storefront-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^独立站 SKU 销售日报/ }).waitFor();
  await page.getByText('$29.15', { exact: true }).first().waitFor();
  const storefront = (await saved()).find(item => item.template === 'storefront-sku-daily-v1');
  assert.ok(storefront, 'storefront dashboard was not saved');
  await page.getByRole('link', { name: '数据探索' }).click();
  await Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/config') && response.ok()
      && response.request().postDataJSON()?.explore_chart === 'pie'),
    page.getByRole('button', { name: '饼图' }).click(),
  ]);
  await page.getByRole('button', { name: '饼图', pressed: true }).waitFor();
  await page.getByRole('button', { name: '客单价', exact: true }).click();
  const assertAverageChart = async () => {
    await page.getByRole('heading', { name: '两期客单价对比', exact: true }).waitFor();
    await page.getByRole('button', { name: '条形图', pressed: true }).waitFor();
    await page.getByRole('button', { name: '客单价', pressed: true }).waitFor();
    assert.ok(await page.getByRole('button', { name: '饼图' }).isDisabled(),
      'average order value cannot be shown as a share of a total');
  };
  await assertAverageChart();

  const usBoard = boards[0].id;
  await page.evaluate((id) => { window.location.hash = '#/dashboard/' + id }, usBoard);
  await page.getByRole('heading', { name: '重命名核对', exact: true }).waitFor();

  await stop(server);
  const seedLegacyLink = start(python, ['-c',
    'import sys; from backend.storage import DashboardStore; DashboardStore().link(sys.argv[1], sys.argv[2])',
    usBoard, stockBoard.id]);
  const [seedExitCode] = await once(seedLegacyLink, 'exit');
  assert.equal(seedExitCode, 0, 'could not seed a legacy invalid link');
  await startApi();
  await page.reload();
  const removeLegacyLink = page.getByRole('button', { name: '解除与「' + stockBoard.name + '」的关联' });
  await removeLegacyLink.click();
  await removeLegacyLink.waitFor({ state: 'detached' });
  const weeklyLinks = await fetch(`${api}/dashboards/${usBoard}/links`);
  assert.ok(weeklyLinks.ok);
  assert.deepEqual((await weeklyLinks.json()).links, [], 'legacy link was not removed from the weekly dashboard');
  await page.evaluate((id) => { window.location.hash = '#/explore/' + id }, usBoard);
  await page.reload();
  await page.getByRole('heading', { name: /^数据探索$/ }).waitFor();
  await page.getByRole('button', { name: '饼图', pressed: true }).waitFor();
  await assertConfig();
  const adsBoard = (await saved()).find((item) => item.name.startsWith('亚马逊美国站广告活动周报'));
  assert.ok(adsBoard, 'ads dashboard did not survive restart');
  const adsConfig = (await (await fetch(`${api}/dashboards/${adsBoard.id}`)).json()).config;
  assert.equal(adsConfig.explore_metric, 'clicks');
  await page.goto(`${base}/#/explore/${storefront.id}`);
  await assertAverageChart();
  const storefrontConfig = (await (await fetch(`${api}/dashboards/${storefront.id}`)).json()).config;
  assert.equal(storefrontConfig.explore_metric, 'average_order');
  assert.equal(storefrontConfig.explore_chart, 'bar');
  assert.deepEqual(crashes, []);
  console.log('Chromium confirmed upload, single-period reuse, detail, links, exploration and recovery after restart.');
} finally {
  await browser?.close();
  await stop(vite);
  await stop(server);
  await rm(data, { recursive: true, force: true });
}
