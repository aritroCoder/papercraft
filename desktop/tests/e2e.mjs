// End-to-end check of the built app against a real folder of PDFs.
// Usage: PAPERCRAFT_TEST_FOLDER=/path/to/pdfs node tests/e2e.mjs
import { _electron as electron } from 'playwright';
import assert from 'node:assert/strict';
import { cpSync, mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const source = process.env.PAPERCRAFT_TEST_FOLDER;
if (!source) throw new Error('Set PAPERCRAFT_TEST_FOLDER to a folder with a few PDFs.');
const dataDir = process.env.PAPERCRAFT_TEST_DATA || mkdtempSync(join(tmpdir(), 'papercraft-e2e-'));
// The test saves annotations into a PDF, so it works on copies.
const folder = join(dataDir, 'library');
cpSync(source, folder, { recursive: true });
const shots = process.env.PAPERCRAFT_SHOTS || join(dataDir, 'shots');
mkdirSync(shots, { recursive: true });

const app = await electron.launch({ args: ['.', `--data-dir=${dataDir}`, `--folder=${folder}`] });
const errors = [];
try {
  const page = await app.firstWindow();
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  await page.setViewportSize({ width: 1440, height: 900 }).catch(() => {});
  const shot = (name) => page.screenshot({ path: join(shots, `${name}.png`) });
  const t0 = Date.now();
  await page.waitForSelector('.entry', { timeout: 30000 });
  console.log('library visible after', Date.now() - t0, 'ms');
  await page.waitForFunction(() => !document.querySelector('.status .busy') || document.querySelectorAll('.thumb img').length > 2, null, { timeout: 60000 });
  await page.waitForTimeout(800);
  await shot('library');

  // No bookmark or Saved controls anywhere.
  assert.equal(await page.locator('text=Saved').count(), 0, 'Saved navigation should be gone');

  // Search filters the list.
  await page.fill('#search', 'diffusion');
  assert.equal(await page.locator('.entry').count(), 1);
  await page.fill('#search', '');

  // Tags: create from the overview tag picker and filter by it.
  // Clicking a paper opens its overview in the one right-hand panel, which Ask Anything replaces.
  await page.locator('.entry').first().click();
  await page.waitForSelector('.side .overview h1');
  const addSelection = page.getByRole('button', { name: 'Add selection to chat' });
  if (await page.locator('.overview .abstract').count()) {
    assert.equal(await addSelection.count(), 0, 'abstract quoting needs a selection');
    await page.locator('.overview .abstract').click({ clickCount: 3 });
    await addSelection.click();
    await page.waitForSelector('.side .quote-card');
    await page.locator('.entry').first().click();
    await page.waitForSelector('.side .overview h1');
  }
  await page.locator('.toolbar .ask').click();
  await page.waitForSelector('.side .overview', { state: 'detached' });
  await page.locator('.entry').first().click();
  await page.waitForSelector('.side .overview h1');
  assert.equal(await page.locator('.side').count(), 1, 'one side panel');
  await page.getByRole('button', { name: /Add tags|Edit tags/ }).first().click();
  await page.fill('.popover input', 'Transformers');
  await page.keyboard.press('Enter');
  await page.waitForSelector('.overview .badge');
  await page.keyboard.press('Escape');
  await shot('overview');

  // The side panel previews the paper in a modal; the full-page overview opens the reader.
  await page.locator('.side').getByRole('button', { name: /Read paper|Resume on page/ }).click();
  await page.waitForSelector('.modal .preview .pdfViewer .page canvas', { timeout: 30000 });
  await page.keyboard.press('Escape');
  await page.waitForSelector('.modal', { state: 'detached' });
  await page.getByRole('button', { name: 'Open full page' }).click();

  // Reader: render, draw, undo/redo, save into the PDF.
  await page.getByRole('button', { name: /Read paper|Resume on page/ }).click();
  await page.waitForSelector('.pdfViewer .page canvas', { timeout: 30000 });
  await page.waitForSelector('.textLayer span', { timeout: 30000 });
  await page.waitForTimeout(500);
  const before = await page.locator('.ink-layer path').count();
  await page.keyboard.press('p');
  const box = await page.locator('.pdfViewer .page').first().boundingBox();
  await page.mouse.move(box.x + 120, box.y + 200);
  await page.mouse.down();
  for (let i = 0; i < 12; i++) await page.mouse.move(box.x + 120 + i * 15, box.y + 200 + (i % 3) * 6);
  await page.mouse.up();
  assert.equal(await page.locator('.ink-layer path').count(), before + 1, 'pen stroke drawn');
  await page.keyboard.press('Control+z');
  assert.equal(await page.locator('.ink-layer path').count(), before, 'undo removes stroke');
  await page.keyboard.press('Control+Shift+z');
  assert.equal(await page.locator('.ink-layer path').count(), before + 1, 'redo restores stroke');
  await page.keyboard.press('Escape');
  await page.keyboard.press('Control+f');
  await page.fill('#find-input', 'attention');
  await page.waitForFunction(() => /of \d+/.test(document.querySelector('.findbar .tiny')?.textContent ?? ''), null, { timeout: 15000 });
  await shot('reader');
  await page.keyboard.press('Escape');
  await page.locator('button', { hasText: 'Save •' }).click();
  await page.waitForSelector('text=Annotations saved into the PDF', { timeout: 20000 });
  await page.waitForSelector('.ink-layer path', { timeout: 20000 });

  // Select text and attach it to chat.
  const span = page.locator('.textLayer span').filter({ hasText: /[A-Za-z]{6,}/ }).nth(3);
  await span.dblclick();
  await page.waitForSelector('.selection-pop', { timeout: 5000 });
  await page.getByRole('button', { name: 'Add to chat' }).click();
  await page.waitForSelector('.quote-card');
  await page.fill('.composer textarea', 'What problem does this paper solve?');
  await shot('reader-chat');
  await page.keyboard.press('Enter');
  await page.waitForSelector('text=Add a Bedrock connection', { timeout: 10000 });

  // Notes with a page link.
  await page.locator('.toolbar').getByRole('button', { name: 'Notes' }).click();
  await page.waitForSelector('.side .editor, .side .empty');
  if (await page.locator('.side .empty').count()) await page.getByRole('button', { name: 'New note' }).last().click();
  await page.locator('.side .title-input').fill('Scaled dot-product attention');
  await page.locator('.side button', { hasText: 'Link page' }).click();
  await page.locator('.side .body-input').click();
  await page.keyboard.press('End');
  await page.keyboard.type('\n\n- [ ] Compare with $\\sqrt{d_k}$ scaling');
  await page.locator('.side .title-input').click();
  await page.waitForSelector('.side .md .katex');
  await shot('reader-notes');

  // Library shelves.
  await page.getByRole('button', { name: /Back/ }).click();
  await page.getByRole('button', { name: /Back/ }).click().catch(() => {});
  await page.locator('.rail').getByRole('button', { name: /^Library/ }).click();
  await page.locator('.entry').nth(1).click({ button: 'right' });
  await page.getByRole('menuitem', { name: /Move to Seed/ }).click();
  await page.waitForSelector('text=Moved to Seed papers');

  // Explore review screening and the citation map.
  await page.locator('.rail').getByRole('button', { name: /^Explore/ }).click();
  await page.waitForSelector('.candidate');
  await page.keyboard.press('i');
  await page.waitForSelector('.tabs .tab:has-text("Included") span:text("1")');
  await page.keyboard.press('n');
  await page.keyboard.type('Core reference');
  await page.locator('.candidate').first().click();
  await shot('review');
  // The default review holds every library paper; Space and Open paper preview it in place.
  for (const open of [() => page.keyboard.press(' '), () => page.getByRole('button', { name: /^Open paper/ }).click()]) {
    await open();
    await page.waitForSelector('.modal .preview .pdfViewer .page canvas', { timeout: 30000 });
    await page.keyboard.press('Escape');
    await page.waitForSelector('.modal', { state: 'detached' });
  }
  await page.getByRole('button', { name: 'Bibliography' }).click();
  await page.getByRole('button', { name: /Add all included/ }).click();
  await page.waitForSelector('.modal pre:has-text("@")');
  await shot('bibliography');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Map', exact: true }).click();
  await page.waitForSelector('.node');
  await page.locator('.node').first().click();
  await shot('map');

  // Chats, settings.
  await page.locator('.rail').getByRole('button', { name: /^Chats/ }).click();
  await page.waitForSelector('.side.wide');
  await shot('chats');
  await page.locator('.rail').getByRole('button', { name: /^Settings/ }).click();
  await page.getByRole('button', { name: /AI connections/ }).click();
  await shot('settings');
  await page.locator('.index').getByRole('button', { name: /Appearance/ }).click();
  await page.getByRole('button', { name: /Night/ }).click();
  await page.locator('.rail').getByRole('button', { name: /^Library/ }).click();
  await page.waitForTimeout(300);
  await shot('library-night');
  await page.locator('.rail').getByRole('button', { name: /^Settings/ }).click();
  await page.getByRole('button', { name: /Still/ }).click();

  const real = errors.filter((e) => !/Autofill|DevTools|Electron Security Warning/.test(e));
  assert.deepEqual(real, [], 'no renderer errors');
  console.log('e2e passed; screenshots in', shots);
} catch (error) {
  const [window] = app.windows();
  await window?.screenshot({ path: join(shots, 'failure.png') }).catch(() => {});
  console.error('renderer errors:', errors);
  throw error;
} finally {
  await app.close();
}
