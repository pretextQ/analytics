import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require(process.env.LANSHU_PLAYWRIGHT_MODULE ?? 'playwright');
const base = 'http://127.0.0.1:5173';
const api = 'http://127.0.0.1:8000/api';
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
  server = start(python, ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', '8000']);
  await ready(`${api}/health`, server);
}

async function saved() {
  const response = await fetch(`${api}/dashboards`);
  assert.ok(response.ok);
  return (await response.json()).dashboards;
}

try {
  await startApi();
  vite = start(process.execPath, ['node_modules/vite/bin/vite.js', '--strictPort'], join(root, 'frontend'));
  await ready(base, vite);
  browser = await chromium.launch({ executablePath: process.env.LANSHU_CHROME });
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
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText(/amazon-us-current\.csv/).first().waitFor();
  assert.equal((await saved()).length, 0, 'Preview wrote a dashboard');
  assert.deepEqual(await readdir(data), [], 'Preview wrote local data');
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: '亚马逊商品周报' }).waitFor();
  await page.getByText(/示例数据|模拟数据/).first().waitFor();
  await page.getByText('$5,399.16', { exact: true }).first().waitFor();
  const boards = await saved();
  assert.equal(boards.length, 1);
  await page.getByRole('table').getByRole('button', { name: '桌面理线夹', exact: true }).click();
  await page.getByRole('heading', { name: /两期指标对比/ }).waitFor();
  await page.getByText(/至少一期商品会话数为 0/).waitFor();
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
  await stop(server);
  await startApi();
  await page.reload();
  await page.getByRole('heading', { name: /^数据探索$/ }).waitFor();
  await page.getByRole('button', { name: '饼图', pressed: true }).waitFor();
  await assertConfig();
  assert.deepEqual(crashes, []);
  console.log('Chromium confirmed upload errors, previews, save, product detail, exploration and recovery after restart.');
} finally {
  await browser?.close();
  await stop(vite);
  await stop(server);
  await rm(data, { recursive: true, force: true });
}
