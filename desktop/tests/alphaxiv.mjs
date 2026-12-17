// End-to-end check of the alphaXiv tab against the live alphaXiv site.
// Usage: npm run build && node tests/alphaxiv.mjs   (needs network access and uv)
import { _electron as electron } from 'playwright';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const dataDir = process.env.PAPERCRAFT_TEST_DATA || mkdtempSync(join(tmpdir(), 'papercraft-alphaxiv-'));
const folder = join(dataDir, 'library');
const shots = process.env.PAPERCRAFT_SHOTS || join(dataDir, 'shots');
mkdirSync(folder, { recursive: true });
mkdirSync(shots, { recursive: true });

// A stand-in for the arXiv PDF: the arXiv stamp on page one is what identifies it.
execFileSync(
  'uv',
  [
    'run',
    '--project',
    resolve('..'),
    'python',
    '-c',
    `
import sys
from reportlab.pdfgen.canvas import Canvas
c = Canvas(sys.argv[1])
c.setTitle("Attention Is All You Need")
c.setAuthor("Ashish Vaswani; Noam Shazeer")
for page in range(3):
    t = c.beginText(50, 780)
    t.setFont("Helvetica", 12)
    t.textLine("Attention Is All You Need")
    if page == 0:
        t.textLine("arXiv:1706.03762v7 [cs.CL] 2 Aug 2023")
        t.textLine("Abstract")
        t.textLine("The dominant sequence transduction models are based on recurrent networks.")
    t.textLine(f"Page {page + 1}")
    c.drawText(t)
    c.showPage()
c.save()
`,
    join(folder, 'attention.pdf'),
  ],
  { stdio: 'inherit' },
);

const app = await electron.launch({ args: ['.', `--data-dir=${dataDir}`, `--folder=${folder}`] });
const errors = [];
// Runs in alphaXiv's page through the main process; the test never adds code to the app.
const guest = (script) =>
  app.evaluate(async ({ webContents }, source) => {
    const view = webContents.getAllWebContents().find((w) => w.getType() === 'webview');
    return view ? view.executeJavaScript(source) : null;
  }, script);
const until = async (label, check, timeout = 45000) => {
  const started = Date.now();
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() - started > timeout) throw new Error(`Timed out waiting for ${label}`);
    await new Promise((r) => setTimeout(r, 400));
  }
};

try {
  const page = await app.firstWindow();
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  await page.setViewportSize({ width: 1440, height: 900 }).catch(() => {});
  // Playwright's screenshots draw the alphaXiv view at the wrong scale; the window's own capture is accurate.
  const shot = async (name) => {
    await page.waitForTimeout(250);
    const png = await app.evaluate(async ({ BrowserWindow }) =>
      (await BrowserWindow.getAllWindows()[0].webContents.capturePage()).toPNG().toString('base64'),
    );
    writeFileSync(join(shots, `${name}.png`), Buffer.from(png, 'base64'));
  };
  await app.evaluate(({ shell }) => {
    globalThis.opened = [];
    shell.openExternal = async (url) => void globalThis.opened.push(url);
  });

  await page.waitForSelector('.entry', { timeout: 30000 });
  await page.locator('.entry').first().click();
  await page.waitForSelector('.overview h1');
  await page.locator('.toolbar').getByRole('button', { name: 'alphaXiv' }).click();
  await page.waitForSelector('.alphaxiv webview', { timeout: 30000 });
  await page.waitForSelector('.alphaxiv-id:has-text("1706.03762")');
  await until('alphaXiv PDF pages', () =>
    guest(`location.pathname === '/pdf/1706.03762' && document.querySelectorAll('.page[data-page-number] .textLayer span').length > 20`),
  );
  // alphaXiv's built-in AI assistant must be closed and hidden by default.
  await until('alphaXiv assistant closed', () =>
    guest(`(() => {
      const panel = document.getElementById('workspace-panel');
      if (!panel) return true;
      const open = panel.getAttribute('aria-label') === 'Paper workspace';
      const panelHidden = getComputedStyle(panel).display === 'none';
      const askBtn = document.querySelector('button[aria-label="Ask the assistant"]');
      const btnHidden = !askBtn || getComputedStyle(askBtn).display === 'none' || askBtn.getBoundingClientRect().width === 0;
      return !open && panelHidden && btnHidden;
    })()`),
  );
  await page.waitForSelector('.reader-tools:has-text("p. 1")', { timeout: 5000 });
  await page.waitForTimeout(800);
  await shot('alphaxiv');

  // Non-AI workspace features like Skim still open, and closing keeps Assistant hidden.
  await guest(`document.querySelector('button[aria-label="Skim"]')?.click()`);
  await until('Skim panel visible', () =>
    guest(`(() => {
      const panel = document.getElementById('workspace-panel');
      const title = document.getElementById('workspace-title')?.textContent?.trim();
      return panel && title === 'Skimming' && getComputedStyle(panel).display !== 'none';
    })()`),
  );
  await guest(`document.querySelector('#workspace-panel button[aria-label="Close"]')?.click()`);
  await until('Skim panel closed and Assistant button still hidden', () =>
    guest(`(() => {
      const panel = document.getElementById('workspace-panel');
      return !panel || getComputedStyle(panel).display === 'none';
    })()`),
  );

  // Select a word in alphaXiv's reader with real input; only Papercraft's actions appear (not alphaXiv's Ask AI bar).
  const select = async () => {
    const rect = await guest(`(() => {
      const span = [...document.querySelectorAll('.page[data-page-number="1"] .textLayer span')].find((s) => /^[A-Za-z]{7,}$/.test(s.textContent.trim().split(/\\s+/)[0] ?? ''));
      span.scrollIntoView({ block: 'center' });
      const r = span.getBoundingClientRect();
      return { x: r.left + Math.min(20, r.width / 4), y: r.top + r.height / 2 };
    })()`);
    await page.waitForTimeout(300);
    const box = await page.locator('.alphaxiv webview').boundingBox();
    await page.mouse.dblclick(box.x + rect.x, box.y + rect.y);
    await page.waitForSelector('.selection-pop', { timeout: 8000 });
    return { box, rect };
  };
  await select();
  assert.equal(
    await guest(`(() => {
      const pop = document.querySelector('[data-selection-composer], [aria-label="Selection draft"]');
      return !pop || getComputedStyle(pop).display === 'none';
    })()`),
    true,
    'alphaXiv selection AI bar should be hidden',
  );
  await shot('alphaxiv-selection');
  await page.locator('.selection-pop').getByRole('button', { name: 'Add to chat' }).click();
  await page.waitForSelector('.side .quote-card:has-text("p. 1")');
  await shot('alphaxiv-chat');

  await select();
  await page.locator('.selection-pop').getByRole('button', { name: /Side chat/ }).click();
  await page.waitForSelector('.side-chat .quote-card:has-text("p. 1")');
  await shot('alphaxiv-side-chat');
  await page.keyboard.press('Escape');

  await select();
  await page.locator('.selection-pop').getByRole('button', { name: /Explain/ }).click();
  await page.waitForSelector('.side-chat .quote-card:has-text("p. 1")');
  assert.match(await page.locator('.side-chat .composer textarea').inputValue(), /Explain this passage/i);
  await page.keyboard.press('Escape');

  // Switching to the PDF tab and back keeps the alphaXiv webview mounted without reloading.
  await guest(`window.__pcAlive = 42`);
  const { box, rect } = await select();
  await page.mouse.click(box.x + rect.x, box.y + rect.y, { button: 'right' });
  await page.waitForSelector('.popover :text("Explain with AI")');
  await shot('alphaxiv-menu');
  await page.locator('.popover').getByRole('menuitem', { name: /Show page 1 in the PDF tab/ }).click();
  await page.waitForSelector('.pdfViewer .page canvas', { timeout: 30000 });
  await page.locator('.toolbar').getByRole('button', { name: 'alphaXiv' }).click();
  await page.waitForSelector('.alphaxiv webview');
  assert.equal(await guest(`window.__pcAlive`), 42, 'alphaXiv webview should stay mounted across tab switches');

  // Manual arXiv override and Reset to automatic both work from the arXiv ID chip.
  await page.locator('.alphaxiv-id').click();
  await page.locator('.popover').getByRole('menuitem', { name: /Change arXiv paper/ }).click();
  await page.locator('.modal input').fill('1810.04805');
  await page.locator('.modal button[type="submit"]').click();
  await page.waitForSelector('.alphaxiv-id:has-text("1810.04805")', { timeout: 10000 });
  await until('relinked paper', () => guest(`location.pathname === '/pdf/1810.04805'`));
  await page.locator('.alphaxiv-id').click();
  await page.locator('.popover').getByRole('menuitem', { name: /Reset to automatic/ }).click();
  await page.waitForSelector('.alphaxiv-id:has-text("1706.03762")', { timeout: 10000 });
  await until('reset paper', () => guest(`location.pathname === '/pdf/1706.03762' && document.querySelectorAll('.page[data-page-number]').length > 0`));

  // Links to other sites or other alphaXiv papers leave for the browser instead of taking over the tab.
  await guest(`location.href = 'https://example.com/elsewhere'`);
  await guest(`window.open('https://github.com/tensorflow/tensor2tensor')`);
  await guest(`(() => { const a = document.createElement('a'); a.href = '/abs/1409.0473'; document.body.appendChild(a); a.click(); a.remove(); })()`);
  await until('external links', () => app.evaluate(() => globalThis.opened.length >= 3));
  assert.match(await guest('location.href'), /alphaxiv\.org\/pdf\/1706\.03762/);
  assert.deepEqual(await app.evaluate(() => globalThis.opened), [
    'https://example.com/elsewhere',
    'https://github.com/tensorflow/tensor2tensor',
    'https://www.alphaxiv.org/abs/1409.0473',
  ]);

  // Dark Papercraft themes ask alphaXiv for its dark theme.
  assert.equal(await guest(`matchMedia('(prefers-color-scheme: dark)').matches`), false);
  await page.locator('.rail').getByRole('button', { name: /^Settings/ }).click();
  await page.getByRole('button', { name: /Night/ }).click();
  await page.locator('.rail').getByRole('button', { name: /^Library/ }).click();
  await page.locator('.entry').first().click();
  await page.locator('.toolbar').getByRole('button', { name: 'alphaXiv' }).click();
  await page.waitForSelector('.alphaxiv webview');
  await until('dark alphaXiv', () => guest(`matchMedia('(prefers-color-scheme: dark)').matches && document.querySelectorAll('.page[data-page-number]').length > 0`));
  await page.waitForTimeout(2500);
  await shot('alphaxiv-night');
  await page.locator('.rail').getByRole('button', { name: /^Settings/ }).click();
  await page.getByRole('button', { name: /Still/ }).click();

  const real = errors.filter((e) => !/Autofill|DevTools|Electron Security Warning/.test(e));
  assert.deepEqual(real, [], 'no renderer errors');
  console.log('alphaXiv e2e passed; screenshots in', shots);
} catch (error) {
  const [window] = app.windows();
  await window?.screenshot({ path: join(shots, 'failure.png') }).catch(() => {});
  console.error('renderer errors:', errors);
  throw error;
} finally {
  await app.close();
}
