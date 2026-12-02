// Regenerate the README screenshots against a temporary data directory.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { stat, readdir } from 'node:fs/promises';

const root = fileURLToPath(new URL('../', import.meta.url));
const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require(process.env.LANSHU_PLAYWRIGHT_MODULE);
const images = join(root, 'docs', 'images');
const data = await mkdtemp(join(tmpdir(), 'lanshu-shots-'));
const env = { ...process.env, LANSHU_DATA_DIR: data, LANSHU_API_PORT: '8211' };
const api = 'http://127.0.0.1:8211';
const web = 'http://127.0.0.1:5211';
const kids = [];

function start(executable, args, cwd = root) {
  const child = spawn(executable, args, { cwd, env, stdio: 'ignore', windowsHide: true });
  kids.push(child);
  return child;
}

async function ready(url, child) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    if (child.exitCode !== null) throw new Error('exited before ready: ' + url);
    try {
      if ((await fetch(url, { signal: AbortSignal.timeout(1000) })).ok) return;
    } catch {}
    await delay(250);
  }
  throw new Error('timed out: ' + url);
}

async function executablePath() {
  const browsers = join(process.env.LOCALAPPDATA, 'ms-playwright');
  const exists = (path) => stat(path).then(() => true, () => false);
  for (const entry of (await readdir(browsers).catch(() => [])).filter((e) => e.startsWith('chromium-')).sort().reverse()) {
    const candidate = join(browsers, entry, 'chrome-win64', 'chrome.exe');
    if (await exists(candidate)) return candidate;
  }
  return undefined;
}

try {
  await ready(api + '/api/health', start(process.env.LANSHU_PYTHON, [
    '-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', '8211',
  ]));
  await ready(web, start(process.execPath, [
    'node_modules/vite/bin/vite.js', '--strictPort', '--port', '5211',
  ], join(root, 'frontend')));

  const path = await executablePath();
  const browser = await chromium.launch(path ? { executablePath: path } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 }, deviceScaleFactor: 1 });

  // Dashboard + detail from the weekly demo.
  await page.goto(web + '/#/import');
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText('字段已识别').first().waitFor();
  await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
  await page.getByRole('heading', { name: /^亚马逊美国站商品周报/ }).waitFor();
  await page.getByRole('heading', { name: '子 ASIN 明细' }).waitFor();
  await delay(600);
  await page.screenshot({ path: join(images, 'dashboard.jpg'), fullPage: true, type: 'jpeg', quality: 82 });

  await page.getByRole('button', { name: '硅胶餐垫', exact: true }).first().click();
  await page.getByRole('heading', { name: '硅胶餐垫', exact: true }).waitFor();
  await delay(400);
  await page.screenshot({ path: join(images, 'detail.jpg'), fullPage: true, type: 'jpeg', quality: 82 });

  // Daily sales + inventory, then link them.
  for (const [template, name] of [['亚马逊美国站每日明细', '每日销售'], ['亚马逊美国站每日库存', '每日库存']]) {
    await page.goto(web + '/#/import');
    await page.getByLabel('报表模板').selectOption({ label: template });
    await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
    await page.getByText(/amazon-/).first().waitFor();
    await page.getByRole('button', { name: /保存.*(?:看板|报表)|生成看板/ }).click();
    await page.getByRole('heading', { name: new RegExp('^' + template) }).waitFor();
  }
  await page.getByRole('button', { name: /^关联「亚马逊美国站每日明细/ }).click();
  await page.getByText(/与销售额联动/).waitFor();
  await page.locator('[data-chart-label$="联动折线图"]').first().locator('canvas').first().waitFor();
  await delay(800);
  await page.screenshot({ path: join(images, 'linked.jpg'), fullPage: true, type: 'jpeg', quality: 82 });

  // Report library with both periods stored.
  await page.goto(web + '/#/import');
  await page.getByRole('button', { name: /使用(?:示例|模拟)数据/ }).click();
  await page.getByText('字段已识别').first().waitFor();
  await page.getByText('存入报表库（可选）').click();
  await page.getByRole('button', { name: '存入本期报表' }).click();
  await page.getByRole('button', { name: '本期已存入' }).waitFor();
  await page.getByRole('button', { name: '存入对照期报表' }).click();
  await page.getByRole('button', { name: '对照期已存入' }).waitFor();
  await page.getByRole('navigation').getByRole('link', { name: '报表库', exact: true }).click();
  await page.getByRole('heading', { name: '用两份报表生成看板' }).waitFor();
  await delay(400);
  await page.screenshot({ path: join(images, 'library.jpg'), fullPage: true, type: 'jpeg', quality: 82 });

  await browser.close();
  console.log('screenshots written to', images);
} finally {
  for (const kid of kids) {
    if (kid.exitCode === null) {
      const exited = once(kid, 'exit');
      kid.kill();
      await exited;
    }
  }
}
