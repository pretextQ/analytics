// Regenerate the README screenshots against a temporary data directory.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, mkdtemp, readdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require(process.env.LANSHU_PLAYWRIGHT_MODULE ?? 'playwright');
const images = resolve(process.env.LANSHU_SHOTS_DIR ?? join(root, 'docs', 'images'));
const host = '127.0.0.1';
const apiPort = 8211;
const webPort = 5211;
const api = `http://${host}:${apiPort}/api`;
const web = `http://${host}:${webPort}`;
await Promise.all([checkPort(apiPort), checkPort(webPort)]);
const data = await mkdtemp(join(tmpdir(), 'lanshu-shots-'));
const env = { ...process.env, LANSHU_DATA_DIR: data, LANSHU_API_PORT: String(apiPort) };
const kids = [];
const screenshots = new Map();
let browser;

async function checkPort(port) {
  const probe = createServer().listen(port, host);
  await once(probe, 'listening');
  await new Promise((resolve, reject) => probe.close(error => error ? reject(error) : resolve()));
}

function start(executable, args, cwd = root) {
  const child = spawn(executable, args, { cwd, env, stdio: 'inherit', windowsHide: true });
  kids.push(child);
  return child;
}

async function stop(child) {
  if (child.pid && child.exitCode === null && child.signalCode === null) {
    const exited = once(child, 'exit');
    child.kill();
    await exited;
  }
}

async function ready(url, child) {
  await once(child, 'spawn');
  for (let attempt = 0; attempt < 120; attempt += 1) {
    if (child.exitCode !== null || child.signalCode !== null) throw new Error('exited before ready: ' + url);
    try {
      if ((await fetch(url, { signal: AbortSignal.timeout(1000) })).ok) return;
    } catch {}
    await delay(250);
  }
  throw new Error('timed out: ' + url);
}

async function executablePath() {
  if (process.env.LANSHU_CHROME) return process.env.LANSHU_CHROME;
  const exists = (path) => stat(path).then(() => true, () => false);
  const expected = chromium.executablePath();
  if (await exists(expected)) return expected;
  if (!process.env.LOCALAPPDATA) return undefined;
  const browsers = join(process.env.LOCALAPPDATA, 'ms-playwright');
  for (const entry of (await readdir(browsers).catch(() => [])).filter((e) => e.startsWith('chromium-')).sort().reverse()) {
    const candidate = join(browsers, entry, 'chrome-win64', 'chrome.exe');
    if (await exists(candidate)) return candidate;
  }
  return undefined;
}

async function openDemo(page, template, name) {
  await page.goto(web + '/#/import');
  await page.getByLabel('报表模板').selectOption({ label: template });
  await page.getByRole('button', { name: '使用示例数据' }).click();
  await page.getByRole('heading', { name: '确认报表' }).waitFor();
  if (name) await page.getByLabel('看板名称').fill(name);
  await page.getByRole('button', { name: '保存并生成看板' }).click();
  await page.getByRole('heading', { level: 1, name: new RegExp('^' + template) }).waitFor();
}

async function importBatch(template, filename, start) {
  const end = new Date(Date.parse(start) + 6 * 86_400_000).toISOString().slice(0, 10);
  const body = await readFile(join(root, 'samples', filename));
  const form = new FormData();
  form.set('template', template);
  form.set('start', start);
  form.set('end', end);
  form.set('file', new Blob([body], { type: 'text/csv' }), filename);
  const response = await fetch(api + '/batches/import', { method: 'POST', body: form });
  if (!response.ok) throw new Error(`${filename}: ${await response.text()}`);
  return (await response.json()).id;
}

async function capture(target, name, options = {}) {
  const image = await target.screenshot({ type: 'jpeg', quality: 82, animations: 'disabled', ...options });
  screenshots.set(name + '.jpg', image);
}

try {
  await ready(api + '/health', start(process.env.LANSHU_PYTHON ?? 'python', [
    '-m', 'uvicorn', 'backend.main:app', '--host', host, '--port', String(apiPort),
  ]));
  await ready(web, start(process.execPath, [
    'node_modules/vite/bin/vite.js', '--strictPort', '--port', String(webPort),
  ], join(root, 'frontend')));

  const path = await executablePath();
  browser = await chromium.launch(path ? { executablePath: path } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 }, deviceScaleFactor: 1 });
  const weekly = '亚马逊美国站商品周报';
  const storefront = '独立站 SKU 销售日报';
  const daily = '亚马逊美国站每日明细';
  const stock = '亚马逊美国站每日库存';

  // Dashboard + detail from the weekly demo.
  await openDemo(page, weekly);
  const product = page.getByRole('table').getByRole('button', { name: '硅胶餐垫', exact: true });
  await product.waitFor();
  await page.locator('[data-chart-label$="构成环形图"] canvas').first().waitFor();
  await capture(page, 'dashboard', { fullPage: true });
  await product.click();
  await page.getByRole('heading', { name: '硅胶餐垫', exact: true }).waitFor();
  await capture(page, 'detail', { fullPage: true });

  await openDemo(page, storefront);
  await page.getByText('$29.15', { exact: true }).first().waitFor();
  await page.locator('[data-chart-label$="趋势折线图"] canvas').first().waitFor();
  await page.getByRole('table').getByRole('button').first().waitFor();
  await capture(page, 'storefront', { fullPage: true });

  // Daily sales + inventory, then link them.
  await openDemo(page, daily, daily);
  await openDemo(page, stock, stock);
  await page.getByRole('button', { name: new RegExp('^关联「' + daily) }).click();
  await page.getByText(/共 21 个匹配点/).waitFor();
  await page.getByLabel('查看子 ASIN').selectOption('B0DEMO1001');
  await page.locator('[data-chart-label^="B0DEMO1001的"][data-chart-label$="联动折线图"] canvas').first().waitFor();
  await capture(page, 'linked', { fullPage: true });

  const weeks = ['2026-10-19', '2026-10-26', '2026-11-02', '2026-11-09', '2026-11-16', '2026-11-23'];
  const weeklyBatches = new Map();
  for (const start of weeks) {
    weeklyBatches.set(start, await importBatch('amazon-us-sales-traffic-v1', `amazon-week-${start}.csv`, start));
  }
  await importBatch('storefront-sku-daily-v1', 'storefront-current.csv', '2026-11-23');
  await importBatch('storefront-sku-daily-v1', 'storefront-previous.csv', '2026-11-16');

  const current = weeklyBatches.get('2026-11-23');
  await page.goto(web + '/#/library/' + current);
  await page.reload();
  await page.getByRole('heading', { name: '亚马逊美国站', exact: true }).waitFor();
  await page.getByRole('heading', { name: '独立站与自营渠道', exact: true }).waitFor();
  assert.equal(await page.getByLabel('本期报表').inputValue(), current);
  await page.getByLabel('对照期报表').selectOption(weeklyBatches.get('2026-11-16'));
  await capture(page, 'library', { fullPage: true });

  const trendHeading = page.getByRole('heading', { name: '多期趋势', exact: true });
  const trend = page.locator('section.card').filter({ has: trendHeading });
  await trend.getByLabel('结束周期').selectOption(current);
  await trend.getByLabel('指标').selectOption({ label: '销售额' });
  await trend.getByLabel('对比基期').selectOption('first');
  await trend.getByRole('button', { name: '近 4 期' }).click();
  await trend.getByRole('button', { name: '查看趋势' }).click();
  await trend.locator('[data-chart-label="多期趋势折线图"] canvas').first().waitFor();
  assert.match(await trend.locator('.trend-summary').innerText(), /4 个周期\s+2026-11-02 至 2026-11-29/);
  assert.equal(await trend.locator('tbody tr').count(), 4);
  await capture(trend, 'trend');

  await mkdir(images, { recursive: true });
  await Promise.all([...screenshots].map(([name, image]) => writeFile(join(images, name), image)));
  console.log('screenshots written to', images);
} finally {
  try {
    await Promise.all([browser?.close(), ...kids.map(stop)]);
  } finally {
    await rm(data, { recursive: true, force: true });
  }
}
