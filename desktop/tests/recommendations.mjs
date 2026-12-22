// Run after npm run build. Uses an isolated profile and no account or assistant quota.
// Set PAPERCRAFT_LIVE_SIGNIN=1 to check the real sign-in page without entering credentials.
import { _electron as electron } from 'playwright';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const dir = mkdtempSync(join(tmpdir(), 'papercraft-discovery-'));
const folder = join(dir, 'library');
mkdirSync(folder);
execFileSync('uv', ['run', '--project', resolve('..'), 'python', '-c', `
from reportlab.pdfgen.canvas import Canvas
from pathlib import Path
from hashlib import sha256
import sys
cache = Path(sys.argv[1]).parent / "pdf-previews"
cache.mkdir()
pdf = Canvas(str(cache / (sha256(b"doi:10.48550/arxiv.1706.03762").hexdigest() + ".pdf")))
for i in range(4):
    pdf.drawString(60, 780, f"Test page {i + 1}")
    pdf.showPage()
pdf.save()
for i,title in enumerate(["Graph Attention Networks", "Learning Sparse Attention"]):
    c = Canvas(str(Path(sys.argv[1]) / f'{i}.pdf'))
    c.setTitle(title)
    c.drawString(60,780,title)
    c.save()
`, folder]);
const app = await electron.launch({ args: ['.', '--user-data-dir=' + join(dir, 'profile'), '--data-dir=' + dir, '--folder=' + folder] });
try {
  const page = await app.firstWindow();
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const button = (name) => page.getByRole('button', { name, exact: true });
  const shot = async (name) => {
    if (process.env.PAPERCRAFT_SHOTS) await page.screenshot({ path: join(process.env.PAPERCRAFT_SHOTS, name + '.png') });
  };
  await button('Find related').click();
  await page.locator('.entry input').nth(0).check();
  await button('Select all').click();
  await button('Deselect all').click();
  await button('Find related (0)').waitFor();
  await button('Select all').click();
  await button('Find related (2)').click();
  await page.locator('.starting-papers .flex').nth(1).waitFor();
  await page.getByLabel('Research question').fill('How do sparse graphs affect attention?');
  await shot('initial');
  if (process.env.PAPERCRAFT_LIVE_SIGNIN) {
    const popup = app.waitForEvent('window', { timeout: 15000 });
    await button('Connect alphaXiv').click();
    const signin = await popup;
    await signin.getByText('Sign in to continue to Papercraft.').waitFor({ timeout: 15000 });
    assert(await app.evaluate(({ session, BrowserWindow }) =>
      BrowserWindow.getAllWindows().some((w) => w.webContents.session === session.fromPartition('persist:alphaxiv'))));
    console.log(new URL(signin.url()).pathname, (await signin.locator('body').innerText()).slice(0, 300));
    assert.match(await signin.locator('body').innerText(), /sign in|log in|email/i);
    await signin.close();
  }
  // Stub the two remote services in Electron. Keep the real loopback callback and Python review store.
  await app.evaluate(({ shell, session }) => {
    // A fake alphaXiv sign-in. Authorization redirects before its page finishes loading, which must keep the window;
    // Google must do nothing, and leaving the flow must start it again.
    globalThis.authorizations = 0;
    session.fromPartition('persist:alphaxiv').protocol.handle('https', async (request) => {
      const url = new URL(request.url);
      if (url.pathname === '/slow') await new Promise((resolve) => setTimeout(resolve, 2000));
      if (url.pathname.endsWith('/authorize')) globalThis.authorizations++;
      const callback = new URL(url.searchParams.get('redirect_uri') || 'http://127.0.0.1/');
      callback.search = new URLSearchParams({ state: url.searchParams.get('state'), code: 'test-code' });
      return new Response(url.pathname === '/signin'
        ? `<a href="https://accounts.google.com/o/oauth2/v2/auth">Continue with Google</a>
           <a href="/">Explore</a><a href="${callback}">Continue to Papercraft</a>`
        : url.pathname === '/' ? 'alphaXiv home'
          : `<img src="/slow"><script>setTimeout(() => location.replace("https://www.alphaxiv.org/signin${url.search}"), 50)</script>`,
      { headers: { 'Content-Type': 'text/html' } });
    });
    shell.openExternal = async (url) => { throw new Error('Unexpected browser link ' + url); };
    globalThis.fetch = async (url, opts) => {
      const issuer = 'https://api.alphaxiv.org/auth';
      const path = new URL(url).pathname;
      if (path.includes('/oauth-protected-resource/')) return Response.json({
        resource: 'https://api.alphaxiv.org/mcp/v1', authorization_servers: [issuer],
      });
      if (path.includes('/oauth-authorization-server/')) return Response.json({
        issuer, registration_endpoint: issuer + '/oauth2/register', authorization_endpoint: issuer + '/oauth2/authorize',
        token_endpoint: issuer + '/oauth2/token', code_challenge_methods_supported: ['S256'],
      });
      if (path.endsWith('/register')) return Response.json({ client_id: 'public-client' });
      if (path.endsWith('/token')) return Response.json({ access_token: 'test-token', expires_in: 3600 });
      if (path !== '/mcp/v1') throw new Error('Unexpected network request');
      const { method, id, params: tool } = JSON.parse(opts.body);
      if (method === 'initialize') return Response.json({
        id, result: { protocolVersion: tool.protocolVersion, capabilities: { tools: {} } },
      });
      if (method === 'notifications/initialized') return new Response(null, { status: 202 });
      if (tool.name === 'answer_pdf_queries') {
        const text = '<paper><notice>Version 2</notice><page num="3">Sparse attention comparison</page></paper>';
        return Response.json({ id, result: { content: [{ type: 'text', text }] } });
      }
      globalThis.search = tool.arguments;
      if (tool.arguments.prioritize === 'historical') {
        await new Promise((resolve) => { globalThis.releaseSearch = resolve; });
      }
      const text = '[ID=1706.03762] **Attention Is All You Need** (https://www.alphaxiv.org/abs/1706.03762)\nPublished: 2017-06-12\nAbstract: Attention networks.';
      return Response.json({ id, result: { content: [{ type: 'text', text }] } });
    };
  });
  const signinWindow = app.waitForEvent('window');
  await button('Connect alphaXiv').click();
  const signin = await signinWindow;
  await page.getByText('Sign in with your email in the alphaXiv window').waitFor();
  await shot('signing-in');
  assert(await app.evaluate(({ BrowserWindow }) =>
    BrowserWindow.getAllWindows().some((w) => w.getTitle() === 'Sign in to alphaXiv for Papercraft')));
  await signin.getByText('Explore').click();
  for (let i = 0; await app.evaluate(() => globalThis.authorizations) < 2; i++) {
    assert(i < 100, 'leaving the sign-in flow should restart authorization');
    await page.waitForTimeout(100);
  }
  await signin.waitForURL(/\/signin\?/);
  // Playwright keeps waiting on a navigation the app blocked, so these links are clicked from the page.
  const follow = (text) => signin.evaluate((t) => [...document.links].find((a) => a.textContent === t).click(), text);
  await follow('Continue with Google');
  await page.waitForTimeout(500);
  assert.match(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()
    .find((w) => w.getTitle() === 'Sign in to alphaXiv for Papercraft').webContents.getURL()), /www\.alphaxiv\.org\/signin\?/);
  await follow('Continue to Papercraft');
  await button('Find papers').click();
  assert.equal(app.windows().length, 1);
  await button('Add to review').waitFor();
  const search = await app.evaluate(() => globalThis.search);
  assert.match(search.question, /sparse graphs/);
  assert.match(search.question, /Graph Attention Networks/);
  assert.match(search.question, /Learning Sparse Attention/);
  assert.equal(search.difficulty, 8);
  assert(!JSON.stringify(search).includes(folder));
  await shot('found');
  await button('Find relevant pages').click();
  await button('Find pages').click();
  await page.getByText('Sparse attention comparison').waitFor();
  await page.getByText('Version 2').waitFor();
  await button('Verify in PDF').click();
  await page.locator('.preview .reader-tools').getByText('3 / 4').waitFor();
  await button('Close preview').click();
  await page.keyboard.press('Escape');
  await button('Use as starting paper').click();
  await page.getByLabel('Prioritize').selectOption('historical');
  await button('Find papers').click();
  await page.getByText('Searching alphaXiv…').waitFor();
  await button('Review').click();
  await app.evaluate(() => globalThis.releaseSearch());
  await page.getByText('Recommendations saved to your review.').waitFor();
  await button('Recommended').click();
  await page.getByLabel('Search history').selectOption('all');
  await page.getByText('Found in 2 searches').waitFor();
  await button('Copy search log').click();
  await page.getByText('Copied search settings and ranked results').waitFor();
  const log = await app.evaluate(({ clipboard }) => clipboard.readText());
  assert.match(log, /Foundational/);
  assert.match(log, /https:\/\/arxiv.org\/abs\/1706.03762/);
  assert(!log.includes(folder));
  await button('Add to review').click();
  await page.getByText('0 of 1 paper').waitFor();
  await page.getByLabel('Hide known papers').uncheck();
  await page.getByText(/In review · Unreviewed/).waitFor();
  await button('Review').click();
  const added = page.locator('.candidate', { hasText: 'Attention Is All You Need' });
  await added.getByRole('checkbox').check();
  await added.click();
  await page.locator('#review-note').fill('Typed just before removing');
  await page.locator('.details').getByRole('button', { name: 'Remove from review' }).click();
  await added.waitFor({ state: 'detached' });
  assert.equal(await page.getByText('1 selected').count(), 0, 'a removed paper is no longer selected');
  await button('New review').click();
  await page.getByPlaceholder('e.g. Efficient attention').fill('Other');
  await button('Create').click();
  await page.locator('.review-title', { hasText: 'Other' }).waitFor();
  await button('Undo').click();
  await page.locator('.review-title', { hasText: 'Default review' }).waitFor();
  await added.click();
  assert.equal(await page.locator('#review-note').inputValue(), 'Typed just before removing');
  await button('Recommended').click();
  await page.getByText('0 of 1 paper').waitFor();
  await button('Disconnect').click();
  await button('Connect alphaXiv').waitFor();
  assert.deepEqual(errors, []);
  console.log('Recommendation workflow passed');
} finally {
  await app.close();
}
