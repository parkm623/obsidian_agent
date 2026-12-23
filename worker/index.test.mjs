import test from 'node:test';
import assert from 'node:assert/strict';
import worker from './index.mjs';

const base = 'https://example.invalid';
const env = {
  GOOGLE_CLIENT_ID: '987-test.apps.googleusercontent.com',
  GOOGLE_CLIENT_SECRET: 'synthetic-private-value',
  TOKEN_LIMIT: { limit: async () => ({ success: true }) },
};
const grant = {
  grant_type: 'authorization_code',
  code: '4/testing-code',
  code_verifier: 'a'.repeat(64),
  redirect_uri: 'http://127.0.0.1:35229/',
};
const refresh = { grant_type: 'refresh_token', refresh_token: '1//synthetic-refresh' };
const tokens = {
  scope: 'https://www.googleapis.com/auth/drive.file',
  access_token: 'synthetic-access',
  expires_in: 3499,
  token_type: 'Bearer',
};

function post(data, headers = {}) {
  return new Request(base + '/v1/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json; charset=utf-8', ...headers },
    body: typeof data === 'string' ? data : JSON.stringify(data),
  });
}

async function read(request, status, config = env) {
  const response = await worker.fetch(request, config);
  assert.equal(response.status, status);
  assert.match(response.headers.get('Cache-Control'), /no-store/);
  assert.equal(response.headers.get('Access-Control-Allow-Origin'), null);
  const raw = await response.text();
  assert(!raw.includes(env.GOOGLE_CLIENT_SECRET));
  assert(!raw.includes('private-error-body'));
  return JSON.parse(raw);
}

function intercept(t, reply) {
  return t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, 'https://oauth2.googleapis.com/token');
    assert.equal(init.redirect, 'manual');
    assert.equal(init.method, 'POST');
    return reply(Object.fromEntries(new URLSearchParams(init.body)));
  });
}

test('configuration serves only the public identifier and exact paths', async t => {
  const spy = intercept(t, () => assert.fail());
  assert.deepEqual(await read(new Request(base + '/v1/client'), 200), { client_id: env.GOOGLE_CLIENT_ID });
  for (const path of ['/', '/v1', '/v1/token', '/v1/client?debug=1', '/v1/other']) {
    await read(new Request(base + path), 404);
  }
  await read(new Request(base + '/v1/token', { method: 'OPTIONS' }), 404);
  await read(post(refresh), 503, { ...env, GOOGLE_CLIENT_SECRET: undefined });
  assert.equal(spy.mock.callCount(), 0);
});

test('PKCE exchange and refresh use only configured credentials and selected response fields', async t => {
  for (const data of [grant, refresh]) {
    const result = data === grant ? { ...tokens, refresh_token: refresh.refresh_token } : tokens;
    const spy = intercept(t, fields => {
      assert.deepEqual(fields, {
        ...data, client_id: env.GOOGLE_CLIENT_ID, client_secret: env.GOOGLE_CLIENT_SECRET,
      });
      return Response.json({ ...result, id_token: 'omit', extra: env.GOOGLE_CLIENT_SECRET });
    });
    assert.deepEqual(await read(post(data), 200), result);
    assert.equal(spy.mock.callCount(), 1);
    spy.mock.restore();
  }
});

test('untrusted parameters, invalid callbacks and malformed requests never reach Google', async t => {
  const spy = intercept(t, () => assert.fail());
  for (const uri of ['http://localhost:1234/', 'http://127.0.0.1:0/', 'http://127.0.0.1:65536/',
    'https://127.0.0.1:1234/', 'http://127.0.0.1:1234/x', 'http://127.0.0.1:2345@evil.invalid/']) {
    await read(post({ ...grant, redirect_uri: uri }), 400);
  }
  for (const data of [
    {}, [], 'null', '{', { ...refresh, client_id: env.GOOGLE_CLIENT_ID },
    { ...refresh, scope: tokens.scope }, { ...refresh, refresh_token: 'a'.repeat(20000) },
    { ...grant, client_secret: 'client input' }, { ...grant, code_verifier: 'x'.repeat(42) },
    { ...grant, code_verifier: 'x'.repeat(129) }, { ...grant, code: ['bad'] },
    { ...refresh, grant_type: 'password' }, { ...refresh, refresh_token: 'token\n' },
  ]) await read(post(data), 400);
  for (const headers of [
    { Origin: base }, { 'Content-Type': 'text/plain' }, { 'Content-Encoding': 'gzip' },
    { 'Content-Length': '999999' }, { 'Sec-Fetch-Site': 'cross-site' },
  ]) await read(post(refresh, headers), 400);
  assert.equal(spy.mock.callCount(), 0);
});

test('rate limiter declines before any exchange', async t => {
  const spy = intercept(t, () => assert.fail());
  const config = { ...env, TOKEN_LIMIT: { limit: async () => ({ success: false }) } };
  await read(post(refresh), 429, config);
  assert.equal(spy.mock.callCount(), 0);
});

test('Pages only accepts the production host and limits exchanges within the isolate', async t => {
  t.mock.method(Date, 'now', () => 1234567);
  const pagesEnv = { ...env, TOKEN_LIMIT: undefined };
  const host = 'https://obsidian-agent-personal-auth.pages.dev';
  const spy = intercept(t, () => Response.json(tokens));
  const exchange = name => new Request(name + '/v1/token', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(refresh),
  });
  await read(exchange('https://preview.obsidian-agent-personal-auth.pages.dev'), 404, pagesEnv);
  await read(new Request(host + '/v1/client'), 200, pagesEnv);
  for (let n = 0; n < 60; n++) await read(exchange(host), 200, pagesEnv);
  await read(exchange(host), 429, pagesEnv);
  assert.equal(spy.mock.callCount(), 60);
});

test('rejects broadened or missing scope, invalid responses, and replay redirects', async t => {
  for (const upstream of [
    () => Response.json({ ...tokens, scope: tokens.scope + ' email' }),
    () => Response.json({ ...tokens, scope: undefined }),
    () => Response.json({ ...tokens, access_token: env.GOOGLE_CLIENT_SECRET }),
    () => Response.json({ ...tokens, expires_in: -1 }),
    () => new Response('unexpected private-error-body'),
    () => { throw Error('private-error-body'); },
  ]) {
    const spy = intercept(t, upstream);
    assert.deepEqual(await read(post(refresh), 503), { error: 'temporarily_unavailable' });
    assert.equal(spy.mock.callCount(), 1);
    spy.mock.restore();
  }
});

test('never follows Google redirects or forwards credentials to their location', async t => {
  const spy = intercept(t, () => Response.redirect('https://other.invalid/'));
  assert.deepEqual(await read(post(refresh), 502), { error: 'temporarily_unavailable' });
  assert.equal(spy.mock.callCount(), 1);
});

test('OAuth denial never echoes Google response values or logs', async t => {
  const log = t.mock.method(console, 'error', () => {});
  for (const error of ['invalid_grant', 'invalid_request']) {
    const spy = intercept(t, () => Response.json({
      error, error_description: 'private-error-body', client_secret: env.GOOGLE_CLIENT_SECRET,
    }, { status: 400 }));
    assert.deepEqual(await read(post(refresh), 400), { error });
    spy.mock.restore();
  }
  assert.equal(log.mock.callCount(), 0);
});
