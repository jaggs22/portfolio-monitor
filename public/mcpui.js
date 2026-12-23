/* mcpui.js: "Your tools" window in the desktop app. Add MCP servers (a command run on this computer, or a remote URL),
   see the tools each one offers, switch servers on and off, and choose which tools run without asking.
   The chat uses these tools when it runs on the investor's own AI connection. */
(function () {
  'use strict';
  const { h, btn, toast, win, note, pill, icon } = window.UI;
  const M = window.desktop && window.desktop.mcp;

  // Splits a command line the way a shell would, honouring quotes.
  function splitArgs(s) {
    const out = []; let cur = '', q = null, any = false;
    for (const ch of String(s || '')) {
      if (q) { if (ch === q) q = null; else cur += ch; continue; }
      if (ch === '"' || ch === "'") { q = ch; any = true; continue; }
      if (/\s/.test(ch)) { if (cur || any) { out.push(cur); cur = ''; any = false; } continue; }
      cur += ch;
    }
    if (cur || any) out.push(cur);
    return out;
  }
  const pairs = (text, sep) => {
    const o = {};
    String(text || '').split(/\n/).map((l) => l.trim()).filter(Boolean).forEach((l) => { const i = l.indexOf(sep); if (i > 0) o[l.slice(0, i).trim()] = l.slice(i + 1).trim(); });
    return o;
  };

  function form(existing, done) {
    const e = existing || {};
    let type = e.type || 'stdio';
    const name = h('input', { class: 'gate-in au-in', value: e.name || '', placeholder: 'e.g. Bloomberg notes, Postgres, Filesystem' });
    const cmd = h('input', { class: 'gate-in au-in', value: e.command ? [e.command].concat(e.args || []).map((x) => (/\s/.test(x) ? `"${x}"` : x)).join(' ') : '', placeholder: 'npx -y @modelcontextprotocol/server-filesystem C:\\Users\\you\\Research' });
    const env = h('textarea', { class: 'gate-in au-in mcp-ta', rows: '3', placeholder: (e.envKeys || []).length ? `${e.envKeys.join('=\n')}=\n(leave a value empty to keep what is saved)` : 'API_KEY=…\nOne per line' });
    const url = h('input', { class: 'gate-in au-in', value: e.url || '', placeholder: 'https://example.com/mcp' });
    const hdr = h('textarea', { class: 'gate-in au-in mcp-ta', rows: '3', placeholder: (e.headerKeys || []).length ? `${e.headerKeys.join(': \n')}: \n(leave a value empty to keep what is saved)` : 'Authorization: Bearer …\nOne per line' });
    const err = h('p', { class: 'au-form-err', role: 'alert' });
    const box = h('div', { class: 'mcp-form' });
    const paint = () => box.replaceChildren(...[
      h('label', { class: 'au-f' }, h('span', null, 'Name'), name),
      h('div', { class: 'seg-row' }, ['stdio', 'http'].map((t) => h('button', { type: 'button', class: 'chip' + (type === t ? ' on' : ''), 'aria-pressed': String(type === t), onclick: () => { type = t; paint(); } }, t === 'stdio' ? 'Runs on this computer' : 'Remote server (URL)'))),
      type === 'stdio'
        ? [h('label', { class: 'au-f' }, h('span', null, 'Command'), cmd), h('label', { class: 'au-f' }, h('span', null, 'Environment variables (optional, kept encrypted)'), env)]
        : [h('label', { class: 'au-f' }, h('span', null, 'Server URL'), url), h('label', { class: 'au-f' }, h('span', null, 'Headers (optional, kept encrypted)'), hdr)],
      err,
      h('div', { class: 'ch-approve-b' },
        btn(existing ? 'Save and reconnect' : 'Add and connect', async () => {
          err.textContent = '';
          const parts = splitArgs(cmd.value);
          const input = { id: e.id, name: name.value, type, command: parts[0], args: parts.slice(1), env: pairs(env.value, '='), url: url.value, headers: pairs(hdr.value, ':') };
          try { const v = await M.save(input); toast(v.connected ? `${v.name}: ${v.tools.length} tool${v.tools.length === 1 ? '' : 's'} found` : `${v.name} saved, but it did not start: ${v.error || 'unknown error'}`); done(); }
          catch (x) { err.textContent = String(x && x.message || x).replace(/^Error invoking remote method '[^']+': (Error: )?/, ''); }
        }, 'small primary'),
        btn('Cancel', done, 'small'))].flat().filter(Boolean));
    paint();
    return box;
  }

  function serverCard(s, refresh) {
    const status = !s.enabled ? pill('Off', '') : s.connected ? pill(`${s.tools.length} tool${s.tools.length === 1 ? '' : 's'}`, 'ok') : s.error ? pill('Not running', 'bad') : pill('Not started', 'warn');
    let editing = false;
    const card = h('div', { class: 'card mcp-card' });
    const paint = () => card.replaceChildren(editing ? form(s, () => { editing = false; refresh(); }) : h('div', null,
      h('div', { class: 'mcp-h' }, h('div', null, h('b', null, s.name), h('div', { class: 'small muted' }, s.type === 'stdio' ? [s.command].concat(s.args).join(' ') : s.url)), status),
      s.error && s.enabled ? h('p', { class: 'small', style: { color: 'var(--bad, #b3261e)' } }, s.error) : null,
      s.tools.length ? h('div', { class: 'mcp-tools' }, s.tools.map((t) => h('label', { class: 'mcp-tool' },
        h('input', { type: 'checkbox', checked: t.allowed ? '' : null, onchange: (ev) => M.allow(s.id, t.name, ev.target.checked).then(refresh) }),
        h('span', null, h('b', null, t.name), t.description ? h('small', null, t.description) : null),
        h('em', { class: 'small muted' }, t.allowed ? 'runs without asking' : 'asks first')))) : null,
      h('div', { class: 'ch-approve-b' },
        btn(s.enabled ? 'Switch off' : 'Switch on', () => M.enable(s.id, !s.enabled).then(refresh), 'small'),
        btn('Reconnect', () => M.test(s.id).then(refresh), 'small'),
        btn('Edit', () => { editing = true; paint(); }, 'small'),
        btn('Remove', () => { if (confirm(`Remove ${s.name}?`)) M.remove(s.id).then(refresh); }, 'small danger'))));
    paint();
    return card;
  }

  function open() {
    if (!M) { toast('Custom tools are available in the Moat Monitor desktop app.'); return; }
    let host, adding = false;
    const refresh = async () => {
      const list = await M.list();
      host.replaceChildren(
        h('p', { class: 'read' }, 'Connect your own tools and data through MCP servers: a database, a folder of research, a market-data feed, your CRM. When the chat runs on your own AI connection, it can call these tools, and it asks before each call unless you tick "runs without asking".'),
        ...list.map((s) => serverCard(s, refresh)),
        adding ? h('div', { class: 'card mcp-card' }, form(null, () => { adding = false; refresh(); })) : btn([icon('plus'), 'Add a tool server'], () => { adding = true; refresh(); }, 'small primary'),
        note('Commands run on this computer with your permissions, so add only servers you trust. Keys in environment variables and headers are encrypted with your operating system\'s key store. Tool results go to the AI provider you connected, as part of the chat.'));
    };
    win.open({ title: 'Your tools (MCP)', eyebrow: 'Desktop app', key: 'mcp', build: () => { host = h('div', { class: 'stack' }); refresh(); return host; } });
  }

  window.MCPUI = { open, available: !!M, splitArgs };
})();
