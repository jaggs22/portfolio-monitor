/* chat.js: "Ask or add your view". A chat with the Moat Monitor analyst (Gemini, with Groq as backup, via /api/chat) that knows the
   research on screen, plus the investor's own research: notes saved per stock, and disputes that move the target.
   The model only proposes; the investor confirms every save with one tap. Everything stays on this device. */
(function () {
  'use strict';
  const { h, fmt, icon, btn, store, toast } = window.UI;
  const E = window.Engine, L = window.Lib;

  window.makeChat = function (kit) {
    const { state, nameOf, CO } = kit;
    let ctxT = null, panel = null, busy = false, quota = null, live = '';
    let pending = null, turnTools = [];
    const MCP = window.desktop && window.desktop.mcp;
    let toolCache = null;
    async function myTools() {
      if (!MCP) return [];
      if (toolCache && Date.now() - toolCache.at < 30000) return toolCache.tools;
      try { toolCache = { at: Date.now(), tools: await MCP.tools() }; } catch (e) { toolCache = { at: Date.now(), tools: [] }; }
      return toolCache.tools;
    }
    // The model asked to use one of the user's tools: run it if the user said "always allow", otherwise ask.
    async function onToolCall(t, args) {
      const rec = { server: t.server, name: t.name, status: 'asking' };
      turnTools.push(rec);
      let ok = t.allowed;
      if (!ok) {
        ok = await new Promise((resolve) => { pending = { t, args, resolve }; render(); });
        pending = null;
      }
      if (!ok) { rec.status = 'denied'; render(); return { text: 'The user declined this tool call. Answer without it, or ask them.', isError: true }; }
      rec.status = 'running'; render();
      try {
        const r = await MCP.call(t.serverId, t.name, args);
        rec.status = r.isError ? 'error' : 'done'; render();
        return r;
      } catch (e) { rec.status = 'error'; render(); return { text: 'Tool failed: ' + (e.message || e), isError: true }; }
    }
    // What the model read of each attached document for this answer.
    function readNote(read) {
      if (!read || !read.length) return null;
      return h('small', { class: 'ch-via' }, 'Read: ' + read.map((x) => (x.whole ? `${x.name} (all)` : x.pages && x.pages.length ? `${x.name}, pages ${x.pages.join(', ')} of ${x.total}` : `${x.name} (best-matching parts)`)).join('; ')
        + (read.some((x) => !x.whole) && choice() !== 'byok' ? '. Connect your own AI for whole documents.' : ''));
    }
    function toolChips(list) {
      if (!list || !list.length) return null;
      const lab = { asking: 'waiting for you', running: 'running', done: 'used', error: 'failed', denied: 'declined' };
      return h('div', { class: 'ch-tools' }, list.map((x) => h('span', { class: 'ch-tool ' + x.status }, icon('key'), `${x.name} · ${x.server} · ${lab[x.status] || x.status}`)));
    }
    function approvalCard() {
      if (!pending) return null;
      const { t, args, resolve } = pending;
      let a = ''; try { a = JSON.stringify(args, null, 2); } catch (e) { a = String(args); }
      const decide = (v) => { if (!pending) return; pending = null; resolve(v); };
      return h('div', { class: 'ch-act ch-approve', role: 'group', 'aria-label': 'Approve tool use' },
        h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, 'Use a tool?'),
          h('p', null, h('b', null, t.name), ` from ${t.server}`), t.description ? h('small', null, t.description.slice(0, 200)) : null,
          a && a !== '{}' ? h('pre', { class: 'ch-args' }, a.length > 800 ? a.slice(0, 800) + '…' : a) : null),
        h('div', { class: 'ch-approve-b' },
          btn('Allow once', () => decide(true), 'small primary'),
          btn('Always allow', () => { MCP.allow(t.serverId, t.name, true).then(() => { toolCache = null; }); decide(true); }, 'small'),
          btn('Deny', () => decide(false), 'small')));
    }
    let painting = false;
    const paint = () => { if (painting) return; painting = true; requestAnimationFrame(() => { painting = false; render(); }); };
    /* Shared daily allowance (all users). At zero the chat locks until it resets: there is no paid fallback. */
    async function refreshQuota() {
      try { const r = await fetch('/api/chat/status', { cache: 'no-store' }); if (r.ok) { quota = await r.json(); render(); if (kit.onQuota) kit.onQuota(quota); } } catch (e) { /* offline: leave as is */ }
      return quota;
    }
    /* Model choice, like a model picker: Auto walks the free ladder; Gemini or Groq keeps to one provider. */
    const MODELS = [
      { id: 'auto', name: 'Auto', desc: 'Best available. Gemini first, Groq when Gemini is busy.' },
      { id: 'gemini', name: 'Gemini', desc: 'Smarter, more careful answers. Google Gemini Flash.' },
      { id: 'groq', name: 'Groq', desc: 'Fastest replies. gpt-oss-120b; does not train on your chats.' }
    ];
    const B = window.BYOK;
    const byok = () => (B && B.active() && B.active().ready ? B.active() : null);
    const choice = () => { const v = store.get('chat_model', 'auto'); if (v === 'byok') return byok() ? 'byok' : 'auto'; return MODELS.some((m) => m.id === v) ? v : 'auto'; };
    const menuModels = () => (byok() ? [{ id: 'byok', name: byok().model, desc: `Your ${byok().provider} connection. Billed by them, no daily limit from us.` }] : []).concat(MODELS);
    const provOf = (id) => (quota && quota.providers && quota.providers[id]) || null;
    function modelMenu(anchor) {
      document.querySelectorAll('.ch-menu').forEach((n) => n.remove());
      const close = () => { menu.remove(); document.removeEventListener('pointerdown', out, true); };
      const out = (e) => { if (!menu.contains(e.target) && e.target !== anchor && !anchor.contains(e.target)) close(); };
      const menu = h('div', { class: 'ch-menu', role: 'menu', 'aria-label': 'Choose a model' }, menuModels().map((m) => {
        const pv = m.id === 'auto' || m.id === 'byok' ? null : provOf(m.id);
        const off = pv && !pv.on;
        const sub = m.id === 'auto' ? (quota && quota.on !== false ? `${(quota.left || 0).toLocaleString('en-US')} left today` : '') : !pv ? '' : !pv.on ? 'Not set up' : pv.left === 0 ? 'Used up today' : `${pv.left.toLocaleString('en-US')} left today`;
        return h('button', { type: 'button', role: 'menuitemradio', 'aria-checked': String(choice() === m.id), class: 'ch-mi' + (off ? ' off' : ''), disabled: off ? '' : null, onclick: () => { store.set('chat_model', m.id); close(); render(); } },
          h('span', { class: 'ch-mi-t' }, h('b', null, m.name), h('small', null, m.desc), sub ? h('em', null, sub) : null),
          choice() === m.id ? h('span', { class: 'ch-mi-ck', 'aria-hidden': 'true' }, '✓') : null);
      }), B ? h('button', { type: 'button', role: 'menuitem', class: 'ch-mi', onclick: () => {
        close();
        // the settings window would sit under the chat panel: step the panel aside, bring it back when settings close
        const back = ctxT, here = location.hash;
        panel.classList.remove('open'); document.body.classList.remove('chat-open');
        B.openSettings(() => { if (byok() && store.get('chat_model', 'auto') !== 'byok') store.set('chat_model', 'byok'); render(); }, () => { if (location.hash === here) open(back); });
      } },
        h('span', { class: 'ch-mi-t' }, h('b', null, [icon('key'), ' Connect your own AI…']), h('small', null, 'Claude, ChatGPT models, Gemini and more through your own key or OpenRouter account'))) : null,
      window.MCPUI && window.MCPUI.available ? h('button', { type: 'button', role: 'menuitem', class: 'ch-mi', onclick: () => { close(); const back = ctxT, here = location.hash; panel.classList.remove('open'); document.body.classList.remove('chat-open'); window.MCPUI.open(); toolCache = null; const w = setInterval(() => { if (!document.querySelector('.win')) { clearInterval(w); if (location.hash === here) open(back); } }, 400); } },
        h('span', { class: 'ch-mi-t' }, h('b', null, [icon('key'), ' Your tools (MCP)…']), h('small', null, 'Add MCP servers the chat can use with your own AI connection'))) : null);
      panel.append(menu);
      const r = anchor.getBoundingClientRect(), pr = panel.getBoundingClientRect();
      menu.style.left = Math.max(12, r.left - pr.left) + 'px';
      menu.style.bottom = (pr.bottom - r.top + 8) + 'px';
      setTimeout(() => document.addEventListener('pointerdown', out, true));
    }
    const locked = () => choice() !== 'byok' && !!(quota && (quota.on === false || quota.left === 0));
    const resetLocal = () => (quota && quota.resets_at ? new Date(quota.resets_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : '8:00am');

    /* ---------- the investor's own research ---------- */
    const notesAll = () => store.get('notes', {}) || {};
    const notesOf = (t) => notesAll()[t] || [];
    function addNote(t, text) {
      const all = notesAll();
      all[t] = (all[t] || []).concat([{ id: Date.now().toString(36), text: text.trim().slice(0, 1200), at: Date.now() }]);
      store.set('notes', all);
      kit.render();
    }
    function delNote(t, id) {
      const all = notesAll();
      all[t] = (all[t] || []).filter((n) => n.id !== id);
      if (!all[t].length) delete all[t];
      store.set('notes', all);
      kit.render();
    }
    const hist = (key) => store.get('chat:' + key, []) || [];
    const saveHist = (key, xs) => store.set('chat:' + key, xs.slice(-30));

    /* ---------- context the model sees: only what the app already shows ---------- */
    function contextFor(t) {
      const lines = [];
      const U = state.data.universe;
      lines.push(`Coverage: ${U.length} stocks. ` + (new Set(U.map((u) => u.tier)).size === 1 ? `Every one has full research: ${U.map((u) => u.name).join(', ')}.` : '') + (new Set(U.map((u) => u.tier)).size === 1 ? '' : [['core', 'Full research'], ['lighter', 'Lighter research'], ['basic', 'Basics only']].map(([k, l]) => { const xs = U.filter((u) => u.tier === k); return xs.length ? `${l}: ${xs.map((u) => u.name).join(', ')}.` : ''; }).filter(Boolean).join(' ')));
      const hs = L.cleanHoldings(state.holdings);
      if (hs.length) lines.push(`The investor's book (dollars): ${hs.map((x) => `${x.ticker} ${Math.round(x.weight)}`).join(', ')}.`);
      U.filter((u) => u.tier !== 'basic').forEach((u) => { const c = CO.callOf(u.ticker, false); if (c) lines.push(`${u.name} (${u.ticker}): ${c.rating}, 12-month target $${c.pt.toFixed(2)} (${fmt.spct(c.upside, 1)}).`); });
      if (!t) return lines.join('\n');
      const u = state.uniMap[t] || {}, p = CO.priceOf(t), r = CO.researchOf(t), rv = CO.review(t), c = CO.callOf(t, false), cm = CO.callOf(t, true);
      lines.push('', `FOCUS: ${nameOf(t)} (${t}), ${u.sector || ''}, ${u.tier === 'core' ? '' : `research depth: ${u.tier}. `}Price $${p ? p.price.toFixed(2) : 'n/a'}.`);
      if (c) lines.push(`Call: ${c.rating}${c.capped ? ` (held at Equal weight: the return alone says ${c.capped.from}, but there is no variant view against consensus)` : ''}. Valuation method: ${E.METHOD_LABEL[c.method]}. 12-month target $${c.pt.toFixed(2)} = ${CO.caseText(c, 'base')}. Upside ${fmt.spct(c.upside, 1)}, total return ${fmt.spct(c.totalReturn, 1)} vs cost of equity ${fmt.pct(c.hurdle)}. Downside case $${c.bear.value.toFixed(2)}, upside case $${c.bull.value.toFixed(2)}. Rule: Overweight if total return beats cost of equity by 5 points, Underweight if 5 points short.`);
      if (cm && c && cm.pt !== c.pt) lines.push(`With the investor's disputes: ${cm.rating}, target $${cm.pt.toFixed(2)}.`);
      if (c && r && r.valuation && r.valuation.why) lines.push(`Why this method: ${r.valuation.why}`);
      const vf = c ? CO.variantFacts(t) : null;
      if (vf) lines.push(vf.has ? `Variant view: ${vf.metric} ours ${vf.ours} vs ${vf.consLabel.toLowerCase()} ${vf.cons} (${fmt.spct(vf.gap, 1)}). Why: ${vf.why} Tested by: ${vf.proof ? vf.proof.event + ', ' + vf.proof.date : 'n/a'}.` : `Variant view: none. ${vf.text}`);
      const ck = c ? CO.checkFacts(t) : null;
      if (ck && ck.dcf) lines.push(`Reverse DCF: the price implies ${ck.dcf.basis} per share growing ${fmt.spct(ck.dcf.growth, 1)} a year for ${ck.dcf.years} years then ${(ck.dcf.gt * 100).toFixed(0)}%, at a ${fmt.pct(ck.dcf.r, 1)} cost of equity.${ck.rc && ck.rc.dcfRate ? ` That is the ${Math.round(ck.rc.dcfRate.pct * 100)}th percentile of 10-year revenue growth for US companies with ${ck.rc.dcfRate.bucket} of revenue.` : ''}`);
      if (ck && ck.rc) ck.rc.base.forEach((x) => lines.push(`Base rate: our base-case ${x.kind === 'growth' ? 'revenue growth of ' + fmt.spct(x.value, 1) + ' a year' : 'net margin change of ' + x.value.toFixed(1) + ' points'} over ${x.br.years} years is the ${Math.round(x.br.pct * 100)}th percentile for comparable US companies (median ${x.kind === 'growth' ? fmt.spct(x.br.p50, 1) : x.br.p50.toFixed(1) + ' pts'}).`));
      if (rv) {
        lines.push(`Title: ${rv.title}. Lead: ${CO.fill(t, rv.lead)}`);
        (rv.arguments || []).forEach((a) => lines.push(`${a.label}: ${CO.fill(t, a.text)}`));
        (rv.thesis_long || []).forEach((x) => lines.push('Thesis: ' + CO.fill(t, x)));
        lines.push(`How it makes money: ${rv.model}`);
        lines.push(`Moat ${rv.moat.rating}/5: ${rv.moat.sources.join('; ')}. Threat: ${rv.moat.threat}`);
        lines.push(`Balance sheet: ${rv.balance.read} ${rv.balance.facts.join('; ')}`);
        rv.risks.forEach((x) => lines.push(`Risk (${x.cat || ''}): ${x.cause}. ${x.how} Watch: ${x.watch}.`));
        (rv.upside_risks || []).forEach((x) => lines.push(`Upside risk: ${x.cause}. ${x.how}`));
        lines.push(`Peers, for the premium: ${rv.peer_read.why_premium} Against: ${rv.peer_read.why_not}`);
      } else if (r) lines.push(`Thesis: ${r.header.thesis}`);
      if (r) {
        lines.push('Model assumptions (downside / base / upside):');
        E.DRIVERS.forEach((k) => { const d = r.drivers[k], m = E.DRIVER_META[k]; lines.push(`- ${k} (${E.driverLabel(r, k)}, ${m.unit}): ${d.bear} / ${d.base} / ${d.bull}${rv && rv.forecast_basis ? '. Basis: ' + rv.forecast_basis[k] : ''}`); });
        (r.tripwires || []).forEach((tw) => lines.push(`Tripwire: ${tw.text} (last ${tw.current == null ? 'n/a' : tw.current} ${tw.unit || ''}).`));
        (r.catalysts || []).forEach((x) => lines.push(`Event ${x.date}: ${x.label}. ${x.note || ''}`));
      }
      const e = CO.estimates(t);
      if (e) e.rows.forEach((x) => lines.push(`${x.label}: our EPS $${x.eps.toFixed(2)}${x.cEps ? `, consensus $${x.cEps.toFixed(2)}` : ''}; our revenue $${(x.rev / 1000).toFixed(1)}B${x.cRev ? `, consensus $${(x.cRev / 1000).toFixed(1)}B` : ''}.`));
      CO.framework(t).forEach((x) => lines.push(`Test ${x.label}: ${x.value} (${x.light === 'g' ? 'positive' : x.light === 'r' ? 'negative' : 'neutral'}), ${x.why}.`));
      const ps = CO.peerStats(t);
      if (ps && ps.me) lines.push(`Peers: ${ps.peers.map((x) => x.name).join(', ')}. NTM EV/EBITDA ${fmt.mult(ps.me.ntm.ev_ebitda)} vs median ${fmt.mult(ps.med('ntm', 'ev_ebitda'))}; NTM P/E ${fmt.mult(ps.me.ntm.pe)} vs ${fmt.mult(ps.med('ntm', 'pe'))}.`);
      const s = CO.finSnapshot(t);
      if (s) lines.push(`Last 12 months: revenue growth ${fmt.spct(s.growth, 1)}, operating margin ${fmt.pct(s.opm)}, ROIC ${fmt.pct(s.roic)}, net debt/EBITDA ${s.ndE == null ? 'n/a' : s.ndE.toFixed(1) + 'x'}.`);
      const mine = state.disputes.filter((d) => d.ticker === t);
      if (mine.length) lines.push(`Investor's disputes: ${mine.map((d) => `${d.driver} ${d.from} -> ${d.to}${d.note ? ' (' + d.note + ')' : ''}`).join('; ')}.`);
      const ns = notesOf(t);
      if (ns.length) lines.push(`Investor's own research notes: ${ns.map((n) => n.text).join(' | ')}`);
      const my = CO.MR.get(t);
      if (my.call) lines.push(`Investor's own call (in addition to the house call): ${my.call.rating}, target $${Number(my.call.pt).toFixed(2)}${my.call.why ? ' because ' + my.call.why : ''}.`);
      if (my.thesis) lines.push(`Investor's own thesis: ${my.thesis}`);
      if ((my.pending || []).length) lines.push(`Changes waiting for the investor to accept in My research: ${my.pending.map((p) => CO.MR.describe(t, p)).join('; ')}.`);
      return lines.join('\n');
    }

    /* ---------- tiny safe markdown: paragraphs, bullets, bold ---------- */
    function md(text) {
      const out = [];
      let ul = null;
      const inline = (s) => s.split(/(\*\*[^*]+\*\*)/g).map((x) => (/^\*\*[^*]+\*\*$/.test(x) ? h('b', null, x.slice(2, -2)) : x));
      text.split(/\n+/).forEach((ln) => {
        const m = ln.match(/^\s*[-*•]\s+(.*)/);
        if (m) { if (!ul) { ul = h('ul'); out.push(ul); } ul.append(h('li', null, inline(m[1]))); return; }
        ul = null;
        if (ln.trim()) out.push(h('p', null, inline(ln.trim())));
      });
      return out;
    }
    function parseTags(text) {
      const acts = [];
      const clean = text.replace(/\[\[(note|dispute|thesis|call|open|refresh):\s*([^\]]+)\]\]/gi, (_, kind, body) => {
        const g0 = (k) => { const m = body.match(new RegExp(k + '\\s*=\\s*([^=]+?)(?=\\s+\\w+\\s*=|$)')); return m ? m[1].trim() : null; };
        kind = kind.toLowerCase();
        if (kind === 'note') acts.push({ kind: 'note', text: body.trim() });
        else if (kind === 'thesis') acts.push({ kind: 'thesis', text: body.trim().slice(0, 4000) });
        else if (kind === 'call') {
          const rating = ['Overweight', 'Equal weight', 'Underweight'].find((x) => x.toLowerCase() === String(g0('rating') || '').toLowerCase());
          const pt = Number(String(g0('target') || '').replace(/[^0-9.]/g, ''));
          if (rating && pt > 0) acts.push({ kind: 'call', rating, pt, reason: g0('reason') || '' });
        } else if (kind === 'open') acts.push({ kind: 'open', panel: body.trim().toLowerCase() });
        else if (kind === 'refresh') acts.push({ kind: 'refresh' });
        else {
          const g = (k) => { const m = body.match(new RegExp(k + '\\s*=\\s*([^=]+?)(?=\\s+\\w+\\s*=|$)')); return m ? m[1].trim() : null; };
          const driver = g('driver'), value = Number(String(g('value') || '').replace(/[^0-9.\-]/g, ''));
          if (E.DRIVERS.includes(driver) && isFinite(value)) acts.push({ kind: 'dispute', driver, value, reason: g('reason') || '' });
        }
        return '';
      }).trim();
      return { clean, acts };
    }

    /* ---------- actions the model proposes, confirmed by the investor ---------- */
    function actionCard(t, a) {
      if (a.kind === 'refresh') {
        const b = btn('Refresh now', async () => { b.disabled = true; await kit.reload(); b.replaceWith(h('span', { class: 'ch-done' }, 'Refreshed: latest prices, filings and models loaded.')); }, 'small primary');
        return h('div', { class: 'ch-act' }, h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, 'Refresh data'), h('p', null, 'Load the latest prices, filings and model outputs, and rerun every call.')), b);
      }
      if (!t) return null;
      if (a.kind === 'open') {
        const id = a.panel;
        if (id === 'myresearch') return h('div', { class: 'ch-act' }, h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, 'Open'), h('p', null, 'My research on ' + nameOf(t))), btn('Open', () => kit.go(`c/${t}/mine`), 'small'));
        if (!CO.WINS[id] && !(window.CompanyExt || []).some((x) => x.id === id)) return null;
        return h('div', { class: 'ch-act' }, h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, 'Open'), h('p', null, (CO.WINS[id] && CO.WINS[id].title) || 'Financial model')), btn('Open', () => { if (kit.currentTicker() !== t) kit.go('c/' + t); setTimeout(() => CO.openWin(t, id), 50); }, 'small'));
      }
      if (a.kind === 'thesis' || a.kind === 'call') {
        const b = btn('Send to My research', () => {
          CO.MR.propose(t, Object.assign({ from: 'chat' }, a));
          b.replaceWith(h('span', { class: 'ch-done' }, h('span', null, 'Waiting for you in My research. '), h('button', { type: 'button', class: 'linkish', onclick: () => kit.go(`c/${t}/mine`) }, 'Review it')));
        }, 'small primary');
        return h('div', { class: 'ch-act' }, h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, a.kind === 'thesis' ? 'Your thesis' : 'Your call'),
          h('p', null, a.kind === 'thesis' ? a.text : `${a.rating}, target ${fmt.px(a.pt)}`), a.reason ? h('small', null, a.reason) : null, h('small', null, 'Goes beside the house research, never over it.')), b);
      }
      if (a.kind === 'note') {
        const b = btn([icon('plus'), 'Save to my research'], () => { addNote(t, a.text); b.replaceWith(h('span', { class: 'ch-done' }, 'Saved to your research on ' + nameOf(t))); }, 'small');
        return h('div', { class: 'ch-act' }, h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, 'Your view'), h('p', null, a.text)), b);
      }
      const r = CO.researchOf(t), m = E.DRIVER_META[a.driver];
      if (!r || !m) return null;
      const from = r.drivers[a.driver].base;
      if (from === a.value) return null;
      const before = CO.callOf(t, true);
      const b = btn('Apply to my research', () => {
        CO.MR.change(t, CO.MR.describe(t, { kind: 'driver', driver: a.driver, value: a.value }), () => CO.MR.setDriver(t, a.driver, a.value, a.reason));
        const after = CO.callOf(t, true);
        b.replaceWith(h('span', { class: 'ch-done' }, `Applied to My research. Your model ${fmt.px(before.pt)} → ${fmt.px(after.pt)}, ${after.rating}. `, h('button', { type: 'button', class: 'linkish', onclick: () => CO.MR.undo(t) }, 'Undo')));
      }, 'small primary');
      return h('div', { class: 'ch-act' }, h('div', { class: 'ch-act-t' }, h('span', { class: 'eyebrow' }, 'Change an assumption'), h('p', null, `${m.label}: ${from} → ${a.value} ${m.unit}`), a.reason ? h('small', null, a.reason) : null), b);
    }

    /* ---------- panel ---------- */
    const keyOf = (t) => t || 'general';
    const D = window.Docs;
    const attachedOf = (key) => (store.get('chat_docs', {})[key] || []);
    const setAttached = (key, ids) => { const all = store.get('chat_docs', {}); all[key] = ids; store.set('chat_docs', all); };
    async function attach(res) {
      if (!res) return;
      const key = keyOf(ctxT);
      if (res.saved.length) setAttached(key, Array.from(new Set(attachedOf(key).concat(res.saved.map((d) => d.id)))));
      res.skipped.forEach((x) => toast(`${x.name}: ${x.why}`));
      if (res.saved.length) toast(`${res.saved.length === 1 ? res.saved[0].name : res.saved.length + ' documents'} attached. Ask about ${res.saved.length === 1 ? 'it' : 'them'}.`);
      renderDocs();
    }
    async function renderDocs() {
      if (!panel || !D) return;
      const row = panel.querySelector('.ch-docs');
      const key = keyOf(ctxT), ids = attachedOf(key);
      const ds = (await Promise.all(ids.map(D.get))).filter(Boolean);
      if (ds.length !== ids.length) setAttached(key, ds.map((d) => d.id));
      row.replaceChildren(...ds.map((d) => h('span', { class: 'ch-doc', title: `${d.name}${d.pages ? ' · ' + d.pages + ' pages' : ''}${d.truncated ? ' · long: the start is read' : ''}` },
        icon('report'), h('span', null, d.name), h('button', { type: 'button', 'aria-label': 'Remove ' + d.name, onclick: () => { setAttached(key, attachedOf(key).filter((x) => x !== d.id)); renderDocs(); } }, icon('close')))));
      row.hidden = !ds.length;
    }
    function suggestions(t) {
      if (!t) return ['Which of the full-research names looks cheapest?', 'What is coming up this month?', 'How do ratings work here?'];
      const c = CO.callOf(t, false);
      return [`I have a view on ${nameOf(t)}`, c ? `What would make this ${c.rating === 'Overweight' ? 'Equal weight' : 'Overweight'}?` : 'What matters most here?', 'What is the biggest risk?', 'Explain the target'];
    }
    function render() {
      if (!panel) return;
      const t = ctxT, key = keyOf(t), xs = hist(key);
      const body = panel.querySelector('.ch-body');
      const sel = panel.querySelector('.ch-ctx');
      sel.value = t || '';
      body.replaceChildren();
      if (!xs.length) {
        body.append(h('div', { class: 'ch-empty' },
          h('h3', null, t ? `Your view on ${nameOf(t)}` : 'Ask, or add your own research'),
          h('p', null, t ? 'Tell the analyst what you know or believe. It will test your view against the research, save it to your notes, and, if you give a number, show what it does to the target.' : 'Ask about any stock we cover, or share your own research. Pick a stock above to focus the conversation.'),
          h('div', { class: 'ch-sugg' }, suggestions(t).map((q) => h('button', { type: 'button', onclick: () => { if (/^I have a view/.test(q)) { const ta = panel.querySelector('textarea'); ta.value = ''; ta.placeholder = `My view on ${nameOf(t)}: …`; ta.focus(); } else send(q); } }, q)))));
      }
      xs.forEach((m, i) => {
        if (m.role === 'user') {
          const save = t ? h('button', { type: 'button', class: 'ch-save', onclick: (e) => { addNote(t, m.content); e.currentTarget.replaceWith(h('span', { class: 'ch-done' }, 'Saved')); } }, 'Save as my research') : null;
          body.append(h('div', { class: 'ch-msg me' }, h('div', { class: 'ch-bub' }, m.content), save));
        } else {
          const { clean, acts } = parseTags(m.content);
          body.append(h('div', { class: 'ch-msg ai' }, toolChips(m.tools), h('div', { class: 'ch-bub' }, md(clean)), m.fresh && i === xs.length - 1 ? acts.map((a) => actionCard(t, a)) : null, m.via ? h('small', { class: 'ch-via' }, 'via ' + m.via.replace(/^(models\/|@cf\/[^/]+\/|[a-z-]+\/)/, '')) : null, readNote(m.read)));
        }
      });
      if (busy && turnTools.length) body.append(h('div', { class: 'ch-msg ai' }, toolChips(turnTools)));
      if (busy && pending) body.append(approvalCard());
      if (busy && live) body.append(h('div', { class: 'ch-msg ai' }, h('div', { class: 'ch-bub' }, md(parseTags(live.replace(/<think>[\s\S]*?(<\/think>|$)/g, '')).clean.replace(/\[\[[^\]]*$/, '')))));
      else if (busy) body.append(h('div', { class: 'ch-msg ai' }, h('div', { class: 'ch-bub ch-typing' }, h('i'), h('i'), h('i'))));
      const qn = panel.querySelector('.ch-quota'), comp = panel.querySelector('.ch-comp');
      panel.querySelector('.ch-model-name').textContent = (menuModels().find((m) => m.id === choice()) || MODELS[0]).name;
      comp.classList.toggle('off', locked());
      panel.querySelector('textarea').disabled = locked();
      qn.textContent = choice() === 'byok' ? `Running on your ${byok().provider} connection (${byok().model}). Billed by ${byok().provider}.` : !quota ? '' : quota.on === false ? 'Chat is not switched on yet. Notes and disputes still work.' : quota.left === 0 ? `Today's free allowance is used up for everyone. Back at ${resetLocal()} your time. Notes and disputes still work.` : `${quota.left.toLocaleString('en-US')} free message${quota.left === 1 ? '' : 's'} left today, shared by everyone`;
      if (MCP && choice() !== 'byok' && toolCache && toolCache.tools.length) qn.textContent += (qn.textContent ? ' · ' : '') + 'Your tools run only with your own AI connection';
      qn.classList.toggle('stop', locked());
      const ns = t ? notesOf(t) : [];
      panel.querySelector('.ch-notes').replaceChildren(...(ns.length ? [h('button', { type: 'button', class: 'ch-notes-btn', onclick: () => kit.go(`c/${t}`) }, icon('report'), `${ns.length} note${ns.length === 1 ? '' : 's'} in your research on ${nameOf(t)}`)] : []));
      renderDocs();
      requestAnimationFrame(() => { body.scrollTop = body.scrollHeight; });
    }
    async function send(q) {
      const text = String(q || '').trim();
      if (!text || busy || locked()) return;
      const key = keyOf(ctxT), xs = hist(key).map((m) => ({ role: m.role, content: m.content, via: m.via, tools: m.tools, read: m.read }));
      xs.push({ role: 'user', content: text });
      saveHist(key, xs);
      busy = true; render();
      let reply = null, err = null, via = '';
      const docIds = D ? attachedOf(key) : [];
      const docBudget = choice() === 'byok' ? 150000 : 12000;
      const docCtx = docIds.length ? await D.contextBlock(docIds, docBudget, text) : '';
      const docRead = docIds.length ? await D.coverage(docIds, docBudget, text) : null;
      const ctxAll = docCtx + contextFor(ctxT);
      if (choice() === 'byok') {
        const who = byok();
        turnTools = [];
        const tools = await myTools();
        try {
          reply = await B.chat({ tools, onToolCall, messages: xs.slice(-12).map((m) => ({ role: m.role, content: m.content })), context: ctxAll, onToken: (o) => { live = o; paint(); } });
          via = who.model;
          if (!reply) { reply = null; err = 'No answer this time. Try again, or pick another model.'; }
        } catch (e) { err = `${who.provider}: ${e.message || e}`; }
        busy = false; live = '';
        const ys0 = hist(key).map((m) => ({ role: m.role, content: m.content, via: m.via, tools: m.tools, read: m.read }));
        ys0.push({ role: 'assistant', content: reply || err, fresh: !!reply, via, read: docRead, tools: turnTools.length ? turnTools.map((x) => ({ server: x.server, name: x.name, status: x.status })) : undefined });
        turnTools = [];
        saveHist(key, ys0);
        render();
        return;
      }
      try {
        const r = await fetch('/api/chat', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ messages: xs.slice(-12).map((m) => ({ role: m.role, content: m.content })), context: ctxAll, provider: choice() }) });
        let j = {};
        if (r.ok && (r.headers.get('content-type') || '').includes('ndjson') && r.body) {
          // Streamed reply: show words as they arrive.
          const rd = r.body.getReader(), dec = new TextDecoder();
          let buf = '', out = '', streamErr = '';
          for (;;) {
            const { done, value } = await rd.read();
            if (done) break;
            buf += dec.decode(value, { stream: true });
            let i;
            while ((i = buf.indexOf('\n')) >= 0) {
              const line = buf.slice(0, i); buf = buf.slice(i + 1);
              if (!line.trim()) continue;
              let x; try { x = JSON.parse(line); } catch (e) { continue; }
              if (x.t) { out += x.t; live = out; paint(); } else if (x.e) streamErr = x.e; else if (x.done) j = x;
            }
          }
          out = out.replace(/<think>[\s\S]*?(<\/think>|$)/g, '').trim();
          if (out) { reply = out; via = j.model || ''; } else err = streamErr ? `The model returned an error: ${streamErr}` : 'No answer this time. Try again, or switch model.';
        } else {
          j = await r.json().catch(() => ({}));
          if (r.ok && j.reply) { reply = j.reply; via = j.model || ''; } else err = j.error || 'The analyst is unavailable right now.';
        }
        if (typeof j.left === 'number') { quota = Object.assign({}, quota || { on: true }, { left: j.left, cap: j.cap != null ? j.cap : quota && quota.cap, used: j.used != null ? j.used : quota && quota.used, resets_at: j.resets_at || (quota && quota.resets_at) }); if (kit.onQuota) kit.onQuota(quota); }
      } catch (e) { err = 'No connection. Your message is kept; try again when you are online.'; }
      busy = false; live = '';
      const ys = hist(key).map((m) => ({ role: m.role, content: m.content, via: m.via, tools: m.tools, read: m.read }));
      ys.push({ role: 'assistant', content: reply || err, fresh: !!reply, via, read: docRead });
      saveHist(key, ys);
      render();
    }
    function open(t, opts) {
      ctxT = t && state.uniMap[t] ? t : null;
      if (opts && opts.draft) setTimeout(() => { const ta = panel && panel.querySelector('textarea'); if (ta) { ta.value = opts.draft; ta.focus(); } }, 30);
      if (!panel) {
        const ta = h('textarea', { rows: '1', placeholder: 'Ask a question or share your view…', 'aria-label': 'Message' });
        const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(160, ta.scrollHeight) + 'px'; };
        ta.addEventListener('input', grow);
        ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); const v = ta.value; ta.value = ''; grow(); send(v); } });
        const sel = h('select', { class: 'ch-ctx', 'aria-label': 'Focus' }, h('option', { value: '' }, 'All coverage'), state.data.universe.map((u) => h('option', { value: u.ticker }, u.name)));
        sel.addEventListener('change', () => { ctxT = sel.value || null; render(); });
        panel = h('aside', { class: 'chat', role: 'dialog', 'aria-label': 'Ask or add your view' },
          h('header', { class: 'ch-head' },
            h('div', { class: 'ch-title' }, h('b', null, 'Ask or add your view'), h('small', null, 'Moat Monitor analyst · answers from the research shown')),
            h('button', { type: 'button', class: 'ch-new', onclick: () => { saveHist(keyOf(ctxT), []); render(); } }, 'New chat'),
            h('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Close', onclick: close }, icon('close'))),
          h('div', { class: 'ch-bar' }, sel, h('div', { class: 'ch-notes' })),
          h('div', { class: 'ch-body', 'aria-live': 'polite' }),
          h('footer', { class: 'ch-foot' }, h('div', { class: 'ch-quota' }), h('div', { class: 'ch-docs', hidden: true }), h('div', { class: 'ch-comp' }, ta,
            h('div', { class: 'ch-row' },
              D ? h('button', { type: 'button', class: 'icon-btn ch-attach', 'aria-label': 'Attach documents', title: D.canReadOffice ? 'Attach PDF, Word, Excel or text files' : 'Attach text or CSV files (PDF, Word and Excel in the desktop app)', onclick: () => D.pick().then(attach) }, icon('clip')) : null,
              h('button', { type: 'button', class: 'ch-model-btn', 'aria-haspopup': 'menu', 'aria-label': 'Choose a model', onclick: (e) => modelMenu(e.currentTarget) }, h('span', { class: 'ch-model-name' }), icon('down')),
              h('button', { type: 'button', class: 'ch-send', 'aria-label': 'Send', onclick: () => { const v = ta.value; ta.value = ''; grow(); send(v); } }, icon('chev')))),
            h('small', null, 'Answers come from free AI models (Google Gemini, DeepSeek on NVIDIA, or Groq) unless you connect your own under the model menu, so do not share anything confidential. Attached documents are read on this device and sent only with your messages. Research discussion, not advice.')));
        document.body.append(panel);
        if (D) {
          panel.addEventListener('dragover', (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) { e.preventDefault(); panel.classList.add('drop'); } });
          panel.addEventListener('dragleave', (e) => { if (e.target === panel) panel.classList.remove('drop'); });
          panel.addEventListener('drop', (e) => { e.preventDefault(); panel.classList.remove('drop'); D.fromDrop(e.dataTransfer).then(attach); });
        }
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && panel && panel.classList.contains('open') && !document.querySelector('.win')) close(); });
      }
      panel.classList.add('open');
      document.body.classList.add('chat-open');
      render();
      if (MCP) myTools().then(() => render());
      refreshQuota();
      const ta = panel.querySelector('textarea');
      if (opts && opts.view && ctxT) ta.placeholder = `My view on ${nameOf(ctxT)}: …`;
      else ta.placeholder = 'Ask a question or share your view…';
      if (opts && opts.prefill) ta.value = opts.prefill;
      setTimeout(() => ta.focus(), 120);
    }
    function close() { if (panel) panel.classList.remove('open'); document.body.classList.remove('chat-open'); }

    /* The always-visible entry point, and the per-company prompt. */
    function fab(t) {
      return h('button', { type: 'button', class: 'fab', onclick: () => open(t, { view: !!t }) }, icon('chat'), h('span', null, t ? `Your view on ${nameOf(t)}?` : 'Ask or add your view'));
    }
    function viewPrompt(t) {
      const ns = notesOf(t), ds = state.disputes.filter((d) => d.ticker === t);
      return h('section', { class: 'yv' },
        h('button', { type: 'button', class: 'yv-in', onclick: () => open(t, { view: true }) }, icon('chat'), h('span', null, `What do you know about ${nameOf(t)} that we don't?`), h('b', null, 'Add your view')),
        ns.length || ds.length ? h('div', { class: 'yv-list' },
          h('span', { class: 'eyebrow' }, 'Your research'),
          ns.map((n) => h('div', { class: 'yv-note' }, h('p', null, n.text), h('small', null, new Date(n.at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })), h('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Delete note', onclick: () => delNote(t, n.id) }, icon('close')))),
          ds.map((d) => h('div', { class: 'yv-note disp' }, h('p', null, `${E.DRIVER_META[d.driver].label}: ${d.from} → ${d.to} ${E.DRIVER_META[d.driver].unit}${d.note ? '. ' + d.note : ''}`), h('small', null, 'Dispute'), h('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Withdraw dispute', onclick: () => { state.disputes = state.disputes.filter((x) => x !== d); kit.save(); kit.render(); } }, icon('close'))))) : null);
    }
    function openWithDocs() { open(ctxT); if (D) D.pick().then(attach); }
    return { open, openWithDocs, close, fab, viewPrompt, notesOf, notesAll, delNote, contextFor, refreshQuota, quota: () => quota };
  };
})();
