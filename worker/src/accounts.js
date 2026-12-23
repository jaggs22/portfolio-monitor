/* Accounts: full name, email and password, held in one SQLite-backed Durable Object (free on the Workers plan).
   - Passwords are never stored: only PBKDF2-SHA256 hashes (100,000 iterations, 16-byte random salt).
   - A sign-in returns a random 256-bit session token; only its SHA-256 is stored, with a 30-day expiry.
   - Five wrong passwords for one email lock sign-in for that email for 15 minutes.
   The app sends the token as "Authorization: Bearer <token>". Routes: POST /api/auth/signup, POST /api/auth/login,
   GET /api/auth/me, POST /api/auth/logout, GET and POST /api/auth/data (the investor's book), POST /api/auth/profile, POST /api/auth/password, POST /api/auth/delete. */

const ITER = 100000;
const SESSION_DAYS = 30;
const LOCK_FAILS = 5, LOCK_MIN = 15;
const SECTIONS = ['book', 'research', 'chat'];
const enc = new TextEncoder();
const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
const rand = (n) => crypto.getRandomValues(new Uint8Array(n));
const sha = async (s) => b64(await crypto.subtle.digest('SHA-256', enc.encode(s)));
async function pbkdf2(password, salt) {
  const key = await crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveBits']);
  return b64(await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations: ITER }, key, 256));
}
const same = (a, b) => { if (a.length !== b.length) return false; let x = 0; for (let i = 0; i < a.length; i++) x |= a.charCodeAt(i) ^ b.charCodeAt(i); return x === 0; };
const json = (b, s = 200) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' } });
const EMAIL = /^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,24}$/;
const normEmail = (e) => String(e || '').trim().toLowerCase();
const cleanName = (n) => String(n || '').trim().replace(/\s+/g, ' ').slice(0, 80);
export function passwordProblem(p) {
  p = String(p || '');
  if (p.length < 8) return 'Use at least 8 characters.';
  if (p.length > 200) return 'Use at most 200 characters.';
  if (!/[A-Za-z]/.test(p) || !/[0-9]/.test(p)) return 'Use both letters and numbers.';
  return null;
}
const pub = (u) => ({ id: u.id, fullName: u.fullName, email: u.email, createdAt: u.createdAt, hasRecovery: !!u.rcHash });
/* Recovery code: shown once, kept only as a hash. It resets the password without email (no mail service is needed). */
const ALPH = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const newCode = () => Array.from(rand(20), (b) => ALPH[b % ALPH.length]).join('').replace(/(.{5})(?=.)/g, '$1-');
const normCode = (c) => String(c || '').toUpperCase().replace(/[^A-Z0-9]/g, '');

/* Logic over a key-value store with get/put/delete (Durable Object storage, or a Map in tests). */
export function makeAccounts(st, now = () => Date.now()) {
  async function newSession(uid) {
    const token = b64(rand(32));
    await st.put('s:' + await sha(token), { uid, exp: now() + SESSION_DAYS * 864e5 });
    return token;
  }
  async function userFromToken(token) {
    if (!token) return null;
    const k = 's:' + await sha(token), s = await st.get(k);
    if (!s) return null;
    if (s.exp < now()) { await st.delete(k); return null; }
    const u = await st.get('u:' + s.uid);
    return u ? { u, key: k } : null;
  }
  async function checkPassword(u, password) {
    const h = await pbkdf2(String(password || ''), unb64(u.salt));
    return same(h, u.hash);
  }
  async function dropSessions(uid, keep) {
    const ids = (await st.get('us:' + uid)) || [];
    await Promise.all(ids.filter((k) => k !== keep).map((k) => st.delete(k)));
    await st.put('us:' + uid, keep ? [keep] : []);
  }
  async function track(uid, token) { const k = 's:' + await sha(token); const ids = ((await st.get('us:' + uid)) || []).slice(-19); ids.push(k); await st.put('us:' + uid, ids); }

  return {
    async signup(b) {
      const fullName = cleanName(b.fullName), email = normEmail(b.email);
      if (fullName.length < 2) return json({ error: 'Enter your full name.', field: 'fullName' }, 400);
      if (!EMAIL.test(email)) return json({ error: 'Enter a valid email address.', field: 'email' }, 400);
      const pp = passwordProblem(b.password);
      if (pp) return json({ error: pp, field: 'password' }, 400);
      if (await st.get('e:' + email)) return json({ error: 'An account with this email already exists. Sign in instead.', field: 'email' }, 409);
      const id = 'u_' + b64(rand(12)), salt = rand(16);
      const code = newCode();
      const u = { id, fullName, email, salt: b64(salt), hash: await pbkdf2(String(b.password), salt), createdAt: new Date(now()).toISOString(), rcHash: await sha(normCode(code)) };
      await st.put('u:' + id, u);
      await st.put('e:' + email, id);
      const token = await newSession(id);
      await track(id, token);
      return json({ token, user: pub(u), recoveryCode: code }, 201);
    },
    async login(b) {
      const email = normEmail(b.email);
      const lk = 'f:' + email, f = (await st.get(lk)) || { n: 0, at: 0 };
      if (f.n >= LOCK_FAILS && now() - f.at < LOCK_MIN * 60e3) return json({ error: `Too many wrong passwords. Try again in ${Math.ceil((LOCK_MIN * 60e3 - (now() - f.at)) / 60e3)} minutes.` }, 429);
      const id = await st.get('e:' + email), u = id ? await st.get('u:' + id) : null;
      // Hash even for unknown emails, so a wrong email takes as long as a wrong password.
      const ok = u ? await checkPassword(u, b.password) : (await pbkdf2(String(b.password || ''), rand(16)), false);
      if (!ok) {
        await st.put(lk, { n: (now() - f.at < LOCK_MIN * 60e3 ? f.n : 0) + 1, at: now() });
        return json({ error: 'That email and password do not match an account.' }, 401);
      }
      await st.delete(lk);
      const token = await newSession(u.id);
      await track(u.id, token);
      return json({ token, user: pub(u) });
    },
    async me(token) { const x = await userFromToken(token); return x ? json({ user: pub(x.u) }) : json({ error: 'Signed out' }, 401); },
    async logout(token) { const x = await userFromToken(token); if (x) await st.delete(x.key); return json({ ok: true }); },
    async profile(token, b) {
      const x = await userFromToken(token);
      if (!x) return json({ error: 'Signed out' }, 401);
      const u = x.u, fullName = b.fullName !== undefined ? cleanName(b.fullName) : u.fullName, email = b.email !== undefined ? normEmail(b.email) : u.email;
      if (fullName.length < 2) return json({ error: 'Enter your full name.', field: 'fullName' }, 400);
      if (!EMAIL.test(email)) return json({ error: 'Enter a valid email address.', field: 'email' }, 400);
      if (email !== u.email) {
        if (!(await checkPassword(u, b.password))) return json({ error: 'Enter your current password to change your email.', field: 'password' }, 401);
        if (await st.get('e:' + email)) return json({ error: 'Another account already uses this email.', field: 'email' }, 409);
        await st.delete('e:' + u.email);
        await st.put('e:' + email, u.id);
      }
      Object.assign(u, { fullName, email });
      await st.put('u:' + u.id, u);
      return json({ user: pub(u) });
    },
    async password(token, b) {
      const x = await userFromToken(token);
      if (!x) return json({ error: 'Signed out' }, 401);
      if (!(await checkPassword(x.u, b.current))) return json({ error: 'Your current password is not right.', field: 'current' }, 401);
      const pp = passwordProblem(b.next);
      if (pp) return json({ error: pp, field: 'next' }, 400);
      const salt = rand(16);
      x.u.salt = b64(salt); x.u.hash = await pbkdf2(String(b.next), salt);
      await st.put('u:' + x.u.id, x.u);
      await dropSessions(x.u.id, x.key); // other devices are signed out
      return json({ ok: true });
    },
    /* The investor's workspace, so it follows them to any device: sections "book" (positions as shares, entry prices,
       setup), "research" (notes, disputes, their own research and settings) and "chat" (conversations). */
    async getData(token) {
      const x = await userFromToken(token);
      if (!x) return json({ error: 'Signed out' }, 401);
      const out = {};
      for (const sec of SECTIONS) { const v = await st.get(`d:${x.u.id}:${sec}`); if (v) out[sec] = v; }
      const legacy = await st.get('d:' + x.u.id); // book saved before sections existed
      if (legacy && !out.book) out.book = { data: { holdings: legacy.holdings, holdings_usd: true, onboarded: legacy.onboarded }, updatedAt: legacy.updatedAt };
      return json({ sections: out, data: out.book ? Object.assign({}, out.book.data, { updatedAt: out.book.updatedAt }) : null });
    },
    async putData(token, b) {
      const x = await userFromToken(token);
      if (!x) return json({ error: 'Signed out' }, 401);
      const sec = b && b.section ? String(b.section) : 'book';
      if (!SECTIONS.includes(sec)) return json({ error: 'Unknown section' }, 400);
      const data = b && b.data;
      if (!data || typeof data !== 'object') return json({ error: 'Nothing to save' }, 400);
      const text = JSON.stringify(data);
      if (text.length > 100 * 1024) return json({ error: 'Too large to sync' }, 413);
      const saved = { data: JSON.parse(text), updatedAt: now() };
      await st.put(`d:${x.u.id}:${sec}`, saved);
      return json({ ok: true, section: sec, updatedAt: saved.updatedAt });
    },
    async reset(b) {
      const email = normEmail(b.email);
      const lk = 'f:' + email, f = (await st.get(lk)) || { n: 0, at: 0 };
      if (f.n >= LOCK_FAILS && now() - f.at < LOCK_MIN * 60e3) return json({ error: `Too many attempts. Try again in ${Math.ceil((LOCK_MIN * 60e3 - (now() - f.at)) / 60e3)} minutes.` }, 429);
      const id = await st.get('e:' + email), u = id ? await st.get('u:' + id) : null;
      const ok = !!(u && u.rcHash && same(await sha(normCode(b.code)), u.rcHash));
      if (!ok) { await st.put(lk, { n: (now() - f.at < LOCK_MIN * 60e3 ? f.n : 0) + 1, at: now() }); return json({ error: 'That email and recovery code do not match.', field: 'code' }, 401); }
      const pp = passwordProblem(b.next);
      if (pp) return json({ error: pp, field: 'next' }, 400);
      await st.delete(lk);
      const salt = rand(16), code = newCode();
      Object.assign(u, { salt: b64(salt), hash: await pbkdf2(String(b.next), salt), rcHash: await sha(normCode(code)) });
      await st.put('u:' + u.id, u);
      await dropSessions(u.id, null); // every device signs in again
      const token = await newSession(u.id);
      await track(u.id, token);
      return json({ token, user: pub(u), recoveryCode: code });
    },
    async newRecovery(token, b) {
      const x = await userFromToken(token);
      if (!x) return json({ error: 'Signed out' }, 401);
      if (!(await checkPassword(x.u, b.password))) return json({ error: 'Your password is not right.', field: 'password' }, 401);
      const code = newCode();
      x.u.rcHash = await sha(normCode(code));
      await st.put('u:' + x.u.id, x.u);
      return json({ recoveryCode: code, user: pub(x.u) });
    },
    async remove(token, b) {
      const x = await userFromToken(token);
      if (!x) return json({ error: 'Signed out' }, 401);
      if (!(await checkPassword(x.u, b.password))) return json({ error: 'Your password is not right.', field: 'password' }, 401);
      await dropSessions(x.u.id, null);
      await st.delete('us:' + x.u.id); await st.delete('e:' + x.u.email); await st.delete('u:' + x.u.id); await st.delete('d:' + x.u.id);
      for (const sec of SECTIONS) await st.delete(`d:${x.u.id}:${sec}`);
      return json({ ok: true });
    },
  };
}

export async function route(request, A) {
  const path = new URL(request.url).pathname.replace(/^\/api\/auth\/?/, '');
  const token = ((request.headers.get('authorization') || '').match(/^Bearer\s+(\S+)$/i) || [])[1] || '';
  if (path === 'me' && request.method === 'GET') return A.me(token);
  if (path === 'data' && request.method === 'GET') return A.getData(token);
  if (request.method !== 'POST') return json({ error: 'method not allowed' }, 405);
  let b = {};
  try { b = await request.json(); } catch (e) { b = {}; }
  if (path === 'signup') return A.signup(b);
  if (path === 'login') return A.login(b);
  if (path === 'reset') return A.reset(b);
  if (path === 'recovery') return A.newRecovery(token, b);
  if (path === 'logout') return A.logout(token);
  if (path === 'profile') return A.profile(token, b);
  if (path === 'password') return A.password(token, b);
  if (path === 'delete') return A.remove(token, b);
  if (path === 'data') return A.putData(token, b);
  return json({ error: 'unknown route' }, 404);
}

export class Accounts {
  constructor(state) { this.A = makeAccounts(state.storage); }
  fetch(request) { return route(request, this.A); }
}
