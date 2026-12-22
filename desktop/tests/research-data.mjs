// Exercise the built application with an isolated profile and no external AI service.
import { _electron as electron } from 'playwright';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const dataDir = mkdtempSync(join(tmpdir(), 'papercraft-research-'));
const folder = join(dataDir, 'custom');
mkdirSync(folder);
const app = await electron.launch({ args: ['.', `--data-dir=${dataDir}`] });
try {
  const page = await app.firstWindow();
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await app.evaluate(({ dialog }, path) => {
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] });
    dialog.showSaveDialog = async () => ({ canceled: false, filePath: path + '/export.jsonl' });
  }, folder);
  const button = (name) => page.getByRole('button', { name, exact: true });
  const toggle = page.getByLabel('Collect AI usage data on this device');
  await button('Settings').click();
  await button('Privacy & data').click();
  assert.equal(await toggle.isChecked(), false);
  assert.equal(existsSync(join(dataDir, 'research-data')), false);
  await button('Choose folder…').click();
  await page.getByText(folder, { exact: true }).waitFor();
  const database = join(folder, 'papercraft-research.sqlite3');
  assert.equal(existsSync(database), false);
  const activity = page.getByLabel(/Reading positions/);
  assert.equal(await activity.isDisabled(), true);
  await toggle.click();
  await page.locator('.prefs input:checked').first().waitFor();
  assert.equal(await activity.isChecked(), false);
  assert.equal(existsSync(database), true);
  await activity.click();
  await page.locator('.prefs input:checked').nth(1).waitFor();
  await page.evaluate(() => window.papercraft.call('library.setPage', { path: 'sample.pdf', page: 6 }));
  await page.locator('.research-item').click();
  assert.match(await page.locator('.research-json').innerText(), /"page": 7/);
  await page.getByLabel('Correction or feedback').fill('Test feedback');
  await button('Save feedback').click();
  await page.getByText('Feedback saved').waitFor();
  await button('Export JSONL…').click();
  await page.getByText('Research data exported').waitFor();
  const exported = JSON.parse(readFileSync(join(folder, 'export.jsonl'), 'utf8'));
  assert.equal(exported.feedback.correction, 'Test feedback');
  await button('Delete episode').click();
  await page.locator('.modal').getByRole('button', { name: 'Delete episode' }).click();
  await page.locator('.research-item').waitFor({ state: 'detached' });
  await button('Use default').click();
  await page.getByText(join(dataDir, 'research-data'), { exact: true }).waitFor();
  await toggle.click();
  await page.locator('.prefs input:checked').nth(1).waitFor({ state: 'detached' });
  assert.equal(await activity.isDisabled(), true);
  assert.equal(await toggle.isChecked(), false);
  assert.equal(existsSync(database), true);
  assert.equal(existsSync(join(dataDir, 'research-data', 'papercraft-research.sqlite3')), true);
  assert.deepEqual(errors, []);
  console.log('Research data settings passed');
} finally {
  await app.close();
  rmSync(dataDir, { recursive: true, force: true });
}
