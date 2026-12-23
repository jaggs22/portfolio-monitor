/* auth.js: accounts. Sign in or create an account (full name, email, password), and the profile window
   (edit name and email, change password, sign out, delete account). The server keeps only a password hash;
   this device keeps the session token and the investor's own workspace. */
(function () {
  'use strict';
  const { h, btn, store, toast, win, note } = window.UI;
  const CFG = window.APP_CONFIG || {};

  async function api(path, body) {
    const token = store.token();
    const r = await fetch('/api/auth/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: Object.assign({ 'content-type': 'application/json' }, token ? { authorization: 'Bearer ' + token } : {}),
      body: body === undefined ? undefined : JSON.stringify(body)
    });
    let j = {};
    try { j = await r.json(); } catch (e) { j = { error: 'The server sent an unexpected answer.' }; }
    return { ok: r.ok, status: r.status, data: j };
  }

  /* Checks the saved session when the app opens. Returns 'ok', 'signed-out', or 'offline' (keep going on what is saved). */
  async function check() {
    if (!store.account() || !store.token()) return 'signed-out';
    try {
      const r = await api('me');
      if (r.ok && r.data.user) { store.updateAccount(r.data.user); return 'ok'; }
      if (r.status === 401) { store.signOut(); return 'signed-out'; }
      return 'offline';
    } catch (e) { return 'offline'; }
  }

  const field = (label, attrs) => {
    const inp = h('input', Object.assign({ class: 'gate-in au-in' }, attrs));
    const err = h('small', { class: 'au-err', role: 'alert' });
    return { inp, err, el: h('label', { class: 'au-f' }, h('span', null, label), inp, err) };
  };
  function showErr(fields, res, fallback) {
    Object.values(fields).forEach((f) => { f.err.textContent = ''; f.inp.removeAttribute('aria-invalid'); });
    const msg = (res && res.data && res.data.error) || fallback;
    const f = res && res.data && res.data.field && fields[res.data.field];
    if (f) { f.err.textContent = msg; f.inp.setAttribute('aria-invalid', 'true'); f.inp.focus(); return null; }
    return msg;
  }

  /* The sign-in screen. mode: 'in' or 'up'. */
  function gate(host, mode) {
    let seen = false; try { seen = !!localStorage.getItem('auth_seen'); } catch (e) { /* ignore */ }
    mode = mode || (seen ? 'in' : 'up');
    const F = mode === 'up'
      ? { fullName: field('Full name', { type: 'text', autocomplete: 'name', maxlength: '80', autocapitalize: 'words' }),
          email: field('Email', { type: 'email', autocomplete: 'email', maxlength: '254', inputmode: 'email' }),
          password: field('Password', { type: 'password', autocomplete: 'new-password', maxlength: '200' }),
          confirm: field('Confirm password', { type: 'password', autocomplete: 'new-password', maxlength: '200' }) }
      : { email: field('Email', { type: 'email', autocomplete: 'email', maxlength: '254', inputmode: 'email' }),
          password: field('Password', { type: 'password', autocomplete: 'current-password', maxlength: '200' }) };
    const formErr = h('p', { class: 'au-form-err', role: 'alert' });
    let busy = false;
    const submit = async (e) => {
      if (e) e.preventDefault();
      if (busy) return;
      formErr.textContent = '';
      if (mode === 'up' && F.password.inp.value !== F.confirm.inp.value) { showErr(F, { data: { field: 'confirm', error: 'The passwords do not match.' } }); return; }
      busy = true; go.disabled = true; go.textContent = mode === 'up' ? 'Creating your account…' : 'Signing in…';
      let res = null;
      try {
        res = mode === 'up'
          ? await api('signup', { fullName: F.fullName.inp.value, email: F.email.inp.value, password: F.password.inp.value })
          : await api('login', { email: F.email.inp.value, password: F.password.inp.value });
      } catch (x) { res = null; }
      busy = false; go.disabled = false; go.textContent = mode === 'up' ? 'Create account' : 'Sign in';
      if (res && res.ok && res.data.token) {
        store.signIn(res.data.user, res.data.token);
        try { localStorage.setItem('auth_seen', '1'); } catch (x) { /* ignore */ }
        location.reload();
        return;
      }
      const m = showErr(F, res, res ? 'Something went wrong. Try again.' : 'No connection to Moat Monitor. Check your internet and try again.');
      if (m) formErr.textContent = m;
    };
    const go = h('button', { type: 'submit', class: 'btn primary' }, mode === 'up' ? 'Create account' : 'Sign in');
    const form = h('form', { class: 'au-form', novalidate: '', onsubmit: submit },
      Object.values(F).map((f) => f.el),
      mode === 'up' ? h('small', { class: 'au-hint' }, 'At least 8 characters, with letters and numbers.') : null,
      formErr, go);
    const view = h('div', { class: 'gate' }, h('div', { class: 'gate-card au-card' },
      UI.logo('gate-mark'),
      h('h1', null, CFG.appName || 'Moat Monitor'),
      h('p', { class: 'gate-sub' }, 'AI Native Equity Research'),
      h('h2', { class: 'au-title' }, mode === 'up' ? 'Create your account' : 'Sign in'),
      form,
      h('p', { class: 'gate-note' }, mode === 'up' ? 'Already have an account? ' : 'New to Moat Monitor? ',
        h('button', { type: 'button', class: 'linkish', onclick: () => gate(host, mode === 'up' ? 'in' : 'up') }, mode === 'up' ? 'Sign in' : 'Create an account')),
      mode === 'in' ? h('p', { class: 'gate-note' }, 'Forgot your password? Email the Moat Monitor team and we will reset it.') : null,
      h('p', { class: 'gate-note' }, 'Your password is stored only as a secure hash. Your book, notes and documents stay on this device.')));
    host.replaceChildren(view);
    setTimeout(() => Object.values(F)[0].inp.focus(), 50);
  }

  /* Profile window. */
  function profile() {
    const a = store.account() || {};
    const P = { fullName: field('Full name', { type: 'text', value: a.fullName || '', autocomplete: 'name', maxlength: '80' }),
      email: field('Email', { type: 'email', value: a.email || '', autocomplete: 'email', maxlength: '254' }),
      password: field('Current password (only to change your email)', { type: 'password', autocomplete: 'current-password' }) };
    const W = { current: field('Current password', { type: 'password', autocomplete: 'current-password' }),
      next: field('New password', { type: 'password', autocomplete: 'new-password' }),
      confirm: field('Confirm new password', { type: 'password', autocomplete: 'new-password' }) };
    const D = { password: field('Password', { type: 'password', autocomplete: 'current-password' }) };
    const msg1 = h('p', { class: 'au-form-err', role: 'alert' }), msg2 = h('p', { class: 'au-form-err', role: 'alert' }), msg3 = h('p', { class: 'au-form-err', role: 'alert' });
    const saveProfile = async () => {
      msg1.textContent = '';
      const body = { fullName: P.fullName.inp.value, email: P.email.inp.value };
      if (P.password.inp.value) body.password = P.password.inp.value;
      const r = await api('profile', body).catch(() => null);
      if (r && r.ok) { store.updateAccount(r.data.user); P.password.inp.value = ''; toast('Profile saved'); return; }
      if (r && r.status === 401 && !r.data.field) { store.signOut(); location.reload(); return; }
      const m = showErr(P, r, 'Could not save. Check your connection.'); if (m) msg1.textContent = m;
    };
    const savePassword = async () => {
      msg2.textContent = '';
      if (W.next.inp.value !== W.confirm.inp.value) { showErr(W, { data: { field: 'confirm', error: 'The passwords do not match.' } }); return; }
      const r = await api('password', { current: W.current.inp.value, next: W.next.inp.value }).catch(() => null);
      if (r && r.ok) { Object.values(W).forEach((f) => { f.inp.value = ''; }); toast('Password changed. Other devices have been signed out.'); return; }
      const m = showErr(W, r, 'Could not change the password. Check your connection.'); if (m) msg2.textContent = m;
    };
    const signOut = async () => { try { await api('logout', {}); } catch (e) { /* offline: sign out here anyway */ } store.signOut(); location.reload(); };
    const del = async () => {
      msg3.textContent = '';
      if (!confirm('Delete your Moat Monitor account? This cannot be undone. Your book and notes on this device stay until you clear them.')) return;
      const r = await api('delete', { password: D.password.inp.value }).catch(() => null);
      if (r && r.ok) { store.signOut(); location.reload(); return; }
      const m = showErr(D, r, 'Could not delete the account. Check your connection.'); if (m) msg3.textContent = m;
    };
    win.open({ title: 'Your profile', eyebrow: a.email || 'Account', key: 'profile', build: () => h('div', { class: 'stack au-prof' },
      h('section', null, h('h3', null, 'Profile'), P.fullName.el, P.email.el, P.password.el, msg1, btn('Save profile', saveProfile, 'primary small')),
      h('section', null, h('h3', null, 'Password'), W.current.el, W.next.el, W.confirm.el, h('small', { class: 'au-hint' }, 'At least 8 characters, with letters and numbers.'), msg2, btn('Change password', savePassword, 'small')),
      h('section', null, h('h3', null, 'Sign out'), h('p', { class: 'small muted' }, 'Signs this device out. Your book, notes and documents stay saved here for when you sign back in.'), btn('Sign out', signOut, 'small')),
      h('section', null, h('h3', null, 'Delete account'), D.password.el, msg3, btn('Delete my account', del, 'small danger')),
      note(`Member since ${a.createdAt ? new Date(a.createdAt).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }) : '–'}.`)) });
  }

  window.Auth = { api, check, gate, profile, signOut: async () => { try { await api('logout', {}); } catch (e) { /* ignore */ } store.signOut(); location.reload(); } };
})();
