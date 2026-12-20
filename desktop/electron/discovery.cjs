// Only the desktop main process handles OAuth credentials and MCP requests.
const { randomBytes, createHash } = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const { once } = require('node:events');

const api = 'https://api.alphaxiv.org';
const resource = api + '/mcp/v1';
const issuer = api + '/auth';
const scope = 'email profile offline_access';
const version = '2025-11-25';
const random = () => randomBytes(32).toString('base64url');
const expired = 'alphaXiv access has expired. Connect again to continue.';

async function metadata(signal) {
  async function get(path) {
    const res = await fetch(api + '/.well-known/' + path, { signal, redirect: 'error' });
    if (!res.ok) throw new Error('Could not load alphaXiv sign-in settings.');
    return res.json();
  }
  const info = await get('oauth-protected-resource/mcp/v1');
  if (info.resource !== resource || !info.authorization_servers?.includes(issuer)) {
    throw new Error('Unexpected alphaXiv authorization server.');
  }
  const auth = await get('oauth-authorization-server/auth');
  if (auth.issuer !== issuer || !auth.code_challenge_methods_supported?.includes('S256') ||
      ['authorization_endpoint', 'registration_endpoint', 'token_endpoint'].some(
        (key) => !auth[key]?.startsWith(issuer + '/oauth2/'))) {
    throw new Error('Unexpected alphaXiv OAuth settings.');
  }
  return auth;
}

async function authorize(auth, open, signal) {
  const verifier = random();
  const state = random();
  // Bind before registering the redirect. Only a matching, single-use callback can finish this flow.
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  let close;
  try {
    await once(server, 'listening', { signal });
    const host = '127.0.0.1:' + server.address().port;
    const redirect = 'http://' + host + '/callback';
    const res = await fetch(auth.registration_endpoint, {
      method: 'POST', signal, redirect: 'error',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        client_name: 'Papercraft', redirect_uris: [redirect], scope,
        grant_types: ['authorization_code', 'refresh_token'], response_types: ['code'],
        token_endpoint_auth_method: 'none',
      }),
    });
    const client = await res.json();
    if (!res.ok || !client.client_id || client.client_secret) throw new Error('alphaXiv could not register Papercraft.');
    const url = new URL(auth.authorization_endpoint);
    url.search = new URLSearchParams({
      client_id: client.client_id, response_type: 'code', scope, resource,
      redirect_uri: redirect, state, code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update(verifier).digest('base64url'),
    });
    const code = await new Promise((resolve, reject) => {
      signal.throwIfAborted();
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
      server.on('request', (req, reply) => {
        const params = new URLSearchParams(req.url.split('?')[1]);
        if (req.method !== 'GET' || req.headers.host !== host || !req.url.startsWith('/callback?') ||
            params.get('state') !== state || (params.has('iss') && params.get('iss') !== issuer)) {
          reply.writeHead(400).end('Invalid callback.');
          return;
        }
        reply.writeHead(200, { 'Content-Type': 'text/plain', 'Cache-Control': 'no-store', Connection: 'close' });
        reply.end('Return to Papercraft. You can close this window.');
        if (!params.get('code') || params.has('error')) reject(new Error('alphaXiv access was declined.'));
        else resolve(params.get('code'));
      });
      close = open(url.href, redirect, reject);
    });
    return { client_id: client.client_id, grant_type: 'authorization_code', code,
      redirect_uri: redirect, code_verifier: verifier };
  } finally {
    server.close();
    server.closeIdleConnections();
    close?.();
  }
}

async function rpc(access, request, signal) {
  const res = await fetch(resource, {
    method: 'POST', signal, redirect: 'error',
    headers: { Authorization: 'Bearer ' + access, Accept: 'application/json, text/event-stream',
      'Content-Type': 'application/json', 'MCP-Protocol-Version': version },
    body: JSON.stringify({ jsonrpc: '2.0', ...request }),
  });
  if (res.status === 401) return null;
  if ([402, 429].includes(res.status)) throw new Error('Check your alphaXiv assistant quota or try again later.');
  if (!res.ok) throw new Error(`alphaXiv discovery failed (HTTP ${res.status}). Try again later.`);
  if (request.id === undefined) return true;
  const raw = await res.text();
  const messages = res.headers.get('content-type')?.includes('text/event-stream')
    ? raw.split(/\r?\n\r?\n/).map((part) => part.split(/\r?\n/).filter((s) => s.startsWith('data:'))
        .map((s) => s.slice(5)).join('\n').trim()).filter(Boolean).map((line) => JSON.parse(line))
    : [JSON.parse(raw)];
  const message = messages.find((m) => m.id === request.id);
  if (!message) throw new Error('Incomplete response from alphaXiv.');
  return message;
}

function toolText(message) {
  const text = message?.result?.content?.filter((part) => part.type === 'text').map((part) => part.text).join('\n');
  if (!text || message.error || message.result.isError) {
    if (/quota|limit|credit/i.test(text || message?.error?.message)) throw new Error('Check your alphaXiv assistant quota or try again later.');
    throw new Error('alphaXiv could not complete this search. Check the query and try again.');
  }
  return text;
}

function createDiscovery(file, storage, open) {
  const secure = storage.isEncryptionAvailable() &&
    (process.platform !== 'linux' || !['basic_text', 'unknown'].includes(storage.getSelectedStorageBackend()));
  let tokens;
  let persistent = false;
  if (secure && fs.existsSync(file)) {
    try {
      tokens = JSON.parse(storage.decryptString(fs.readFileSync(file)));
      persistent = true;
    } catch {
      // A different OS account or a locked keychain may make the old grant unreadable.
    }
  }
  function forget() {
    tokens = null;
    persistent = false;
    initialized = false;
    fs.rmSync(file, { force: true });
    fs.rmSync(file + '.tmp', { force: true });
  }
  async function exchange(auth, grant, signal) {
    const res = await fetch(auth.token_endpoint, {
      method: 'POST', signal, redirect: 'error', body: new URLSearchParams({ ...grant, resource }),
    });
    const body = await res.json();
    if (!res.ok || !body.access_token) {
      if (!grant.refresh_token) throw new Error('alphaXiv did not complete authorization. Try connecting again.');
      if (['invalid_grant', 'invalid_client'].includes(body.error)) forget();
      throw new Error(tokens ? 'Could not refresh alphaXiv access. Try again later.' : expired);
    }
    tokens = { client: grant.client_id, access: body.access_token, refresh: body.refresh_token || grant.refresh_token,
      expires: Date.now() + Number(body.expires_in || 3600) * 1000 };
    persistent = false;
    if (secure) {
      try {
        fs.writeFileSync(file + '.tmp', storage.encryptString(JSON.stringify(tokens)), { mode: 0o600 });
        fs.renameSync(file + '.tmp', file);
        persistent = true;
      } catch {
        fs.rmSync(file, { force: true });
        fs.rmSync(file + '.tmp', { force: true });
      }
    }
  }
  async function refresh(signal) {
    if (!tokens?.refresh) {
      forget();
      throw new Error(expired);
    }
    await exchange(await metadata(signal), {
      client_id: tokens.client, grant_type: 'refresh_token', refresh_token: tokens.refresh,
    }, signal);
  }
  // The server is stateless. Negotiate once per client, without a session ID.
  let initialized = false;
  let nextId = 1;
  async function callTool(name, args, signal) {
    if (!initialized) {
      const hello = await rpc(tokens.access, {
        id: nextId++, method: 'initialize',
        params: { protocolVersion: version, capabilities: {}, clientInfo: { name: 'Papercraft', version: '1' } },
      }, signal);
      if (!hello) return null;
      if (hello.result?.protocolVersion !== version || !hello.result.capabilities?.tools) {
        throw new Error('The alphaXiv server did not offer compatible research tools.');
      }
      if (!await rpc(tokens.access, { method: 'notifications/initialized' }, signal)) return null;
      initialized = true;
    }
    const reply = await rpc(tokens.access, {
      id: nextId++, method: 'tools/call', params: { name, arguments: args },
    }, signal);
    return reply && toolText(reply);
  }
  let active;
  let reopen;
  const status = () => ({ connected: !!tokens, persistent });
  return async function handle(action, params) {
    if (action === 'status') return status();
    if (action === 'cancel') return active?.abort();
    if (action === 'reopen') return void reopen?.();
    if (active) throw new Error('Another alphaXiv request is running.');
    if (action === 'disconnect') {
      forget();
      return status();
    }
    active = new AbortController();
    const signal = AbortSignal.any([active.signal, AbortSignal.timeout(action === 'connect' ? 300000 : 180000)]);
    try {
      if (action === 'connect') {
        const auth = await metadata(signal);
        // A browser that signs in without returning to the callback can retry the same request.
        const grant = await authorize(auth, (url, redirect, fail) => {
          reopen = () => open(url, redirect, fail, true);
          return open(url, redirect, fail, false);
        }, signal);
        reopen = null;
        await exchange(auth, grant, signal);
        return status();
      }
      if (!tokens) throw new Error(expired);
      const name = action === 'discover' ? 'discover_papers' : action === 'pages' ? 'answer_pdf_queries' : null;
      if (!name) throw new Error('Unknown alphaXiv operation.');
      if (tokens.expires <= Date.now() + 60000) await refresh(signal);
      let text = await callTool(name, params, signal);
      if (text === null) {
        await refresh(signal);
        text = await callTool(name, params, signal);
        if (text === null) {
          forget();
          throw new Error(expired);
        }
      }
      return text;
    } catch (error) {
      if (active.signal.aborted) throw new Error('Cancelled');
      if (signal.aborted) throw new Error('alphaXiv timed out. Please try again.');
      if (error instanceof SyntaxError || error instanceof TypeError) throw new Error('Could not reach alphaXiv or read its response.');
      throw error;
    } finally {
      active = null;
      reopen = null;
    }
  };
}

module.exports = { createDiscovery };
