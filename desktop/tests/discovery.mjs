import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { createDiscovery } from '../electron/discovery.cjs';

const api = 'https://api.alphaxiv.org';
const issuer = api + '/auth';
const resource = api + '/mcp/v1';
const metadata = { issuer, registration_endpoint: issuer + '/oauth2/register',
  token_endpoint: issuer + '/oauth2/token', authorization_endpoint: issuer + '/oauth2/authorize',
  code_challenge_methods_supported: ['S256'] };
const localFetch = globalThis.fetch;

function fixture(t, secure = true) {
  const dir = mkdtempSync(join(tmpdir(), 'pc-auth-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const file = join(dir, 'grant');
  const storage = {
    isEncryptionAvailable: () => secure,
    getSelectedStorageBackend: () => 'gnome_libsecret',
    encryptString: (value) => Buffer.from(value).reverse(),
    decryptString: (value) => value.reverse().toString(),
  };
  const state = { file, calls: 0, metadata };
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.redirect, 'error');
    if (url === api + '/.well-known/oauth-protected-resource/mcp/v1') {
      return Response.json({ resource, authorization_servers: [issuer] });
    }
    if (url === api + '/.well-known/oauth-authorization-server/auth') return Response.json(state.metadata);
    if (url === metadata.registration_endpoint) {
      const registration = JSON.parse(options.body);
      assert.equal(registration.token_endpoint_auth_method, 'none');
      state.redirect = registration.redirect_uris[0];
      return Response.json({ client_id: 'public' });
    }
    if (url === metadata.token_endpoint) {
      const params = options.body;
      assert.equal(params.get('resource'), resource);
      assert.equal(params.get('client_id'), 'public');
      if (params.get('grant_type') === 'authorization_code') {
        assert.equal(params.get('redirect_uri'), state.redirect);
        assert.equal(params.get('code'), 'test-code');
        assert.equal(createHash('sha256').update(params.get('code_verifier')).digest('base64url'), state.challenge);
        return Response.json({ access_token: 'old-access', refresh_token: 'rotate-me' });
      }
      assert.equal(params.get('refresh_token'), 'rotate-me');
      if (state.revoked) return Response.json({ error: 'invalid_grant' }, { status: 400 });
      return Response.json({ access_token: 'new-access', refresh_token: 'rotated' });
    }
    assert.equal(url, resource);
    const request = JSON.parse(options.body);
    if (request.method === 'initialize') return Response.json({
      id: request.id, result: { protocolVersion: request.params.protocolVersion, capabilities: { tools: {} } },
    });
    if (request.method === 'notifications/initialized') return new Response(null, { status: 202 });
    assert.equal(request.params.name, 'discover_papers');
    state.calls++;
    if (options.headers.Authorization === 'Bearer old-access') return new Response('', { status: 401 });
    assert.equal(options.headers.Authorization, 'Bearer new-access');
    return new Response(': keepalive\r\n\r\ndata: {"method":"progress"}\r\n\r\nevent: message\r\ndata: {"id":' + request.id + ',"result":{"content":[{"type":"text","text":"paper"}]}}\r\n\r\n',
      { headers: { 'Content-Type': 'text/event-stream; charset=utf-8' } });
  });
  state.opened = [];
  state.client = () => createDiscovery(file, storage, (url, redirect, fail) => {
    state.opened.push(url);
    const params = new URL(url).searchParams;
    state.challenge = params.get('code_challenge');
    assert.equal(redirect, state.redirect);
    assert.equal(params.get('code_challenge_method'), 'S256');
    assert.equal(params.get('resource'), resource);
    state.callback = (async () => {
      const wrong = await localFetch(redirect + '?state=wrong&code=fake');
      assert.equal(wrong.status, 400);
      if (state.wait) return;
      const callback = new URL(redirect);
      callback.search = new URLSearchParams({ state: params.get('state'), iss: issuer, code: 'test-code' });
      await localFetch(callback);
    })().catch(fail);
  });
  return state;
}

test('checks state and PKCE, restores secure storage, refreshes once and handles MCP events', async (t) => {
  const f = fixture(t);
  const client = f.client();
  assert.deepEqual(await client('connect', {}), { connected: true, persistent: true });
  assert(!readFileSync(f.file, 'utf8').includes('rotate-me'));
  const restored = f.client();
  assert.equal(await restored('discover', {}), 'paper');
  assert.equal(f.calls, 2);
  assert.equal(await f.client()('discover', {}), 'paper');
  assert.equal(f.calls, 3);
  await restored('disconnect');
  assert(!existsSync(f.file));
});

test('session-only fallback and expired refresh grant', async (t) => {
  const f = fixture(t, false);
  const client = f.client();
  assert.deepEqual(await client('connect', {}), { connected: true, persistent: false });
  assert(!existsSync(f.file));
  f.revoked = true;
  await assert.rejects(client('discover', {}), /expired/);
  assert.equal((await client('status')).connected, false);
});

test('rejects untrusted metadata and closes the callback listener on cancellation', async (t) => {
  const f = fixture(t);
  f.metadata = { ...metadata, token_endpoint: 'https://example.org/collect' };
  const client = f.client();
  await assert.rejects(client('connect', {}), /Unexpected/);
  f.metadata = metadata;
  f.wait = true;
  const pending = client('connect', {});
  while (!f.callback) await new Promise((resolve) => setImmediate(resolve));
  await f.callback;
  await client('reopen');
  assert.equal(f.opened.length, 2);
  assert.equal(f.opened[0], f.opened[1]);
  await client('cancel');
  await assert.rejects(pending, /Cancelled/);
  await assert.rejects(localFetch(f.redirect));
  await client('reopen');
  assert.equal(f.opened.length, 2);
});
