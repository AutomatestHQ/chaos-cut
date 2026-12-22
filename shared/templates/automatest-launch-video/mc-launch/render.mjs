// Headless Motion Canvas render (any host with Node + Chrome):
//   node render.mjs <project> <pass:back|front|gfx> [name] [fromSec] [toSec]
//   gfx = graphics-only QA pass (back + front composited, stage drift frozen, no presenter): input of the near-static gate.
//   fromSec/toSec render a chunk (chunk-render determinism test).
// Frames land in output/<name>/NNNNNN.png. Set CHROME_BIN if Chrome is not at /usr/bin/google-chrome.
import {createServer} from 'vite';
import puppeteer from 'puppeteer-core';
const [project = 'reveal', pass = 'back', name = project + '-' + pass, from = '0', to = '1e9'] = process.argv.slice(2);
const chrome = process.env.CHROME_BIN || '/usr/bin/google-chrome';
const server = await createServer({ configFile: './vite.config.ts', logLevel: 'error' });
await server.listen();
const port = server.config.server.port;
const browser = await puppeteer.launch({ executablePath: chrome, headless: true, protocolTimeout: 0, args: ['--no-sandbox', '--disable-gpu', '--font-render-hinting=none', '--force-color-profile=srgb'] });
const page = await browser.newPage();
page.on('console', async m => { if (!['error','warn','warning'].includes(m.type()) || m.text().includes('404') || m.text().includes('editor?import')) return; const parts = await Promise.all(m.args().map(a => a.evaluate(v => (v && v.stack) ? v.stack : String(v)).catch(() => '?'))); console.error('[page]', parts.join(' ')); });
page.on('pageerror', e => { console.error('[pageerror]', e.message); process.exit(2); });
await page.goto(`http://localhost:${port}/render.html?project=${project}&pass=${pass}&name=${name}&from=${from}&to=${to}`);
const t0 = Date.now();
await page.waitForFunction('window.__done !== undefined', { timeout: 0, polling: 500 });
const res = await page.evaluate('window.__done');
await new Promise(r => setTimeout(r, 1500));
console.log(JSON.stringify({ project, pass, name, result: res, seconds: (Date.now() - t0) / 1000 }));
await browser.close(); await server.close();
