// Personal Google desktop client. No vault data, token persistence, or client-selected endpoints.
const SCOPE = 'https://www.googleapis.com/auth/drive.file';
const MAX_BYTES = 16384;
const PERSONAL_ORIGIN = 'https://obsidian-agent-personal-auth.pages.dev';

// Pages has no native rate-limit binding. This burst guard is per isolate,
// not a global quota. Keep no IP addresses or token material between calls.
let minute = -1;
let attempts = 0;
function allowLocalBurst() {
  const now = Math.floor(Date.now() / 60000);
  if (minute !== now) {
    minute = now;
    attempts = 0;
  }
  return ++attempts <= 60;
}

function send(status, data) {
  return Response.json(data, {
    status,
    headers: { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' },
  });
}

const unavailable = () => send(503, { error: 'temporarily_unavailable' });
const invalid = () => send(400, { error: 'invalid_request' });

async function readBody(message) {
  const length = Number(message.headers.get('Content-Length') ?? 0);
  if (!Number.isSafeInteger(length) || length < 0 || length > MAX_BYTES || !message.body) return null;
  const reader = message.body.getReader();
  const buffer = new Uint8Array(MAX_BYTES);
  let size = 0;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    if (value.byteLength > MAX_BYTES - size) {
      await reader.cancel();
      return null;
    }
    buffer.set(value, size);
    size += value.byteLength;
  }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, size)));
}

function opaque(value) {
  return typeof value === 'string' && /^[!-~]{1,8192}$/.test(value);
}

function validGrant(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return false;
  const count = Object.keys(data).length;
  if (data.grant_type === 'refresh_token') return count === 2 && opaque(data.refresh_token);
  if (count !== 4 || data.grant_type !== 'authorization_code' || !opaque(data.code) ||
      typeof data.code_verifier !== 'string' || !/^[A-Za-z0-9._~-]{43,128}$/.test(data.code_verifier) ||
      typeof data.redirect_uri !== 'string') return false;
  const match = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})\/$/.exec(data.redirect_uri);
  return match !== null && Number(match[1]) <= 65535;
}

async function exchange(data, id, secret) {
  const upstream = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    // Workers supports manual redirects. Only the exact two response codes below
    // can be processed. Never follow a Location with the caller's credentials.
    redirect: 'manual',
    signal: AbortSignal.timeout(8000),
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ ...data, client_id: id, client_secret: secret }).toString(),
  });
  if (upstream.status !== 200 && upstream.status !== 400) return send(502, { error: 'temporarily_unavailable' });
  const result = await readBody(upstream);
  if (upstream.status === 400) {
    return result?.error === 'invalid_grant' ? send(400, { error: 'invalid_grant' }) : invalid();
  }
  const { access_token, refresh_token, expires_in, scope, token_type } = result;
  if (scope !== SCOPE || token_type !== 'Bearer' || !Number.isSafeInteger(expires_in) ||
      expires_in <= 0 || !opaque(access_token) || access_token.includes(secret) ||
      (refresh_token !== undefined && (!opaque(refresh_token) || refresh_token.includes(secret)))) {
    return unavailable();
  }
  return send(200, { access_token, refresh_token, expires_in, scope, token_type });
}

export default {
  async fetch(request, env) {
    try {
      const { pathname, search, protocol, origin } = new URL(request.url);
      if (!env.TOKEN_LIMIT && origin !== PERSONAL_ORIGIN) return send(404, { error: 'not_found' });
      const client = request.method === 'GET' && pathname === '/v1/client';
      const token = request.method === 'POST' && pathname === '/v1/token';
      if (protocol !== 'https:' || search || (!client && !token)) return send(404, { error: 'not_found' });
      const h = request.headers;
      if (h.has('Origin') || h.has('Sec-Fetch-Site')) return invalid();
      const { GOOGLE_CLIENT_ID: id, GOOGLE_CLIENT_SECRET: secret } = env;
      if (!opaque(id) || !/^[A-Za-z0-9_-]{1,255}\.apps\.googleusercontent\.com$/.test(id) ||
          !opaque(secret)) return unavailable();
      if (client) return send(200, { client_id: id });
      if (h.has('Content-Encoding') ||
          !/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(h.get('Content-Type') || '')) return invalid();
      let data;
      try {
        data = await readBody(request);
      } catch {
        return invalid();
      }
      if (!validGrant(data)) return invalid();
      const allowed = env.TOKEN_LIMIT
        ? (await env.TOKEN_LIMIT.limit({ key: h.get('CF-Connecting-IP') || 'unknown' })).success
        : allowLocalBurst();
      if (!allowed) return send(429, { error: 'rate_limited' });
      return await exchange(data, id, secret);
    } catch {
      // Sending the upstream error or logging it can disclose the grant.
      return unavailable();
    }
  },
};
