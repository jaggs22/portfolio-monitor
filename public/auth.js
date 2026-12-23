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

  /* Shown once after sign-up or a reset: the code that resets the password if it is forgotten. */
  function showCode(host, code, then) {
    const copy = btn('Copy', () => { try { navigator.clipboard.writeText(code); toast('Copied'); } catch (e) { /* ignore */ } }, 'small');
    const save = btn('Save as a file', () => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([`Moat Monitor recovery code\n${code}\n\nKeep it somewhere safe. It resets your password if you forget it, and works once.\n`], { type: 'text/plain' })); a.download = 'Moat Monitor recovery code.txt'; a.click(); }, 'small');
    const ok = h('input', { type: 'checkbox', id: 'rc-ok' });
    const go = h('button', { type: 'button', class: 'btn primary', disabled: '' }, 'Continue');
    ok.addEventListener('change', () => { go.disabled = !ok.checked; });
    go.addEventListener('click', then);
    host.replaceChildren(h('div', { class: 'gate' }, h('div', { class: 'gate-card au-card' },
      UI.logo('gate-mark'), h('h2', { class: 'au-title' }, 'Save your recovery code'),
      h('p', { class: 'gate-note', style: { textAlign: 'left' } }, 'If you forget your password, this code resets it. It is shown only now, works once, and a new one is issued each time you use it.'),
      h('div', { class: 'rc-code', 'aria-label': 'Recovery code' }, code),
      h('div', { class: 'rc-acts' }, copy, save),
      h('label', { class: 'au-check' }, ok, h('span', null, 'I have saved my recovery code')), go)));
  }
  const LEGAL = {
    privacy: ['Privacy notice', [
      'Moat Monitor is run by Jagannadha Rao Surya Vijapurapu in Singapore. This notice explains what personal data the app keeps and why, in line with Singapore\'s Personal Data Protection Act 2012 (PDPA).',
      'What we keep on our server: your full name, email address, a hash of your password (never the password itself), a hash of your recovery code, your sign-in sessions, and the workspace you choose to save to your account (your book, notes, disputes, your own research and chat history), so it is the same on every device.',
      'What stays on your device: documents you attach to the chat, and keys for AI accounts you connect. Documents are sent to an AI provider only as part of a message you send.',
      'AI providers: the built-in analyst sends your messages, with the research context, to Google (Gemini), Groq or NVIDIA. If you connect your own AI account, messages go to that provider under its terms. Do not share confidential information in the chat.',
      'Why: to run your account and the app. We do not sell your data or use it for advertising. We keep it until you delete your account; deleting it removes your profile, sessions and saved workspace from our server.',
      'Your rights: you may ask for access to or correction of your data, or withdraw consent by deleting your account in Your profile. Questions: contact the Moat Monitor team.'
    ]],
    terms: ['Terms of use', [
      'Moat Monitor is a research tool. Nothing in it is investment advice, a recommendation, or an offer to buy or sell any security. Ratings, targets and models are opinions based on stated assumptions and can be wrong. Make your own decisions, and consult a licensed adviser where appropriate.',
      'Data comes from public filings and market-data providers and may be delayed, incomplete or wrong. No warranty is given as to accuracy or fitness for any purpose, and to the extent permitted by law we are not liable for losses from using the app.',
      'The research content (write-ups, ratings, models) is proprietary: you may use it for your own research but not republish or redistribute it. The app\'s source code is open source under the Apache License 2.0.',
      'Keep your password and recovery code safe; you are responsible for activity on your account. We may suspend accounts that misuse the service. These terms are governed by the laws of Singapore.'
    ]]
  };
  function legal(which) {
    const [title, paras] = LEGAL[which];
    win.open({ title, eyebrow: 'Moat Monitor · December 2026', key: 'legal-' + which, build: () => h('div', { class: 'read' }, paras.map((x) => h('p', null, x)), note('This notice is a plain-language summary prepared for a pilot; have it reviewed by a lawyer before a wider launch.')) });
  }
  const linkBtn = (label, fn) => h('button', { type: 'button', class: 'linkish', onclick: fn }, label);

  /* The sign-in screen. mode: 'in', 'up' or 'reset'. */
  function gate(host, mode) {
    let seen = false; try { seen = !!localStorage.getItem('auth_seen'); } catch (e) { /* ignore */ }
    mode = mode || (seen ? 'in' : 'up');
    if (mode === 'reset') return resetGate(host);
    const F = mode === 'up'
      ? { fullName: field('Full name', { type: 'text', autocomplete: 'name', maxlength: '80', autocapitalize: 'words' }),
          email: field('Email', { type: 'email', autocomplete: 'email', maxlength: '254', inputmode: 'email' }),
          password: field('Password', { type: 'password', autocomplete: 'new-password', maxlength: '200' }),
          confirm: field('Confirm password', { type: 'password', autocomplete: 'new-password', maxlength: '200' }) }
      : { email: field('Email', { type: 'email', autocomplete: 'email', maxlength: '254', inputmode: 'email' }),
          password: field('Password', { type: 'password', autocomplete: 'current-password', maxlength: '200' }) };
    const formErr = h('p', { class: 'au-form-err', role: 'alert' });
    const agree = h('input', { type: 'checkbox' });
    agree.addEventListener('change', () => { if (agree.checked) formErr.textContent = ''; });
    let busy = false;
    const submit = async (e) => {
      if (e) e.preventDefault();
      if (busy) return;
      formErr.textContent = '';
      if (mode === 'up' && F.password.inp.value !== F.confirm.inp.value) { showErr(F, { data: { field: 'confirm', error: 'The passwords do not match.' } }); return; }
      if (mode === 'up' && !agree.checked) { formErr.textContent = 'Please agree to the privacy notice and terms of use to create an account.'; return; }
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
        if (res.data.recoveryCode) { showCode(host, res.data.recoveryCode, () => location.reload()); return; }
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
      mode === 'up' ? h('label', { class: 'au-check' }, agree, h('span', null, 'I agree to the ', linkBtn('privacy notice', () => legal('privacy')), ' and ', linkBtn('terms of use', () => legal('terms')), '.')) : null,
      formErr, go);
    const view = h('div', { class: 'gate' }, h('div', { class: 'gate-card au-card' },
      UI.logo('gate-mark'),
      h('h1', null, CFG.appName || 'Moat Monitor'),
      h('p', { class: 'gate-sub' }, 'AI Native Equity Research'),
      h('h2', { class: 'au-title' }, mode === 'up' ? 'Create your account' : 'Sign in'),
      form,
      h('p', { class: 'gate-note' }, mode === 'up' ? 'Already have an account? ' : 'New to Moat Monitor? ',
        h('button', { type: 'button', class: 'linkish', onclick: () => gate(host, mode === 'up' ? 'in' : 'up') }, mode === 'up' ? 'Sign in' : 'Create an account')),
      mode === 'in' ? h('p', { class: 'gate-note' }, linkBtn('Forgot your password?', () => gate(host, 'reset'))) : null,
      h('p', { class: 'gate-note' }, 'Your password is stored only as a secure hash. ', linkBtn('Privacy', () => legal('privacy')), ' · ', linkBtn('Terms', () => legal('terms')))));
    host.replaceChildren(view);
    setTimeout(() => Object.values(F)[0].inp.focus(), 50);
  }

  function resetGate(host) {
    const F = { email: field('Email', { type: 'email', autocomplete: 'email' }), code: field('Recovery code', { type: 'text', autocomplete: 'off', autocapitalize: 'characters', placeholder: 'XXXXX-XXXXX-XXXXX-XXXXX' }),
      next: field('New password', { type: 'password', autocomplete: 'new-password' }), confirm: field('Confirm new password', { type: 'password', autocomplete: 'new-password' }) };
    const formErr = h('p', { class: 'au-form-err', role: 'alert' });
    const go = h('button', { type: 'submit', class: 'btn primary' }, 'Reset password');
    const submit = async (e) => {
      e.preventDefault(); formErr.textContent = '';
      if (F.next.inp.value !== F.confirm.inp.value) { showErr(F, { data: { field: 'confirm', error: 'The passwords do not match.' } }); return; }
      go.disabled = true;
      const r = await api('reset', { email: F.email.inp.value, code: F.code.inp.value, next: F.next.inp.value }).catch(() => null);
      go.disabled = false;
      if (r && r.ok) { store.signIn(r.data.user, r.data.token); showCode(host, r.data.recoveryCode, () => location.reload()); return; }
      const m = showErr(F, r, 'No connection to Moat Monitor. Try again.'); if (m) formErr.textContent = m;
    };
    host.replaceChildren(h('div', { class: 'gate' }, h('div', { class: 'gate-card au-card' },
      UI.logo('gate-mark'), h('h2', { class: 'au-title' }, 'Reset your password'),
      h('p', { class: 'gate-note', style: { textAlign: 'left' } }, 'Use the recovery code you saved when you created your account. Lost it too? Ask the Moat Monitor team to reset your account.'),
      h('form', { class: 'au-form', novalidate: '', onsubmit: submit }, Object.values(F).map((f) => f.el), h('small', { class: 'au-hint' }, 'At least 8 characters, with letters and numbers.'), formErr, go),
      h('p', { class: 'gate-note' }, linkBtn('Back to sign in', () => gate(host, 'in'))))));
    setTimeout(() => F.email.inp.focus(), 50);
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
    const R = { password: field('Password', { type: 'password', autocomplete: 'current-password' }) };
    const msg4 = h('p', { class: 'au-form-err', role: 'alert' });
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
      h('section', null, h('h3', null, 'Recovery code'), h('p', { class: 'small muted' }, (a.hasRecovery ? 'You have a recovery code. ' : 'You have no recovery code yet. ') + 'Making a new one cancels the old one.'), R.password.el, msg4,
        btn('Make a new recovery code', async () => {
          msg4.textContent = '';
          const r = await api('recovery', { password: R.password.inp.value }).catch(() => null);
          if (r && r.ok) { store.updateAccount(r.data.user); R.password.inp.value = ''; win.close(); showCode(document.getElementById('app') || document.body, r.data.recoveryCode, () => location.reload()); return; }
          const m = showErr(R, r, 'Could not make a code. Check your connection.'); if (m) msg4.textContent = m;
        }, 'small')),
      h('section', null, h('h3', null, 'Privacy and terms'), h('p', { class: 'small' }, linkBtn('Privacy notice', () => legal('privacy')), ' · ', linkBtn('Terms of use', () => legal('terms')))),
      h('section', null, h('h3', null, 'Sign out'), h('p', { class: 'small muted' }, 'Signs this device out. Your book, notes, research and chats are saved to your account; attached documents stay on this device.'), btn('Sign out', signOut, 'small')),
      h('section', null, h('h3', null, 'Delete account'), D.password.el, msg3, btn('Delete my account', del, 'small danger')),
      note(`Member since ${a.createdAt ? new Date(a.createdAt).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }) : '–'}.`)) });
  }

  window.Auth = { api, check, gate, profile, legal, signOut: async () => { try { await api('logout', {}); } catch (e) { /* ignore */ } store.signOut(); location.reload(); } };
})();
