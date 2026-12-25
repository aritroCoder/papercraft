// End-to-end checks for chat follow-ups, note ink and export, map filters and previews.
// Usage: PAPERCRAFT_TEST_FOLDER=/path/to/pdfs node tests/features.mjs
// Set PAPERCRAFT_TEST_ONLINE=1 to also build a citation map and preview a reference online.
import { _electron as electron } from 'playwright';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, readdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const folder = process.env.PAPERCRAFT_TEST_FOLDER;
if (!folder) throw new Error('Set PAPERCRAFT_TEST_FOLDER to a folder with a few PDFs.');
const online = process.env.PAPERCRAFT_TEST_ONLINE === '1';
const dataDir = mkdtempSync(join(tmpdir(), 'papercraft-features-'));
const shots = process.env.PAPERCRAFT_SHOTS || join(dataDir, 'shots');
mkdirSync(shots, { recursive: true });
const repo = resolve('..');
const pdf = join(resolve(folder), readdirSync(folder).filter((f) => f.endsWith('.pdf')).sort()[0]);

// A finished chat whose answer cites page 2 of the first PDF; the app has no model here.
const python = existsSync(join(repo, '.venv/bin/python')) ? join(repo, '.venv/bin/python') : 'python';
execFileSync(python, ['-c', `
import sys
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(join(repo, 'src'))})
from papercraft.ai import ChatStore
from papercraft.library import Library
from papercraft.paper_tools import paper_id
store = ChatStore(Library(Path(${JSON.stringify(dataDir)}) / "library.sqlite3"))
key = store.create_conversation()
store.rename_conversation(key, "Attention scaling discussion")
pid = paper_id(${JSON.stringify(pdf)})
store.append(key, {"question": "Why scale the scores?", "quote": None, "state": "complete",
  "answer": f"Scaling keeps the softmax gradients useful [{pid} p. 2]. A made-up page [{pid} p. 9]. "
    f"Several pages [{pid} pp. 2, 4–5]. A partly read range [{pid} pp. 2-4].",
  "tools": [], "sources": [{"paper_id": pid, "path": ${JSON.stringify(pdf)}, "title": "First paper", "pages": [2, 4, 5]}]})
`]);

const app = await electron.launch({ args: ['.', `--data-dir=${dataDir}`, `--folder=${folder}`] });
const errors = [];
try {
  const page = await app.firstWindow();
  page.on('pageerror', (e) => errors.push(String(e)));
  const shot = (name) => page.screenshot({ path: join(shots, `${name}.png`) });
  await page.waitForSelector('.entry', { timeout: 30000 });

  // ---- chat: verified citations, follow-ups, side chat, mentions ----
  await page.locator('.rail').getByRole('button', { name: /^Chats/ }).click();
  await page.locator('.index-item', { hasText: 'Attention scaling discussion' }).click();
  await page.waitForSelector('.md a:has-text("Source 1 · p. 2")');
  const answer = page.locator('[data-role="assistant"] .md p').first();
  assert.deepEqual(await answer.locator('a').allTextContents(), ['[Source 1 · p. 2]', '[Source 1 · p. 2]', '[Source 1 · pp. 4–5]'], 'lists and ranges are linked');
  assert.equal((await answer.textContent()).split('[Unverified citation]').length - 1, 2, 'unread pages are not linked');
  await answer.selectText();
  await answer.dispatchEvent('mouseup');
  await page.locator('.messages').dispatchEvent('mouseup');
  await page.waitForSelector('.selection-pop');
  await page.getByRole('button', { name: 'Ask in side chat' }).click();
  await page.waitForSelector('.side-chat .quote-card');
  await shot('side-chat');
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('.side-chat').count(), 0, 'Escape discards the side chat');
  await answer.selectText();
  await page.locator('.messages').dispatchEvent('mouseup');
  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.waitForSelector('.side.wide .quote-card:has-text("From an answer")');
  await page.getByRole('button', { name: 'New chat' }).first().click();
  await page.waitForFunction(() => document.querySelector('.side.wide .panel-title b')?.textContent === 'Untitled chat');
  await page.locator('.side.wide .composer textarea').fill('@Att');
  await page.waitForSelector('.mention-picker button:has-text("Attention scaling discussion")');
  await page.keyboard.press('Enter');
  assert.match(await page.locator('.side.wide .composer textarea').inputValue(), /^@Attention scaling discussion $/);
  await shot('mention');

  // A draft typed just before switching chats stays with the chat it was typed in.
  const newChat = await page.evaluate(() => window.papercraft.call('chat.list')).then((r) => r.result.find((c) => c.title === 'Untitled chat').id);
  await page.locator('.side.wide .composer textarea').fill('Draft for the new chat');
  await page.locator('.index-item', { hasText: 'Attention scaling discussion' }).click();
  await page.waitForTimeout(800);
  const drafts = await page.evaluate(() => window.papercraft.call('chat.list')).then((r) => Object.fromEntries(r.result.map((c) => [c.title, c.draft])));
  assert.equal(drafts['Untitled chat'], 'Draft for the new chat');
  assert.notEqual(drafts['Attention scaling discussion'], 'Draft for the new chat');
  assert.ok(newChat);
  await page.locator('.index-item', { hasText: 'Untitled chat' }).click();
  assert.equal(await page.locator('.side.wide .composer textarea').inputValue(), 'Draft for the new chat', 'draft shown again');

  // ---- the open paper is checked by default when the chat panel opens ----
  const focus = (label) => page.waitForSelector(`.side .composer .chip:has-text("${label}")`);
  const askAnything = page.locator('.toolbar .ask');
  await page.locator('.rail').getByRole('button', { name: /^Library/ }).click();
  await askAnything.click();
  await focus('Library');
  await askAnything.click();
  await page.locator('.entry').first().click();
  await page.waitForSelector('.side .overview h1');
  await askAnything.click();
  await focus('1 paper');
  await page.locator('.side .composer .chip').click();
  await page.locator('.popover input[type="checkbox"]:checked').uncheck();
  await page.keyboard.press('Escape');
  await focus('Library');
  await askAnything.click();
  await page.locator('.entry').first().click();
  await page.getByRole('button', { name: 'Open full page' }).click();
  await askAnything.click();
  await focus('Library');
  await page.waitForTimeout(300);
  await focus('Library'); // an unchecked paper stays unchecked in this chat
  await page.locator('.side').getByRole('button', { name: 'All chats' }).click();
  await page.locator('.side').getByRole('button', { name: 'New chat', exact: true }).click();
  await focus('1 paper');
  await shot('open-paper-checked');
  await askAnything.click();

  // ---- reader: a stroke made right before leaving survives as a recovery draft ----
  await page.getByRole('button', { name: /Read paper|Resume/ }).click();
  await page.waitForSelector('.textLayer span', { timeout: 30000 });
  await page.keyboard.press('p');
  const sheet = await page.locator('.pdfViewer .page').first().boundingBox();
  await page.mouse.move(sheet.x + 100, sheet.y + 150);
  await page.mouse.down();
  await page.mouse.move(sheet.x + 220, sheet.y + 170, { steps: 6 });
  await page.mouse.up();
  await page.getByRole('button', { name: 'Overview', exact: true }).click();
  await page.waitForSelector('text=kept as a recovery draft', { timeout: 10000 });
  await page.getByRole('button', { name: 'PDF', exact: true }).click();
  await page.waitForSelector('.banner:has-text("Unsaved annotations from your last session")', { timeout: 30000 });
  await page.getByRole('button', { name: 'Discard', exact: true }).click();

  // ---- notes: ink, eraser, undo, PDF export ----
  await page.locator('.rail').getByRole('button', { name: /^Notes/ }).click();
  await page.getByRole('button', { name: 'New note' }).first().click();
  await page.locator('.title-input').fill('Ink page');
  await page.getByRole('button', { name: 'Blue pen' }).click();
  const box = await page.locator('.note-page').boundingBox();
  await page.mouse.move(box.x + 80, box.y + 80);
  await page.mouse.down();
  for (let i = 1; i < 15; i++) await page.mouse.move(box.x + 80 + i * 12, box.y + 80 + (i % 4) * 8);
  await page.mouse.up();
  await page.getByRole('button', { name: 'Highlighter' }).click();
  await page.mouse.move(box.x + 60, box.y + 160);
  await page.mouse.down();
  await page.mouse.move(box.x + 260, box.y + 160, { steps: 8 });
  await page.mouse.up();
  assert.equal(await page.locator('.note-ink path').count(), 2);
  await page.getByRole('button', { name: /Eraser/ }).click();
  await page.mouse.click(box.x + 160, box.y + 160);
  assert.equal(await page.locator('.note-ink path').count(), 1, 'eraser removes a whole stroke');
  await page.getByRole('button', { name: 'Undo ink' }).click();
  assert.equal(await page.locator('.note-ink path').count(), 2, 'undo restores it');
  await page.waitForTimeout(700);
  const saved = await page.evaluate(() => window.papercraft.call('notes.list'));
  const ink = JSON.parse(saved.result.find((n) => n.title === 'Ink page').ink);
  assert.equal(ink.length, 2);
  assert.ok(ink[0].c === '#3569ce' && ink[0].w === 2.2 && ink[1].hl === true, 'strokes keep their saved format');
  await shot('note-ink');
  const target = join(dataDir, 'Ink page.pdf');
  await app.evaluate(({ dialog }, file) => {
    dialog.showSaveDialog = async () => ({ canceled: false, filePath: file });
  }, target);
  await page.getByRole('button', { name: 'Export PDF' }).click();
  await page.waitForSelector('text=Exported Ink page.pdf', { timeout: 20000 });
  assert.equal(readFileSync(target).subarray(0, 5).toString(), '%PDF-');

  // ---- citation map: column filters ----
  await page.locator('.rail').getByRole('button', { name: /^Library/ }).click();
  await page.locator('.entry').first().click({ button: 'right' });
  await page.getByRole('menuitem', { name: /Move to Seed/ }).click();
  await page.locator('.rail').getByRole('button', { name: /^Explore/ }).click();
  await page.getByRole('button', { name: 'Map', exact: true }).click();
  await page.waitForSelector('.node');
  if (online) {
    await page.getByRole('button', { name: /Build map/ }).click();
    await page.waitForSelector('.column:nth-child(2) .node', { timeout: 120000 });
    await page.waitForSelector('button:has-text("Rebuild map")', { timeout: 120000 });
  }
  await page.locator('.column').first().locator('.column-sort').click();
  await page.fill('.popover input[placeholder^="Title"]', 'zzzz-no-match');
  await page.keyboard.press('Escape');
  await page.waitForSelector('.column:first-child .column-head:has-text("0 of 1")');
  await page.waitForSelector('text=No papers match these filters');
  await page.locator('.column').first().getByRole('button', { name: 'Clear filters' }).click();
  await page.waitForSelector('.column:first-child .node');
  if (online) {
    await page.locator('.column').nth(1).locator('.column-sort').click();
    await page.selectOption('.popover select >> nth=0', 'year_desc');
    await page.fill('.popover input[placeholder="Any"] >> nth=0', '2015');
    await page.keyboard.press('Escape');
    const years = await page.locator('.column:nth-child(2) .node small').allTextContents();
    const values = years.map((y) => Number(/(\d{4})/.exec(y)?.[1] ?? 0));
    assert.ok(values.length && values.every((y) => y >= 2015), 'year filter');
    assert.deepEqual(values, [...values].sort((a, b) => b - a), 'newest first');
    await shot('map-filters');

    // ---- preview a reference that is not in the library ----
    await page.locator('.column:nth-child(2) .node').first().click();
    await page.getByRole('button', { name: 'Preview', exact: true }).click();
    await page.waitForSelector('.preview');
    await page.waitForSelector('.preview .pdfViewer .page canvas, .preview .banner:not(:has(.spin))', { timeout: 90000 });
    await shot('preview');
    await page.keyboard.press('Escape');
  }

  // ---- automatic updates setting ----
  await page.locator('.rail').getByRole('button', { name: /^Settings/ }).click();
  await page.locator('.index').getByRole('button', { name: /About/ }).click();
  await page.getByRole('button', { name: 'Check for updates' }).waitFor();
  await page.getByLabel(/Check automatically/).uncheck();
  const prefs = JSON.parse(readFileSync(join(dataDir, 'desktop.json'), 'utf8'));
  assert.equal(prefs.autoUpdates, false);

  // Text typed right before quitting is written before the window closes.
  await page.locator('.rail').getByRole('button', { name: /^Notes/ }).click();
  await page.getByRole('button', { name: 'New note' }).first().click();
  await page.locator('.title-input').fill('Typed before quitting');
  assert.deepEqual(errors, [], 'no renderer errors');
  await app.close();
  const reopened = await electron.launch({ args: ['.', `--data-dir=${dataDir}`, `--folder=${folder}`] });
  const window = await reopened.firstWindow();
  await window.waitForSelector('.entry');
  const titles = await window.evaluate(() => window.papercraft.call('notes.list')).then((r) => r.result.map((n) => n.title));
  await reopened.close();
  assert.ok(titles.includes('Typed before quitting'), 'pending note write flushed on close');
  console.log('feature checks passed; screenshots in', shots);
} catch (error) {
  await app.windows()[0]?.screenshot({ path: join(shots, 'failure.png') }).catch(() => {});
  console.error('renderer errors:', errors);
  throw error;
} finally {
  await app.close();
}
