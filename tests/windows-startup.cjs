// Run only on an isolated Windows test machine. Use the original packaged HTML,
// native bridge and embedded worker, without injecting scripts into the page.
const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: sleep } = require('node:timers/promises');
const { chromium } = require('playwright-core');

async function availablePort() {
  const server = net.createServer();
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

async function attach(child, port) {
  const endpoint = 'http://127.0.0.1:' + port;
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    assert.equal(child.exitCode, null, 'LumaSort exited before WebView2 started');
    try {
      const response = await fetch(endpoint + '/json/list', { signal: AbortSignal.timeout(1000) });
      if ((await response.json()).some((target) => target.type === 'page')) {
        return chromium.connectOverCDP(endpoint, { timeout: 15000 });
      }
    } catch {
      // No endpoint until the runtime initializes.
    }
    await sleep(300);
  }
  throw Error('No live WebView2 page found within 60 seconds');
}

async function verifyStartup(page, source) {
  page.setDefaultTimeout(30000);
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const button = (action) => page.locator('[data-act="' + action + '"]');
  await page.getByRole('button', { name: '選擇資料夾', exact: true }).waitFor();
  assert.equal(await page.evaluate(() => typeof window.chrome?.webview?.postMessage), 'function');
  assert.equal(await page.locator('#language').inputValue(), 'zh');
  await page.selectOption('#language', 'en');
  await page.getByRole('button', { name: 'Choose folder', exact: true }).waitFor();
  await button('manual').click();
  await page.fill('#path', source);
  await button('scan').click();
  await page.locator('#layout').waitFor();
  assert.equal(await page.locator('#layout').inputValue(), 'month');
  assert.equal(await page.locator('#repair').isEnabled(), true, 'Missing bundled ExifTool');
  assert.equal(await page.locator('.metric b').first().innerText(), '1');
  assert.equal(await page.locator('dialog[open], [role=alert]').count(), 0);
  assert.deepEqual(errors, []);
}

async function main() {
  assert.equal(process.platform, 'win32');
  const root = path.resolve(process.argv[2]);
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'LumaSort-test-'));
  const source = path.join(temp, '測試圖庫');
  const profile = path.join(temp, 'profile');
  fs.mkdirSync(source);
  fs.mkdirSync(profile);
  execFileSync(path.join(root, 'app', 'python.exe'), [
    '-B',
    '-X',
    'utf8',
    '-c',
    'import sys, pillow_heif; from PIL import Image; Image.new("RGB",(32,32),"blue").save(sys.argv[1])',
    path.join(source, '範例.jpg'),
  ]);
  const port = await availablePort();
  const child = spawn(path.join(root, 'LumaSort.exe'), [], {
    cwd: temp,
    env: {
      ...process.env,
      LOCALAPPDATA: profile,
      WEBVIEW2_USER_DATA_FOLDER: path.join(temp, 'webview'),
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: '--remote-debugging-port=' + port,
    },
    stdio: 'inherit',
  });
  let browser, page;
  try {
    browser = await attach(child, port);
    page = browser.contexts()[0].pages()[0];
    await verifyStartup(page, source);
    assert.equal(child.exitCode, null, 'LumaSort closed during startup test');
    console.log('Native Windows startup, language switch and test photo scan passed.');
  } catch (e) {
    if (page)
      console.error(
        'WebView2 UI:',
        await page
          .locator('body')
          .innerText({ timeout: 3000 })
          .catch(() => '(unavailable)'),
      );
    throw e;
  } finally {
    if (browser) await browser.close().catch(() => {});
    if (child.pid && child.exitCode === null) {
      try {
        execFileSync('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' });
      } catch {
        child.kill();
      }
    }
    fs.rmSync(temp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  }
}
module.exports = { verifyStartup };
if (require.main === module)
  main().catch((e) => {
    console.error(e);
    process.exitCode = 1;
  });
