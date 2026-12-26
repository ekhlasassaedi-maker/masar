/* Masar reminder service, version 3 (Cloudflare Worker + D1).

   It sends ONE kind of reminder: "record your diary" at the times a phone asks for
   (9 AM on each of the 3 diary days before the clinic visit). It does NOT send dose
   reminders or "how do you feel" check-ins; those were removed on 10 Nov 2026.

   Per phone it stores: a random install ID, the phone's push address and the upcoming
   reminder times. It never receives names, medicines, the visit date itself or diary entries.
   A phone with no upcoming reminder has no row at all.

   Every minute it sends an empty push to each phone with a reminder due. The phone writes the
   notification text itself. A reminder is marked as handled BEFORE it is sent, and only the run that
   made that mark sends it, so it can never be sent twice. If a send fails, that one reminder is
   skipped (the next day's still goes out).

   Phones still on Masar 1.0.1 keep sending dose times; they are accepted and ignored.

   Settings (Worker > Settings > Runtime variables and secrets):
     VAPID_PUBLIC       text    public key (also built into the app)
     VAPID_PRIVATE_JWK  secret  private key as JSON
     VAPID_SUBJECT      text    https://ekhlasassaedi-maker.github.io/masar/
     ALLOWED_ORIGINS    text    https://ekhlasassaedi-maker.github.io
   Bindings: D1 database as DB.  Trigger: Cron  * * * * *  (every minute)
   Table (unchanged): subs(id, endpoint, tz, daily, once, last, updated).
     daily = 'v2' marks a row written by Masar 1.0.2 or later; only those rows are ever sent to. */

const PUSH_HOSTS = [/^web\.push\.apple\.com$/, /^fcm\.googleapis\.com$/, /^updates\.push\.services\.mozilla\.com$/, /^[a-z0-9-]+\.notify\.windows\.com$/];
const WINDOW_MIN = 60;         // a reminder still goes out if the service was up to 60 minutes late
const MAX_SENDS = 40;          // Cloudflare free plan: 50 outgoing requests per run; the rest go out the next minute
const MAX_ONCE = 12;           // reminder times kept per phone
const MAX_AHEAD = 800 * 864e5; // a visit can be saved up to about two years ahead
const MAX_ROWS = 20000;        // refuse new phones beyond this (protects the free allowance from misuse)
const V2 = 'v2';

const b64u = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const b64uStr = s => b64u(new TextEncoder().encode(s));

function corsHeaders(req, env){
  const o = req.headers.get('Origin') || '';
  const allow = (env.ALLOWED_ORIGINS || '').split(',').map(s => s.trim()).filter(Boolean);
  if (!allow.includes(o)) return null;
  return { 'Access-Control-Allow-Origin': o, 'Access-Control-Allow-Methods': 'POST, OPTIONS', 'Access-Control-Allow-Headers': 'content-type', 'Access-Control-Max-Age': '86400', 'Vary': 'Origin' };
}
const reply = (obj, status, cors) => new Response(JSON.stringify(obj), { status: status || 200, headers: Object.assign({ 'content-type': 'application/json', 'cache-control': 'no-store' }, cors || {}) });

export function validEndpoint(ep){
  try { const u = new URL(ep); return u.protocol === 'https:' && ep.length < 1200 && PUSH_HOSTS.some(r => r.test(u.hostname)); } catch (e) { return false; }
}
function safeArr(s){ try { const a = JSON.parse(s || '[]'); return Array.isArray(a) ? a.filter(Number.isFinite) : []; } catch (e) { return []; } }
export function cleanOnce(list, now){
  return [...new Set((Array.isArray(list) ? list : []).filter(n => Number.isFinite(n) && n > now && n < now + MAX_AHEAD).map(n => Math.round(n)))].sort((x, y) => x - y).slice(0, MAX_ONCE);
}
/* what to do with one phone now: { due, keep } — due when a reminder time has just passed; keep = times still ahead */
export function decide(row, now){
  const once = safeArr(row.once);
  return { due: once.some(ms => ms <= now && ms > now - WINDOW_MIN * 6e4), keep: once.filter(ms => ms > now), n: once.length };
}

let keyCache = null; const jwtCache = new Map();
export async function vapidJWT(aud, env, nowSec){
  const now = nowSec || Math.floor(Date.now() / 1000), c = jwtCache.get(aud);
  if (c && c.exp - now > 3600) return c.jwt;
  if (!keyCache) keyCache = await crypto.subtle.importKey('jwk', JSON.parse(env.VAPID_PRIVATE_JWK), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);
  const exp = now + 12 * 3600;
  const h = b64uStr(JSON.stringify({ typ: 'JWT', alg: 'ES256' })), p = b64uStr(JSON.stringify({ aud, exp, sub: env.VAPID_SUBJECT }));
  const sig = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, keyCache, new TextEncoder().encode(h + '.' + p));
  const jwt = h + '.' + p + '.' + b64u(sig);
  jwtCache.set(aud, { jwt, exp });
  return jwt;
}
export async function sendPush(endpoint, env){
  const jwt = await vapidJWT(new URL(endpoint).origin, env);
  const r = await fetch(endpoint, { method: 'POST', headers: { 'TTL': '3600', 'Urgency': 'normal', 'Authorization': 'vapid t=' + jwt + ', k=' + env.VAPID_PUBLIC }, body: '' });
  return r.status;
}

export async function run(env, now){
  now = now || Date.now();
  const { results } = await env.DB.prepare("SELECT id, endpoint, once FROM subs WHERE daily = ?").bind(V2).all();
  const stmts = [], claimed = [];
  for (const row of results || []) {
    const d = decide(row, now);
    if (d.due) {
      if (claimed.length >= MAX_SENDS) continue;              /* untouched: goes out in the next minute, still inside the window */
      /* "AND once = (what we just read)": only one run can win this change, so only one run sends */
      stmts.push(d.keep.length ? env.DB.prepare('UPDATE subs SET once=?, updated=? WHERE id=? AND once=?').bind(JSON.stringify(d.keep), now, row.id, row.once)
                               : env.DB.prepare('DELETE FROM subs WHERE id=? AND once=?').bind(row.id, row.once));
      claimed.push({ row, at: stmts.length - 1 });
    } else if (!d.keep.length) stmts.push(env.DB.prepare('DELETE FROM subs WHERE id=? AND once=?').bind(row.id, row.once));   /* nothing left to do for this phone */
    else if (d.keep.length !== d.n) stmts.push(env.DB.prepare('UPDATE subs SET once=? WHERE id=? AND once=?').bind(JSON.stringify(d.keep), row.id, row.once));
  }
  /* once an hour: drop rows left by Masar 1.0.1 (dose times; never used again) */
  if (new Date(now).getUTCMinutes() === 0) stmts.push(env.DB.prepare('DELETE FROM subs WHERE daily <> ?').bind(V2));
  if (!stmts.length) return 0;
  const res = await env.DB.batch(stmts);                      /* mark first: if this fails nothing is sent, and the next run tries again */
  let sent = 0; const gone = [];
  for (const c of claimed) {
    if (!(res && res[c.at] && res[c.at].meta && res[c.at].meta.changes === 1)) continue;   /* another run already took it */
    let st = 0; try { st = await sendPush(c.row.endpoint, env); } catch (e) { st = 0; }
    if (st >= 200 && st < 300) sent++;
    else if (st === 404 || st === 410) gone.push(env.DB.prepare('DELETE FROM subs WHERE id=?').bind(c.row.id));   /* the phone removed Masar */
  }
  if (gone.length) await env.DB.batch(gone);
  return sent;
}

export default {
  async fetch(req, env){
    const cors = corsHeaders(req, env), url = new URL(req.url);
    if (req.method === 'OPTIONS') return new Response(null, { status: cors ? 204 : 403, headers: cors || {} });
    if (req.method === 'GET' && url.pathname === '/') return reply({ ok: true, service: 'masar-reminders', version: 3 }, 200, cors);
    if (req.method !== 'POST' || !cors) return reply({ error: 'not allowed' }, 403, cors);
    let b; try { b = await req.json(); } catch (e) { return reply({ error: 'bad json' }, 400, cors); }
    if (!b || !/^[a-f0-9]{32}$/.test(b.id || '')) return reply({ error: 'bad id' }, 400, cors);
    const now = Date.now();
    if (url.pathname === '/sync') {
      if (!validEndpoint(b.endpoint)) return reply({ error: 'bad subscription' }, 400, cors);
      if (b.v !== 2) {                                         /* Masar 1.0.1: dose and check-in times are no longer used */
        await env.DB.prepare('DELETE FROM subs WHERE id=?').bind(b.id).run();
        return reply({ ok: true, daily: 0, once: 0, note: 'dose reminders were retired; update Masar' }, 200, cors);
      }
      const once = cleanOnce(b.once, now);
      if (!once.length) { await env.DB.prepare('DELETE FROM subs WHERE id=?').bind(b.id).run(); return reply({ ok: true, once: 0 }, 200, cors); }
      const have = await env.DB.prepare('SELECT 1 AS x FROM subs WHERE id=?').bind(b.id).first();
      if (!have) { const c = await env.DB.prepare('SELECT COUNT(*) AS n FROM subs').first(); if (c && c.n >= MAX_ROWS) return reply({ error: 'full' }, 503, cors); }
      await env.DB.prepare("INSERT INTO subs (id, endpoint, tz, daily, once, last, updated) VALUES (?, ?, '', ?, ?, '', ?) ON CONFLICT(id) DO UPDATE SET endpoint=excluded.endpoint, tz='', daily=excluded.daily, once=excluded.once, last='', updated=excluded.updated")
        .bind(b.id, b.endpoint, V2, JSON.stringify(once), now).run();
      return reply({ ok: true, once: once.length }, 200, cors);
    }
    if (url.pathname === '/remove') {
      await env.DB.prepare('DELETE FROM subs WHERE id=?').bind(b.id).run();
      return reply({ ok: true }, 200, cors);
    }
    if (url.pathname === '/test') {
      let ep = validEndpoint(b.endpoint) ? b.endpoint : '';
      if (!ep) { const row = await env.DB.prepare('SELECT endpoint FROM subs WHERE id=?').bind(b.id).first(); ep = row ? row.endpoint : ''; }
      if (!ep) return reply({ error: 'not found' }, 404, cors);
      const st = await sendPush(ep, env);
      if (st === 404 || st === 410) { await env.DB.prepare('DELETE FROM subs WHERE id=?').bind(b.id).run(); return reply({ error: 'expired' }, 410, cors); }
      return reply({ ok: st >= 200 && st < 300, status: st }, 200, cors);
    }
    return reply({ error: 'not found' }, 404, cors);
  },
  async scheduled(event, env, ctx){ ctx.waitUntil(run(env, event.scheduledTime)); }
};
