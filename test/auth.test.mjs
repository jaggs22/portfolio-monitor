import assert from 'node:assert/strict';
import { handle, _authTest } from '../worker/src/index.js';
import { passwordProblem } from '../worker/src/accounts.js';
const env = { REPO: 'me/repo' };
const call = (path, body, token, method) => handle(new Request('https://x.dev/api/auth/' + path, { method: method || (body ? 'POST' : 'GET'), headers: Object.assign({ 'content-type': 'application/json' }, token ? { authorization: 'Bearer ' + token } : {}), body: body ? JSON.stringify(body) : undefined }), env, {});
_authTest.reset();
assert.equal(passwordProblem('short1'), 'Use at least 8 characters.');
assert.equal(passwordProblem('longpassword'), 'Use both letters and numbers.');
assert.equal(passwordProblem('longpass1'), null);

let r = await call('signup', { fullName: 'Girish Kumar', email: 'G@Example.com', password: 'weak' });
assert.equal(r.status, 400); assert.equal((await r.json()).field, 'password');
r = await call('signup', { fullName: 'Girish Kumar', email: 'not-an-email', password: 'Moat2026x' });
assert.equal(r.status, 400);
r = await call('signup', { fullName: '  Girish   Kumar ', email: 'G@Example.com', password: 'Moat2026x' });
assert.equal(r.status, 201);
let j = await r.json();
assert.equal(j.user.email, 'g@example.com'); assert.equal(j.user.fullName, 'Girish Kumar'); assert.ok(j.token.length > 30);
assert.ok(!('hash' in j.user) && !('salt' in j.user), 'no secrets in the profile');
const t1 = j.token;
r = await call('signup', { fullName: 'Someone', email: 'g@example.com', password: 'Moat2026x' }); assert.equal(r.status, 409, 'duplicate email');
r = await call('me', null, t1); assert.equal(r.status, 200); assert.equal((await r.json()).user.fullName, 'Girish Kumar');
r = await call('me', null, 'nonsense'); assert.equal(r.status, 401);
r = await call('login', { email: 'g@example.com', password: 'wrong1234' }); assert.equal(r.status, 401);
r = await call('login', { email: 'nobody@example.com', password: 'wrong1234' }); assert.equal(r.status, 401, 'unknown email gives the same answer');
r = await call('login', { email: ' G@EXAMPLE.com ', password: 'Moat2026x' }); assert.equal(r.status, 200);
const t2 = (await r.json()).token;
// profile: name change free, email change needs password
r = await call('profile', { fullName: 'Girish K' }, t2); assert.equal((await r.json()).user.fullName, 'Girish K');
r = await call('profile', { email: 'girish@example.com' }, t2); assert.equal(r.status, 401);
r = await call('profile', { email: 'girish@example.com', password: 'Moat2026x' }, t2); assert.equal((await r.json()).user.email, 'girish@example.com');
r = await call('login', { email: 'g@example.com', password: 'Moat2026x' }); assert.equal(r.status, 401, 'old email no longer signs in');
// password change signs out other sessions
r = await call('password', { current: 'Moat2026x', next: 'NewPass2027' }, t2); assert.equal(r.status, 200);
r = await call('me', null, t1); assert.equal(r.status, 401, 'other device signed out');
r = await call('me', null, t2); assert.equal(r.status, 200, 'this device stays signed in');
// the book follows the account
r = await call('data', null, t2); assert.equal((await r.json()).data, null);
r = await call('data', { section: 'book', data: { holdings: [{ ticker: 'V', shares: 10, cost: 300, at: 1 }], onboarded: true } }, t2); assert.equal(r.status, 200);
r = await call('data', { section: 'research', data: { notes: { V: [{ id: 'n1', text: 'mine' }] } } }, t2); assert.equal(r.status, 200);
r = await call('data', { section: 'nope', data: {} }, t2); assert.equal(r.status, 400);
r = await call('data', null, t2); j = await r.json(); assert.equal(j.data.holdings[0].shares, 10); assert.ok(j.data.updatedAt);
assert.equal(j.sections.research.data.notes.V[0].text, 'mine');
r = await call('data', null, 'bad'); assert.equal(r.status, 401);
r = await call('data', { section: 'chat', data: { big: 'x'.repeat(110000) } }, t2); assert.equal(r.status, 413);
// recovery code resets the password and signs every device out
r = await call('signup', { fullName: 'Rec Over', email: 'rec@example.com', password: 'Moat2026x' }); j = await r.json();
assert.ok(/^[A-Z2-9]{5}(-[A-Z2-9]{5}){3}$/.test(j.recoveryCode), 'recovery code shown once at sign-up');
const tr = j.token, code1 = j.recoveryCode;
r = await call('reset', { email: 'rec@example.com', code: 'WRONG-CODE', next: 'Fresh2027x' }); assert.equal(r.status, 401);
r = await call('reset', { email: 'rec@example.com', code: code1.toLowerCase().replace(/-/g, ' '), next: 'Fresh2027x' }); assert.equal(r.status, 200);
j = await r.json(); assert.ok(j.token && j.recoveryCode && j.recoveryCode !== code1, 'a new code replaces the used one');
r = await call('me', null, tr); assert.equal(r.status, 401, 'old sessions signed out');
r = await call('login', { email: 'rec@example.com', password: 'Fresh2027x' }); assert.equal(r.status, 200);
r = await call('reset', { email: 'rec@example.com', code: code1, next: 'Again2027x' }); assert.equal(r.status, 401, 'a used code does not work twice');
// lockout after five wrong passwords
for (let i = 0; i < 5; i++) await call('login', { email: 'girish@example.com', password: 'bad' + i + 'xxxxx' });
r = await call('login', { email: 'girish@example.com', password: 'NewPass2027' }); assert.equal(r.status, 429, 'locked');
// logout and delete
r = await call('logout', {}, t2); assert.equal(r.status, 200);
r = await call('me', null, t2); assert.equal(r.status, 401);
_authTest.reset();
r = await call('signup', { fullName: 'Del Me', email: 'd@example.com', password: 'Moat2026x' }); const t3 = (await r.json()).token;
r = await call('delete', { password: 'nope12345' }, t3); assert.equal(r.status, 401);
r = await call('delete', { password: 'Moat2026x' }, t3); assert.equal(r.status, 200);
r = await call('login', { email: 'd@example.com', password: 'Moat2026x' }); assert.equal(r.status, 401);
console.log('auth tests passed');
