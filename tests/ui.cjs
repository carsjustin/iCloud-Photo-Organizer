// Run with Node, Playwright and Chromium. Model the WebView2 message transport
// and system pickers. All library actions use the real local worker.
const fs = require('node:fs'),
  os = require('node:os'),
  path = require('node:path');
const { spawn, execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'lumasort-'));
const input = path.join(root, '原始資料'),
  out = path.join(root, 'output');
fs.mkdirSync(input);
fs.mkdirSync(out);
const py = process.env.PYTHON || 'python3';
execFileSync(py, [
  '-c',
  `import sys, pathlib
from PIL import Image
folder=pathlib.Path(sys.argv[1])
rows=['imgName,originalCreationDate,favorite,hidden']
for i in range(33):
    name=f"山景 {i}.jpg"
    Image.new("RGB",(640,480),(20+i*6,155,218)).save(folder/name)
    rows.append(f"{name},2023-0{1 if i<30 else 2}-12T03:30:00Z,yes,{'yes' if i==0 else 'no'}")
(folder/'Photo Details.csv').write_text('\\n'.join(rows),encoding='utf8')`,
  input,
]);
// UI_WINE_APP points at the extracted app directory for a Windows worker test.
const win = process.env.UI_WINE_APP;
const workerPath = (local) => (win ? 'Z:' + local : local);
const worker = spawn(
  win ? 'wine64' : py,
  [
    ...(win ? ['python.exe', '-B', '-X', 'utf8'] : []),
    '-u',
    '-c',
    'import desktop,sys;desktop.appdata=lambda:desktop.Path(sys.argv[1]);desktop.serve()',
    workerPath(root),
  ],
  { cwd: win || process.cwd(), stdio: ['pipe', 'pipe', 'inherit'] },
);
let browser;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
    args: ['--no-sandbox'],
  });
  const p = await browser.newPage({ viewport: { width: 1080, height: 710 } });
  p.setDefaultTimeout(win ? 45000 : 15000);
  const errors = [];
  p.on('pageerror', (e) => {
    errors.push(e);
    console.error(e);
  });
  p.on('console', (m) => {
    if (m.type() === 'error') console.error(m.text());
  });
  function respond(msg) {
    return p.evaluate((o) => window.receive(o), msg);
  }
  require('node:readline')
    .createInterface({ input: worker.stdout })
    .on('line', (line) => respond(JSON.parse(line)));
  // Keep the lookup of window.chrome.webview at call time, like go-webview2.
  // A direct stub of nativeSend misses collisions with the host's globals.
  let initializations = 0;
  await p.exposeFunction('hostPost', async (message) => {
    const {
      method,
      params: [secret, body],
    } = JSON.parse(message);
    assert.equal(method, 'nativeSend');
    assert.equal(secret, '__SESSION_KEY__');
    const { id, cmd, params } = JSON.parse(body);
    if (cmd === 'init') initializations++;
    if (cmd === 'pick')
      await respond({
        id,
        result: workerPath(
          params.title.includes('儲存') || params.title.includes('destination') ? out : input,
        ),
      });
    else worker.stdin.write(body + '\n');
  });
  const file = process.env.UI_HTML || (win && path.join(win, 'index.html'));
  const html = file
    ? fs.readFileSync(file, 'utf8')
    : execFileSync(py, ['build.py', '--html'], { encoding: 'utf8' });
  await p.evaluate(() => {
    window.originalChrome = window.chrome;
    window.chrome.webview = { postMessage: window.hostPost };
    window.external = { invoke: (s) => window.chrome.webview.postMessage(s) };
    window.nativeSend = async (...params) =>
      window.external.invoke(JSON.stringify({ method: 'nativeSend', params }));
  });
  await p.setContent(html);
  assert.equal(
    await p.evaluate(() => window.chrome === window.originalChrome),
    true,
    'The page replaced the WebView2 window.chrome object',
  );
  const click = (action) =>
    p
      .locator('[data-act=' + action + ']')
      .last()
      .click();
  async function shot(name) {
    if (process.env.SHOTS) await p.screenshot({ path: path.join(process.env.SHOTS, name + '.png') });
  }
  await p.waitForSelector('.hero');
  assert.equal(initializations, 1);
  await shot('start');
  await p.selectOption('#language', 'en');
  await p.waitForSelector('text=Choose folder');
  await shot('start-en');
  await p.selectOption('#language', 'zh');
  await p.waitForSelector('text=選擇資料夾');
  await click('pickSource');
  await p.waitForSelector('#meter');
  await shot('progress');
  await click('pickDest');
  await p.waitForSelector('[data-act=run]:enabled');
  await shot('options');
  await p.check('#rename');
  await click('run');
  await p.waitForSelector('.success');
  await shot('done');
  await click('gallery');
  await p.waitForSelector('.tile img');
  await p.selectOption('#folder', '1');
  await p.waitForSelector('.tile img');
  await click('next');
  await p.waitForSelector('.tile img');
  assert.equal(await p.locator('.tile').count(), 5);
  await p.locator('.tile').first().click();
  await p.waitForSelector('dialog.preview img');
  await click('close');
  await click('stats');
  await p.waitForSelector('table');
  await shot('stats');
  await click('askVerify');
  await click('verify');
  await p.waitForSelector('text=副本驗證完成');
  await click('reset');
  await click('confirmReset');
  await p.waitForSelector('.hero');
  // A missing bridge or an unresponsive worker must not leave a blank window.
  const recovery = await browser.newPage();
  await recovery.clock.install();
  await recovery.setContent(html);
  const retry = recovery.locator('[data-act=retry]');
  await retry.waitFor({ state: 'visible' });
  assert.match(await recovery.locator('[role=alert]').innerText(), /NO_DESKTOP_BRIDGE/);
  await recovery.evaluate(() => {
    window.nativeSend = async () => {};
  });
  await retry.click();
  await recovery.clock.fastForward(21000);
  await retry.waitFor({ state: 'visible' });
  assert.match(await recovery.locator('[role=alert]').innerText(), /INIT_TIMEOUT/);
  await recovery.evaluate(() => {
    window.nativeSend = async (_, payload) => {
      const { id } = JSON.parse(payload);
      window.receive({ id, result: { phase: 'welcome', lang: 'zh', zones: ['UTC'], exif: true } });
    };
  });
  await retry.click();
  await recovery.waitForSelector('.hero');
  await recovery.close();
  assert.deepEqual(errors, []);
  console.log('UI smoke test passed');
})()
  .catch((e) => {
    console.error(e);
    process.exitCode = 1;
  })
  .finally(async () => {
    worker.stdin.end();
    if (browser) await browser.close();
    fs.rmSync(root, { recursive: true, force: true });
  });
