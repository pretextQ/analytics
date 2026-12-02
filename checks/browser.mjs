import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readdir, rm, stat } from 'node:fs/promises';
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
const env = { ...process.env, LANSHU_DATA_DIR: data };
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
  page.on('pageerror', (error) => crashes.push(error.message));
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
  await page.getByText(/至少一期商品会话数为 0/).waitFor();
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

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站广告活动周报' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-ads-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站广告活动周报/ }).waitFor();
  await page.getByText(/广告花费/).first().waitFor();
  await page.getByText(/ACOS/).first().waitFor();
  await page.getByRole('heading', { name: /广告活动 明细/ }).waitFor();
  assert.equal((await saved()).length, 2, 'ads dashboard was not saved');
  await page.getByRole('link', { name: '数据探索' }).click();
  await page.getByRole('button', { name: '点击量' }).click();
  await page.waitForResponse((response) => response.url().endsWith('/config') && response.ok());
  await page.getByRole('navigation').getByRole('link', { name: '分析看板', exact: true }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站广告活动周报/ }).waitFor();

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站每日明细' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-daily-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站每日明细/ }).waitFor();
  await page.getByText(/每日趋势/).first().waitFor();
  await page.locator('[data-chart-label="按日期的销售额趋势折线图"]').waitFor();
  assert.equal((await saved()).length, 3, 'daily dashboard was not saved');

  await page.getByRole('navigation').getByRole('link', { name: '导入 CSV', exact: true }).click();
  await page.getByLabel('报表模板').selectOption({ label: '亚马逊美国站每日库存' });
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-inventory-current\.csv/).first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站每日库存/ }).waitFor();
  assert.equal((await saved()).length, 4, 'inventory dashboard was not saved');

  const linkButton = page.getByRole('button', { name: /^关联「亚马逊美国站每日明细/ });
  await linkButton.click();
  await page.getByRole('heading', { name: /报表关联|·/ }).first().waitFor();
  await page.getByText(/销售与库存联动/).waitFor();
  await page.locator('[data-chart-label$="的销售与库存联动折线图"]').first().waitFor();
  await page.getByText(/共 21 个匹配点/).waitFor();

  const usBoard = boards[0].id;
  await page.evaluate((id) => { window.location.hash = '#/dashboard/' + id }, usBoard);
  await page.getByRole('heading', { name: '重命名核对', exact: true }).waitFor();

  await stop(server);
  await startApi();
  await page.evaluate((id) => { window.location.hash = '#/explore/' + id }, usBoard);
  await page.reload();
  await page.getByRole('heading', { name: /^数据探索$/ }).waitFor();
  await page.getByRole('button', { name: '饼图', pressed: true }).waitFor();
  await assertConfig();
  const adsBoard = (await saved()).find((item) => item.name.startsWith('亚马逊美国站广告活动周报'));
  assert.ok(adsBoard, 'ads dashboard did not survive restart');
  const adsConfig = (await (await fetch(`${api}/dashboards/${adsBoard.id}`)).json()).config;
  assert.equal(adsConfig.explore_metric, 'clicks');
  assert.deepEqual(crashes, []);
  console.log('Chromium confirmed upload errors, previews, save, product detail, exploration and recovery after restart.');
} finally {
  await browser?.close();
  await stop(vite);
  await stop(server);
  await rm(data, { recursive: true, force: true });
}
