/* models.js: two additions to every stock page.
   1. Financial model: the downloadable Excel model (built by the pipeline from SEC filings), with a preview of its
      forecast, valuation and sensitivity grid.
   2. Charts: every chart the data supports, grouped the way an analyst reads a company (price and returns, income,
      margins, cash flow, balance sheet, returns on capital, per share, valuation, estimates, segments, forecast).
   Registered through window.CompanyExt, which company.js reads for extra tiles and windows. */
(function () {
  'use strict';
  const { h, fmt, icon, eyebrow, seg, btn, empty, note, stat, pill, toast } = window.UI;
  const F = window.Fin, D = window.DataApi, C = window.Charts;
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const num = (x) => (typeof x === 'number' && isFinite(x) ? x : null);
  const px = (x) => (num(x) === null ? '–' : x < 0 ? '−' + fmt.px(-x) : fmt.px(x));
  const yrs = (n) => `${n} year${n === 1 ? '' : 's'}`;
  const lastNum = (xs) => { for (let i = (xs || []).length - 1; i >= 0; i--) if (num(xs[i]) !== null) return xs[i]; return null; };

  /* ---------------- downloads ---------------- */
  async function fetchModel(t) {
    for (const url of ['/api/model/' + encodeURIComponent(t), 'data/models/' + encodeURIComponent(t) + '.xlsx']) {
      try {
        const r = await fetch(url, { cache: 'no-cache' });
        const ct = r.headers.get('content-type') || '';
        if (r.ok && !ct.includes('json') && !ct.includes('html')) return { blob: await r.blob(), live: url.startsWith('/api') };
      } catch (e) { /* try the next source */ }
    }
    return null;
  }
  async function downloadModel(t) {
    toast('Preparing the Excel model…');
    const got = await fetchModel(t);
    if (!got) { toast('The model could not be downloaded. Check the connection and try again.'); return; }
    const name = `${t} Moat Monitor model.xlsx`;
    if (window.desktop && window.desktop.saveFile) {
      const r = await window.desktop.saveFile(name, new Uint8Array(await got.blob.arrayBuffer()));
      if (r && r.saved) toast(got.live ? 'Saved. The folder is open.' : 'Saved the copy shipped with the app; the live one is rebuilt daily.');
      return;
    }
    const file = typeof File !== 'undefined' ? new File([got.blob], name, { type: got.blob.type || 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }) : null;
    // Phones: the share sheet saves to Files or opens Numbers/Excel. Desktops: a normal download.
    if (file && navigator.canShare && navigator.canShare({ files: [file] }) && /iPhone|iPad|Android/i.test(navigator.userAgent)) {
      try { await navigator.share({ files: [file], title: name }); return; } catch (e) { if (e && e.name === 'AbortError') return; }
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(got.blob);
    a.download = name;
    document.body.append(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 4000);
    if (!got.live) toast('Downloaded the copy shipped with the app; the live one is rebuilt daily.');
  }

  /* ---------------- financial model tile and window ---------------- */
  function modelTile(t, X) {
    const m = X.dat(t, 'modeldata');
    if (!m) return X.tile('model', 'sheet', 'Financial model', [X.line(X.loaded(t, 'modeldata') ? 'Model not built for this name yet.' : 'Loading…')]);
    const v = m.valuation || {}, vps = v['Value per share (USD)'], up = v['Upside / (downside)'];
    const needs = m.needs_input && m.needs_input.length, c = X.callOf && X.callOf(t);
    // Lead with the call (the 12-month target this model produces), so the tile and the page never show different numbers.
    const dcfCall = c && (c.method === 'dcf' || c.method === 'rdcf');
    return X.tile('model', 'sheet', 'Financial model',
      [X.big(needs ? 'Needs input' : dcfCall ? fmt.px(c.pt) : fmt.px(vps), needs ? null : dcfCall ? `12-month target · ${c.rating}` : 'model value per share'),
        X.line(needs ? 'A line is missing from the filings data; the workbook says which.' : dcfCall ? `Value today ${fmt.px(c.intrinsic != null ? c.intrinsic : vps)}, grown a year at the ${fmt.pct(c.hurdle, 1)} cost of equity, less the dividend · ${fmt.spct(c.upside, 1)} vs price` : `${fmt.spct(up, 1)} vs price · ${m.method}`)],
      ['Excel, 13 sheets', '·', `${m.periods.filter((_, i) => m.actual[i]).length}y history + ${m.periods.filter((_, i) => !m.actual[i]).length}y forecast`]);
  }

  function wModel(t, X) {
    const m = X.dat(t, 'modeldata');
    if (!m) return empty(X.loaded(t, 'modeldata') ? 'The model for this name has not been built yet.' : 'Loading the model…');
    const v = m.valuation || {}, inp = m.inputs || {};
    const bank = /Residual/.test(m.method || '');
    const P = m.periods, A = m.actual, L = m.lines || {};
    const firstFc = A.indexOf(false), from = Math.max(0, firstFc - 3);
    const cols = P.slice(from);
    const f = {
      m: (x) => (num(x) === null ? '–' : fmt.usdM(x)), p: (x) => (num(x) === null ? '–' : fmt.pct(x, 1)),
      s: (x) => (num(x) === null ? '–' : '$' + x.toFixed(2)), g: (x) => (num(x) === null ? '–' : fmt.spct(x, 1)),
    };
    const rows = [['Revenue', 'revenue', 'm'], ['  growth', 'rev_growth', 'g'], [bank ? 'Pre-tax income' : 'EBIT', bank ? 'pretax' : 'ebit', 'm'],
      bank ? null : ['  EBIT margin', 'ebit_margin', 'p'], ['Net income', 'net_income', 'm'], ['Diluted EPS (GAAP)', 'eps', 's'],
      ['Dividend per share', 'dps', 's'], bank ? null : ['Free cash flow', 'fcf', 'm'], bank ? null : ['Unlevered free cash flow', 'fcff', 'm'],
      ['Return on equity', 'roe', 'p'], bank ? null : ['Return on invested capital', 'roic', 'p']].filter(Boolean);
    const table = h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
      h('thead', null, h('tr', null, h('th', null, 'USD M'), cols.map((p, i) => h('th', { class: A[from + i] ? '' : 'fc' }, p + (A[from + i] ? 'A' : 'E'))))),
      h('tbody', null, rows.map(([lab, k, kind]) => {
        const vs = (L[k] || []).slice(from);
        if (!vs.some((x) => num(x) !== null)) return null;
        return h('tr', { class: lab.startsWith('  ') ? 'it' : 'b' }, h('th', { scope: 'row' }, lab.trim()), vs.map((x, i) => h('td', { class: A[from + i] ? '' : 'fc' }, f[kind](x))));
      }))));
    const sens = m.sensitivity;
    const fadeAxis = sens && sens.axis === 'fade';
    const sensTbl = sens ? h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl sens' },
      h('thead', null, h('tr', null, h('th', null, (bank ? 'Cost of equity' : 'WACC') + (fadeAxis ? ' ↓  fade years →' : ' ↓  growth →')),
        sens.growth.map((g) => h('th', null, fadeAxis ? String(Math.round(g)) + 'y' : fmt.pct(g, 1))))),
      h('tbody', null, sens.rows.map((r, i) => h('tr', null, h('th', { scope: 'row' }, fmt.pct(r[0], 1)), r.slice(1).map((x, j) => h('td', { class: i === 2 && j === 2 ? 'sel' : '' }, num(x) === null ? '–' : '$' + x.toFixed(0)))))))) : null;
    const st = m.stages || {};
    const needs = m.needs_input || [];
    const rate = bank ? (inp['Cost of equity'] != null ? inp['Cost of equity'] : inp['Cost of equity (CAPM)']) : inp['WACC'];
    return h('div', null,
      h('div', { class: 'row-actions', style: { justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '10px' } },
        h('p', { class: 'read', style: { margin: 0, flex: 1, minWidth: '240px' } },
          `A full three-statement model built from ${X.nameOf(t)}'s SEC filings: ten years reported, ten forecast, every driver with its source, a three-stage ${bank ? 'residual-income' : 'discounted cash flow'} valuation whose fade the moat sets, and a Greenwald sheet. Open it in Excel, Numbers or Google Sheets and change any yellow cell.`),
        btn([icon('download'), 'Download Excel model'], () => downloadModel(t), 'primary')),
      needs.length ? h('div', { class: 'callout warn' }, h('b', null, 'Needs input before the valuation is usable. '), needs.join(' ')) : null,
      h('div', { class: 'stats boxed' },
        ...(X.callOf && X.callOf(t) && /dcf/.test(X.callOf(t).method) ? (() => { const c = X.callOf(t); return [
          stat('12-month target', needs.length ? '–' : fmt.px(c.pt), `${c.rating} · the call`),
          stat('Value today', needs.length ? '–' : fmt.px(c.intrinsic != null ? c.intrinsic : v['Value per share (USD)']), m.method),
          stat('Upside to target', needs.length ? '–' : fmt.spct(c.upside, 1), `share price ${fmt.px(c.price || v['Share price (USD)'])}`)]; })() : [
          stat('Model value', needs.length ? '–' : fmt.px(v['Value per share (USD)']), m.method),
          stat('Share price', fmt.px(v['Share price (USD)'])),
          stat('Upside', needs.length ? '–' : fmt.spct(v['Upside / (downside)'], 1))]),
        stat(bank ? 'Cost of equity' : 'WACC', fmt.pct(rate, 1), inp['Systematic-risk band used'] ? `${inp['Systematic-risk band used']} band · cost of equity ${fmt.pct(inp['Cost of equity'], 1)}` : `risk-free ${fmt.pct(inp['Risk-free rate (US 10-year Treasury)'], 2)}`),
        stat('Moat and fade', `${inp['Economic moat'] || '–'} · ${num(st.n) !== null ? yrs(st.n) : '–'}`, 'excess returns after year 10'),
        bank ? stat('Price / tangible book', fmt.mult(v['Implied price / tangible book'])) : stat('Value beyond year 10', fmt.pct(st.tvshare, 0), 'share of enterprise value'),
        stat('Value band', st.band || '–', inp['Uncertainty'] ? `${inp['Uncertainty']} uncertainty: buy below ${fmt.px(st.buy)}` : null)),
      segBlock(m, X),
      bank ? null : X.block('Three stages', stageBar(st),
        note('Stage I: the ten forecast years. Stage II: the return on new capital falls in a straight line to the WACC over the fade, whose length the moat sets. Stage III: new investment earns only its cost, so the value is NOPAT / WACC whatever the growth.')),
      X.block('Forecast', table, note('A = reported (SEC filings, GAAP). E = model forecast. Revenue starts from consensus, then the research base case, then fades toward long-run nominal growth; costs, capex and working capital follow the company’s own three-year ratios. All of it is editable in the workbook.')),
      sens ? X.block('Value per share: sensitivity', sensTbl, note(fadeAxis ? 'Each cell reruns the full valuation at that discount rate and length of fade: how much the answer depends on how long the moat lasts. The highlighted cell is the base case.' : 'Each cell reruns the full valuation at that discount rate and terminal growth. The highlighted cell is the base case.')) : null,
      X.block('How this differs from the Moat Monitor call',
        h('p', { class: 'small' }, 'The call on this page uses the research engine’s method for the business type, on the company’s adjusted earnings. This model is GAAP throughout and treats stock-based pay as a real cost, so it usually sits below the call and below consensus. Where they disagree, the Consensus sheet shows by how much.')),
      (m.gaps || []).length ? X.block('Data gaps and judgment calls', h('ul', { class: 'small' }, m.gaps.map((g) => h('li', null, g)))) : null,
      note(`Built ${fmt.date((m.asof || '').slice(0, 10))} from SEC XBRL filings, Yahoo Finance consensus and quotes, and the Moat Monitor research file. Rebuilt every day and on each new filing. Not investment advice.`));
  }


  /* Revenue by segment: reported, forecast and the reason for each line's path (Segments sheet of the workbook). */
  function segBlock(m, X) {
    const gs = (m.segments || []).filter((g) => g.rows && g.rows.length);
    if (!gs.length) return null;
    const show = [0, 1, 2, 4];
    const n0 = (x) => (num(x) === null ? '–' : Math.round(x).toLocaleString('en-US'));
    return X.block('Revenue by segment: forecast and why', gs.slice(0, 2).map((g) => h('div', { class: 'seg-fc' },
      h('div', { class: 'small muted' }, `${g.kind === 'segment' ? 'Reported segments' : g.kind === 'geography' ? 'Geography' : 'Products'} · fiscal year to ${g.period_end}${g.scaled ? ' · lines sum to group revenue' : ' · lines overlap, shown unscaled'}`),
      h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl fc' },
        h('thead', null, h('tr', null, h('th', null, 'USD m'), h('th', null, 'Latest'), h('th', null, 'Growth'), show.map((k) => h('th', null, g.labels[k])), h('th', { class: 'why' }, 'Why'))),
        h('tbody', null, g.rows.map((x) => h('tr', null, h('th', { scope: 'row' }, x.name), h('td', null, n0(x.latest)), h('td', null, num(x.growth) === null ? '–' : fmt.spct(x.growth, 1)),
          show.map((k) => h('td', null, n0(x.fc[k]))), h('td', { class: 'why' }, x.why))),
          h('tr', { class: 'tot' }, h('th', { scope: 'row' }, 'Group revenue'), h('td', null, ''), h('td', null, ''), show.map((k) => h('td', null, n0(g.group[k]))), h('td', { class: 'why' }, 'From the research revenue driver'))))))),
      note('Each line starts from its latest growth; its gap to group growth halves every year. Full ten years in the Segments sheet of the workbook.'));
  }
  function stageBar(st) {
    const parts = [['Stage I', st.s1, '--sb1'], ['Stage II', st.s2, '--sb2'], ['Stage III', st.s3, '--sb3']].filter((x) => num(x[1]) !== null && x[1] > 0);
    if (!parts.length) return null;
    return h('div', null,
      h('div', { class: 'stack-bar', role: 'img', 'aria-label': parts.map((p) => `${p[0]} ${Math.round(p[1] * 100)}%`).join(', ') },
        parts.map((p) => h('i', { style: { width: (p[1] * 100).toFixed(1) + '%', background: `var(${p[2]})` } }))),
      h('div', { class: 'stack-legend small' }, parts.map((p) => h('span', null, h('i', { style: { background: `var(${p[2]})` } }), `${p[0]} ${Math.round(p[1] * 100)}%`))));
  }

  /* ---------------- model strip on the stock page header ---------------- */
  function heroStrip(t, X) {
    const m = X.dat(t, 'modeldata');
    const dl = btn([icon('download'), 'Excel model'], (e) => { e.stopPropagation(); downloadModel(t); }, 'primary small');
    if (!m) return h('div', { class: 'card model-strip' }, eyebrow('Financial model'), h('div', { class: 'small muted' }, X.loaded(t, 'modeldata') ? 'Not built for this name yet.' : 'Loading the model…'), X.loaded(t, 'modeldata') ? null : dl);
    const v = m.valuation || {}, st = m.stages || {}, g = m.greenwald || {}, inp = m.inputs || {};
    const needs = (m.needs_input || []).length;
    const vps = v['Value per share (USD)'], up = v['Upside / (downside)'];
    const band = st.band || '';
    const kind = /Below the margin/.test(band) ? 'ok' : /Below model/.test(band) ? 'info' : /Well above/.test(band) ? 'bad' : 'warn';
    return h('div', { class: 'card model-strip', role: 'group', 'aria-label': 'Financial model' },
      h('div', { class: 'ms-head' }, eyebrow('Financial model · Excel'), dl),
      h('button', { type: 'button', class: 'ms-body', onclick: () => X.open(t, 'model'), 'aria-label': 'Open the financial model' },
        h('div', { class: 'ms-stat' }, h('b', null, needs ? 'Needs input' : px(vps)), h('span', { class: 'small muted' }, needs ? 'see the workbook' : `model value · ${fmt.spct(up, 0)}`)),
        num(g.ps_epv) !== null ? h('div', { class: 'ms-stat' }, h('b', null, px(g.ps_epv)), h('span', { class: 'small muted' }, 'earnings power, no growth')) : null,
        h('div', { class: 'ms-stat' }, h('b', null, `${inp['Economic moat'] || '–'}`), h('span', { class: 'small muted' }, num(st.n) !== null ? `moat · ${yrs(st.n)} of fade` : 'moat')),
        band && !needs ? pill(band, kind) : null),
      h('div', { class: 'small muted' }, `${m.method} · built ${fmt.date((m.asof || '').slice(0, 10))}`));
  }

  /* ---------------- Greenwald tile and window ---------------- */
  const TESTS = [['captivity', 'Customer captivity'], ['cost', 'Cost advantage'], ['scale', 'Scale with captivity'], ['share', 'Stable market shares'], ['returns', 'Returns above the cost of capital']];
  const VK = { strong: 'ok', moderate: 'info', weak: 'warn', none: 'bad' };
  function gwTile(t, X) {
    const m = X.dat(t, 'modeldata'), r = X.research(t), gw = r && r.greenwald, g = (m && m.greenwald) || {};
    if (!gw && !m) return X.tile('greenwald', 'shield', 'Greenwald', [X.line(X.loaded(t, 'modeldata') ? 'No Greenwald view for this name yet.' : 'Loading…')]);
    const strong = gw ? TESTS.filter(([k]) => gw.tests[k] && gw.tests[k].verdict === 'strong').length : null;
    return X.tile('greenwald', 'shield', 'Greenwald: barriers and value',
      [X.big(num(g.paid_growth_pct) !== null ? fmt.pct(g.paid_growth_pct, 0) : '–', 'of the price rests on growth'),
        X.line(gw ? gw.verdict : (g.e_verdict || ''))],
      [strong !== null ? `${strong} of 5 tests strong` : null, num(g.ps_epv) !== null ? `EPV ${px(g.ps_epv)} a share` : null].filter(Boolean));
  }
  function wGreenwald(t, X) {
    const m = X.dat(t, 'modeldata'), r = X.research(t), gw = r && r.greenwald, rt = r && r.ratings, g = (m && m.greenwald) || {};
    const bank = m && /Residual/.test(m.method || '');
    const out = [];
    out.push(h('p', { class: 'read' }, 'Bruce Greenwald’s method, beside Porter’s five forces: first ask whether there is a barrier to entry at all, then value what is certain before what is hoped for. Asset value is the cost to rebuild the business; earnings power value is today’s sustainable earnings with no growth; growth is worth paying for only behind a barrier.'));
    if (m && num(g.ps_epv) !== null) {
      const price = g.price, layers = [['Asset value', g.ps_av, '--sb3'], ['Franchise', g.ps_fv, '--sb2'], ['Growth', g.ps_gv, '--sb1']];
      const total = layers.reduce((a, x) => a + Math.max(0, x[1] || 0), 0);
      out.push(X.block('Value in three layers, per share',
        h('div', { class: 'stats boxed' },
          stat('Asset value', px(g.ps_av), 'cost to reproduce, less debt'),
          stat('Earnings power value', px(g.ps_epv), 'no growth'),
          stat('Model value', px(g.ps_model), 'adds growth'),
          stat('Share price', px(price), `${fmt.pct(g.paid_growth_pct, 0)} rests on growth`)),
        total > 0 ? h('div', null,
          h('div', { class: 'stack-bar', role: 'img', 'aria-label': layers.map((x) => `${x[0]} ${px(x[1])}`).join(', ') },
            layers.map((x) => (x[1] > 0 ? h('i', { style: { width: (x[1] / Math.max(total, price || 0) * 100).toFixed(1) + '%', background: `var(${x[2]})` } }) : null))),
          h('div', { class: 'stack-legend small' }, layers.map((x) => h('span', null, h('i', { style: { background: `var(${x[2]})` } }), `${x[0]} ${px(x[1])}`)),
            h('span', null, `Price ${px(price)}`))) : null,
        h('div', { class: 'callout' }, h('b', null, 'What the numbers say. '), g.e_verdict || ''),
        h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' }, h('tbody', null,
          [[bank ? 'EPV / tangible equity' : 'EPV / reproduction value', typeof g.ratio === 'number' ? g.ratio.toFixed(2) + 'x' : 'n/m'],
            [bank ? 'Average return on tangible equity' : 'Average return on tangible capital', typeof g.e_avg === 'number' ? fmt.pct(g.e_avg, 1) : 'n/m'],
            ['Years above the cost of capital', num(g.e_above) !== null ? `${g.e_above} of ${g.e_n}` + (typeof g.e_avg === 'number' ? '' : ' (tangible capital negative: returns not measurable, counted as above)') : '–'],
            num(g.e_gmsd) !== null ? ['Gross margin, average and variability', `${fmt.pct(g.e_gm, 1)} ± ${fmt.pct(g.e_gmsd, 1)}`] : null,
            num(g.mcap) !== null ? ['Maintenance capex (normalised)', fmt.usdM(g.mcap)] : null].filter(Boolean)
            .map(([a, b]) => h('tr', null, h('th', { scope: 'row' }, a), h('td', null, b)))))),
        note('From the Greenwald sheet of the Excel model: latest fiscal-year balance sheet, earnings averaged over up to five years, capitalised at today’s cost of capital. Every factor is a yellow cell you can change.')));
    }
    if (gw) {
      out.push(X.block('The tests',
        h('p', { class: 'small' }, h('b', null, 'Market: '), gw.market), h('p', { class: 'small' }, h('b', null, 'Structure: '), gw.structure),
        h('div', { class: 'gw-tests' }, TESTS.filter(([k]) => gw.tests[k]).map(([k, lab]) => h('div', { class: 'gw-test' },
          h('div', { class: 'gw-h' }, h('b', null, lab), pill(gw.tests[k].verdict, VK[gw.tests[k].verdict] || '')), h('div', { class: 'small' }, gw.tests[k].why)))),
        h('div', { class: 'callout' }, h('b', null, 'Verdict. '), gw.verdict),
        h('p', { class: 'small' }, h('b', null, 'What the strategy must do: '), gw.strategy)));
    }
    if (rt) {
      out.push(X.block('Ratings',
        h('div', { class: 'stats boxed' },
          stat('Economic moat', cap(rt.moat.width), `${rt.moat.fade_years || { wide: 15, narrow: 10, none: 1 }[rt.moat.width]}-year fade in the model`),
          stat('Uncertainty', rt.uncertainty.level, 'sets the margin of safety'),
          stat('Capital allocation', rt.capital_allocation.level)),
        h('ul', { class: 'small' }, h('li', null, h('b', null, 'Moat. '), rt.moat.why), h('li', null, h('b', null, 'Uncertainty. '), rt.uncertainty.why), h('li', null, h('b', null, 'Capital allocation. '), rt.capital_allocation.why))));
    }
    out.push(note(`Judgment as of ${fmt.date((gw && gw.as_of) || (rt && rt.as_of) || '')}. Method: Greenwald, Kahn, Sonkin and van Biema, Value Investing (2001); Greenwald and Kahn, Competition Demystified (2005). Not investment advice.`));
    return h('div', null, out);
  }
  const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : '–');

  /* ---------------- chart gallery ---------------- */
  const CATS = [['price', 'Price and returns'], ['income', 'Income'], ['margins', 'Margins'], ['cash', 'Cash flow'], ['balance', 'Balance sheet'],
    ['returns', 'Returns on capital'], ['pershare', 'Per share'], ['valuation', 'Valuation'], ['estimates', 'Estimates'], ['segments', 'Segments'], ['forecast', 'Model forecast']];

  /* Statement series for one row: annual values, or trailing-twelve-month sums for flows on the interim view. */
  function series(f, key, freq, kind) {
    const blk = f[freq];
    if (!blk) return null;
    let vals = (blk.rows[key] || []).slice();
    if (freq === 'quarterly' && kind === 'flow') vals = F.rollingN(vals, F.ppyOf(f));
    return { ends: blk.period_ends, vals };
  }
  const derived = (f, key, freq) => { const d = F.derive(f, freq); return { ends: d.ends, vals: d[key] || [] }; };
  const perShare = (f, key, freq) => {
    const s = series(f, key, freq, 'flow'), sh = (f[freq] || {}).rows ? f[freq].rows.shares_diluted || [] : [];
    return s ? { ends: s.ends, vals: s.vals.map((v, i) => (num(v) !== null && num(sh[i]) && sh[i] > 0 ? v / sh[i] : null)) } : null;
  };
  const bookPS = (f, freq) => {
    const blk = f[freq]; if (!blk) return null;
    const eq = blk.rows.equity || [], sh = blk.rows.shares_diluted || [];
    return { ends: blk.period_ends, vals: eq.map((v, i) => (num(v) !== null && num(sh[i]) && sh[i] > 0 ? v / sh[i] : null)) };
  };

  // key, label, cat, unit (m = USD millions, p = percent, x = multiple, s = per share), source(f, freq, X, t) -> {ends, vals}
  const STMT_CHARTS = [
    ['revenue', 'Revenue', 'income', 'm', (f, q) => series(f, 'revenue', q, 'flow')],
    ['gross_profit', 'Gross profit', 'income', 'm', (f, q) => series(f, 'gross_profit', q, 'flow')],
    ['op_income', 'Operating income', 'income', 'm', (f, q) => series(f, 'op_income', q, 'flow')],
    ['ebitda', 'EBITDA', 'income', 'm', (f, q) => series(f, 'ebitda', q, 'flow')],
    ['net_income', 'Net income', 'income', 'm', (f, q) => series(f, 'net_income', q, 'flow')],
    ['rnd', 'R&D spend', 'income', 'm', (f, q) => series(f, 'rnd', q, 'flow')],
    ['sga', 'SG&A', 'income', 'm', (f, q) => series(f, 'sga', q, 'flow')],
    ['rev_growth', 'Revenue growth', 'income', 'p', (f, q) => derived(f, 'rev_growth', q)],
    ['eps_growth', 'EPS growth', 'income', 'p', (f, q) => derived(f, 'eps_growth', q)],
    ['gross_margin', 'Gross margin', 'margins', 'p', (f, q) => derived(f, 'gross_margin', q)],
    ['op_margin', 'Operating margin', 'margins', 'p', (f, q) => derived(f, 'op_margin', q)],
    ['ebitda_margin', 'EBITDA margin', 'margins', 'p', (f, q) => derived(f, 'ebitda_margin', q)],
    ['net_margin', 'Net margin', 'margins', 'p', (f, q) => derived(f, 'net_margin', q)],
    ['fcf_margin', 'Free cash flow margin', 'margins', 'p', (f, q) => derived(f, 'fcf_margin', q)],
    ['rnd_pct', 'R&D / revenue', 'margins', 'p', (f, q) => derived(f, 'rnd_pct', q)],
    ['sga_pct', 'SG&A / revenue', 'margins', 'p', (f, q) => derived(f, 'sga_pct', q)],
    ['sbc_pct', 'Stock pay / revenue', 'margins', 'p', (f, q) => derived(f, 'sbc_pct', q)],
    ['tax_rate', 'Effective tax rate', 'margins', 'p', (f, q) => derived(f, 'tax_rate', q)],
    ['cfo', 'Cash from operations', 'cash', 'm', (f, q) => series(f, 'cfo', q, 'flow')],
    ['capex', 'Capital expenditure', 'cash', 'm', (f, q) => series(f, 'capex', q, 'flow')],
    ['fcf', 'Free cash flow', 'cash', 'm', (f, q) => series(f, 'fcf', q, 'flow')],
    ['sbc', 'Stock-based pay', 'cash', 'm', (f, q) => series(f, 'sbc', q, 'flow')],
    ['dividends', 'Dividends paid', 'cash', 'm', (f, q) => series(f, 'dividends', q, 'flow')],
    ['buybacks', 'Buybacks', 'cash', 'm', (f, q) => series(f, 'buybacks', q, 'flow')],
    ['capex_pct', 'Capex / revenue', 'cash', 'p', (f, q) => derived(f, 'capex_pct', q)],
    ['cash_conversion', 'Cash conversion (CFO / net income)', 'cash', 'x', (f, q) => derived(f, 'cash_conversion', q)],
    ['cash', 'Cash and equivalents', 'balance', 'm', (f, q) => series(f, 'cash', q, 'bs')],
    ['total_debt', 'Total debt', 'balance', 'm', (f, q) => series(f, 'total_debt', q, 'bs')],
    ['net_debt', 'Net debt', 'balance', 'm', (f, q) => series(f, 'net_debt', q, 'bs')],
    ['equity', 'Shareholders’ equity', 'balance', 'm', (f, q) => series(f, 'equity', q, 'bs')],
    ['total_assets', 'Total assets', 'balance', 'm', (f, q) => series(f, 'total_assets', q, 'bs')],
    ['goodwill', 'Goodwill', 'balance', 'm', (f, q) => series(f, 'goodwill', q, 'bs')],
    ['inventory', 'Inventory', 'balance', 'm', (f, q) => series(f, 'inventory', q, 'bs')],
    ['net_debt_ebitda', 'Net debt / EBITDA', 'balance', 'x', (f, q) => derived(f, 'net_debt_ebitda', q)],
    ['interest_cover', 'Interest cover', 'balance', 'x', (f, q) => derived(f, 'interest_cover', q)],
    ['debt_to_equity', 'Debt / equity', 'balance', 'x', (f, q) => derived(f, 'debt_to_equity', q)],
    ['current_ratio', 'Current ratio', 'balance', 'x', (f, q) => derived(f, 'current_ratio', q)],
    ['roic', 'Return on invested capital', 'returns', 'p', (f, q) => derived(f, 'roic', q)],
    ['roe', 'Return on equity', 'returns', 'p', (f, q) => derived(f, 'roe', q)],
    ['roa', 'Return on assets', 'returns', 'p', (f, q) => derived(f, 'roa', q)],
    ['asset_turnover', 'Asset turnover (DuPont)', 'returns', 'x', (f, q) => derived(f, 'asset_turnover', q)],
    ['equity_multiplier', 'Equity multiplier (DuPont)', 'returns', 'x', (f, q) => derived(f, 'equity_multiplier', q)],
    ['payout', 'Dividend payout', 'returns', 'p', (f, q) => derived(f, 'payout', q)],
    ['eps', 'Diluted EPS', 'pershare', 's', (f, q) => series(f, 'eps_diluted', q, 'flow')],
    ['fcf_ps', 'Free cash flow per share', 'pershare', 's', (f, q) => perShare(f, 'fcf', q)],
    ['dps', 'Dividends per share (cash paid)', 'pershare', 's', (f, q) => perShare(f, 'dividends', q)],
    ['bvps', 'Book value per share', 'pershare', 's', (f, q) => bookPS(f, q)],
    ['shares', 'Diluted shares', 'pershare', 'n', (f, q) => series(f, 'shares_diluted', q, 'bs')],
  ];

  const fmtU = (u) => (u === 'm' ? (v) => fmt.usdM(v) : u === 'p' ? (v) => fmt.pct(v, 1) : u === 'x' ? (v) => v.toFixed(2) + 'x' : u === 's' ? (v) => '$' + v.toFixed(2)
    : u === 'i' ? (v) => v.toFixed(0) : u === 'v' ? (v) => v.toFixed(1) + 'm' : (v) => Math.round(v).toLocaleString('en-US') + 'm');
  const lab = (e, freq, f) => (freq === 'annual' ? "FY'" + e.slice(2, 4) : (F.ppyOf(f) === 2 ? (+e.slice(5, 7) <= 6 ? "H1'" : "H2'") : "Q" + Math.ceil(+e.slice(5, 7) / 3) + "'") + e.slice(2, 4));
  const ts = (d) => Date.parse(d) / 1000;
  const ymd = (x) => new Date(x * 1000).toISOString().slice(0, 10);

  function drawBars(host, labels, values, unit, name, color) {
    requestAnimationFrame(() => C.barChart(host, { labels, height: 220, label: name, bars: [{ name, color: color || css('--sb1'), negColor: css('--bad'), values }], fmt: fmtU(unit) }));
  }
  function drawLines(host, series, unit, name, opts) {
    const all = series.flatMap((s) => s.points);
    if (all.length < 2) return;
    const x0 = all.reduce((a, p) => Math.min(a, p[0]), Infinity), x1 = all.reduce((a, p) => Math.max(a, p[0]), -Infinity);
    const span = x1 - x0, longRange = span > 3 * 365 * 86400;
    requestAnimationFrame(() => C.lineChart(host, Object.assign({ series, height: 230, label: name,
      xTicks: [x0, x0 + span / 3, x0 + 2 * span / 3, x1], xFmt: (x) => (longRange ? ymd(x).slice(0, 4) : ymd(x).slice(0, 7)), tipFmt: ymd, yFmt: fmtU(unit) }, opts || {})));
  }

  /* Price-based charts from daily history (5 years) and monthly history (full listing). */
  function priceCharts(X, t) {
    const hs = X.dat(t, 'history');
    const bars = (hs && hs.bars) || [], mo = (hs && hs.monthly) || [];
    const out = [];
    const adjOk = bars.length && bars[bars.length - 1].length > 6 && num(bars[bars.length - 1][6]) !== null;
    out.push(['px', 'Share price, 5 years (daily)', 'price', 's', () => ({ points: bars.map((b) => [b[0], b[4]]) })]);
    if (mo.length > 24) out.push(['px_max', `Share price since ${ymd(mo[0][0]).slice(0, 4)} (monthly)`, 'price', 's', () => ({ points: mo.map((b) => [b[0], b[1]]) })]);
    if (adjOk) out.push(['tsr', 'Total shareholder return, 5 years (dividends reinvested; $100 start)', 'price', 'i', () => ({ points: bars.filter((b) => num(b[6]) !== null).map((b, i, a) => [b[0], b[6] / a[0][6] * 100]) })]);
    if (mo.length > 24 && mo.some((b) => num(b[2]) !== null)) {
      const m2 = mo.filter((b) => num(b[2]) !== null);
      out.push(['tsr_max', `Total shareholder return since ${ymd(m2[0][0]).slice(0, 4)} ($100 start, log scale)`, 'price', 'i', () => ({ points: m2.map((b) => [b[0], Math.log10(b[2] / m2[0][2] * 100)]), log: true })]);
    }
    out.push(['dd', 'Drawdown from previous peak', 'price', 'p', () => { let pk = -Infinity; return { points: bars.map((b) => { pk = Math.max(pk, b[4]); return [b[0], b[4] / pk - 1]; }) }; }]);
    out.push(['vol', 'Volume (millions of shares a day, 20-day average)', 'price', 'v', () => { const pts = []; let s = 0; for (let i = 0; i < bars.length; i++) { s += bars[i][5] || 0; if (i >= 20) s -= bars[i - 20][5] || 0; if (i >= 19) pts.push([bars[i][0], s / 20 / 1e6]); } return { points: pts, unitLabel: 'million' }; }]);
    out.push(['rv', 'Realised volatility (60-day, annualised)', 'price', 'p', () => { const r = []; for (let i = 1; i < bars.length; i++) r.push([bars[i][0], Math.log(bars[i][4] / bars[i - 1][4])]); const pts = []; for (let i = 60; i < r.length; i++) { const w = r.slice(i - 60, i).map((x) => x[1]); const m = w.reduce((a, b) => a + b, 0) / 60; pts.push([r[i][0], Math.sqrt(w.reduce((a, b) => a + (b - m) * (b - m), 0) / 59) * Math.sqrt(252)]); } return { points: pts }; }]);
    const bk = X.benchOf(t), bh = X.dat(bk, 'history');
    if (bh && bh.bars && bars.length) {
      out.push(['rel', `Relative to ${bk} (price ratio, rebased to 100)`, 'price', 'i', () => {
        const bm = new Map(bh.bars.map((b) => [ymd(b[0]), b[4]]));
        const pts = []; let base = null;
        bars.forEach((b) => { const v = bm.get(ymd(b[0])); if (v) { const r = b[4] / v; if (base === null) base = r; pts.push([b[0], r / base * 100]); } });
        return { points: pts };
      }]);
    }
    return out;
  }

  function valuationCharts(X, t, f) {
    const hs = X.dat(t, 'history');
    const vh = f && hs && hs.bars ? F.valuationHistory(f, hs.bars) : [];
    const mk = (k, name) => [k, name + ' (quarter ends, trailing 12 months)', 'valuation', 'x', () => ({ points: vh.filter((r) => num(r[k]) !== null).map((r) => [ts(r.end), r[k]]) })];
    const out = [mk('pe', 'P/E'), mk('ev_ebitda', 'EV / EBITDA'), mk('ps', 'Price / sales'), mk('p_fcf', 'Price / free cash flow')];
    out.push(['fcf_yield', 'Free cash flow yield', 'valuation', 'p', () => ({ points: vh.filter((r) => num(r.p_fcf) !== null).map((r) => [ts(r.end), 1 / r.p_fcf]) })]);
    out.push(['ey', 'Earnings yield', 'valuation', 'p', () => ({ points: vh.filter((r) => num(r.pe) !== null).map((r) => [ts(r.end), 1 / r.pe]) })]);
    return out;
  }

  function estimateCharts(X, t) {
    const out = [], cons = X.consensus(), c = cons && cons.tickers && cons.tickers[t];
    if (c && c.history && c.history.length) {
      ['fy0', 'fy1'].forEach((k) => {
        const label = c.labels && c.labels[k];
        if (!label) return;
        out.push(['cons_' + k, `Consensus EPS for ${label} over time`, 'estimates', 's', () => ({ points: c.history.filter((x) => num((x.eps || {})[label]) !== null).map((x) => [ts(x.d), x.eps[label]]) })]);
      });
    }
    const m = X.dat(t, 'mgmt');
    const rows = (m && m.surprises && m.surprises.rows) || [];
    if (rows.length) {
      out.push(['surprise', 'EPS surprise by quarter (actual vs consensus)', 'estimates', 'p', () => ({ bars: { labels: rows.map((r) => r.date.slice(2, 7)), values: rows.map((r) => (r.estimate ? r.actual / Math.abs(r.estimate) - (r.estimate > 0 ? 1 : -1) : null)) } })]);
      out.push(['actual_vs_est', 'Reported EPS against consensus', 'estimates', 's', () => ({ bars2: { labels: rows.map((r) => r.date.slice(2, 7)), a: rows.map((r) => r.estimate), b: rows.map((r) => r.actual) } })]);
    }
    return out;
  }

  function segmentCharts(X, t) {
    const s = X.dat(t, 'segments'), out = [];
    ((s && s.annual) || []).forEach((g, gi) => {
      const rows = (g.rows || []).filter((r) => num(r.revenue) !== null);
      if (!rows.length) return;
      out.push(['seg' + gi, `Revenue by ${g.kind} (${(g.period || {}).end ? 'FY ending ' + g.period.end : ''}), against prior year`, 'segments', 'm',
        () => ({ bars2: { labels: rows.map((r) => r.name.length > 18 ? r.name.slice(0, 17) + '…' : r.name), a: rows.map((r) => r.revenue_prior), b: rows.map((r) => r.revenue) } })]);
      if (rows.some((r) => num(r.growth) !== null)) out.push(['segg' + gi, `Growth by ${g.kind}`, 'segments', 'p', () => ({ bars: { labels: rows.map((r) => r.name.length > 18 ? r.name.slice(0, 17) + '…' : r.name), values: rows.map((r) => r.growth) } })]);
      if (rows.some((r) => num(r.margin) !== null)) out.push(['segm' + gi, `Operating margin by ${g.kind}`, 'segments', 'p', () => ({ bars: { labels: rows.map((r) => r.name), values: rows.map((r) => r.margin) } })]);
    });
    return out;
  }

  function forecastCharts(X, t) {
    const m = X.dat(t, 'modeldata'), out = [];
    if (!m) return out;
    const mk = (k, name, u) => [`fc_${k}`, `${name}: reported and model forecast`, 'forecast', u, () => {
      const vs = (m.lines || {})[k] || [];
      return { bars2: { labels: m.periods.map((p) => "'" + p.slice(4)), a: vs.map((v, i) => (m.actual[i] ? v : null)), b: vs.map((v, i) => (m.actual[i] ? null : v)), names: ['Reported', 'Forecast'] } };
    }];
    [['revenue', 'Revenue', 'm'], ['ebit', 'EBIT', 'm'], ['net_income', 'Net income', 'm'], ['eps', 'Diluted EPS', 's'], ['fcf', 'Free cash flow', 'm'], ['fcff', 'Unlevered free cash flow', 'm'],
      ['dps', 'Dividends per share', 's'], ['ebit_margin', 'EBIT margin', 'p'], ['roic', 'ROIC', 'p'], ['roe', 'ROE', 'p']].forEach(([k, n, u]) => {
      if (((m.lines || {})[k] || []).some((v) => num(v) !== null)) out.push(mk(k, n, u));
    });
    return out;
  }

  function wCharts(t, X) {
    const S = X.us(t), f = X.dat(t, 'fundamentals');
    S.chCat = S.chCat || 'income';
    S.chFreq = S.chFreq || 'annual';
    X.benchLoad(t);
    const stmt = f ? STMT_CHARTS.map((c) => [c[0], c[1], c[2], c[3], () => { const s = c[4](f, S.chFreq); return s ? { ends: s.ends, vals: s.vals } : null; }]) : [];
    const all = [].concat(priceCharts(X, t), stmt, f ? valuationCharts(X, t, f) : [], estimateCharts(X, t), segmentCharts(X, t), forecastCharts(X, t));
    // keep only charts with data
    const usable = all.filter((c) => {
      try {
        const d = c[4]();
        if (!d) return false;
        if (d.points) return d.points.filter((p) => num(p[1]) !== null).length > 1;
        if (d.vals) return d.vals.filter((v) => num(v) !== null).length > 1;
        if (d.bars) return d.bars.values.some((v) => num(v) !== null);
        if (d.bars2) return d.bars2.a.concat(d.bars2.b).some((v) => num(v) !== null);
      } catch (e) { return false; }
      return false;
    });
    const cats = CATS.filter(([k]) => usable.some((c) => c[2] === k));
    if (!cats.length) return empty(X.loaded(t, 'fundamentals') ? 'No chartable data yet.' : 'Loading the data…');
    if (!cats.some(([k]) => k === S.chCat)) S.chCat = cats[0][0];
    const inCat = usable.filter((c) => c[2] === S.chCat);
    if (!inCat.some((c) => c[0] === S.chKey)) S.chKey = inCat[0][0];
    const chosen = inCat.find((c) => c[0] === S.chKey);
    const host = h('div', { class: 'chart-host' });
    const d = chosen[4](), unit = chosen[3];
    let caption = '';
    if (d.points) {
      const pts = d.points.filter((p) => num(p[1]) !== null);
      if (d.log) {
        drawLines(host, [{ name: chosen[1], color: css('--c1'), points: pts, width: 1.6 }], 'n', chosen[1], { yFmt: (v) => '$' + Math.round(Math.pow(10, v)).toLocaleString('en-US') });
        const endV = Math.pow(10, pts[pts.length - 1][1]), yrs = (pts[pts.length - 1][0] - pts[0][0]) / (365.25 * 86400);
        caption = `$100 became $${Math.round(endV).toLocaleString('en-US')}: ${fmt.pct(Math.pow(endV / 100, 1 / yrs) - 1, 1)} a year over ${yrs.toFixed(1)} years.`;
      } else {
        drawLines(host, [{ name: chosen[1], color: css('--c1'), points: pts, width: 1.6, area: unit === 's' || chosen[0] === 'tsr' }], unit, chosen[1]);
        if (chosen[0] === 'tsr') { const yrs = (pts[pts.length - 1][0] - pts[0][0]) / (365.25 * 86400); caption = `${fmt.spct(pts[pts.length - 1][1] / 100 - 1, 1)} in total, ${fmt.pct(Math.pow(pts[pts.length - 1][1] / 100, 1 / yrs) - 1, 1)} a year, dividends reinvested.`; }
      }
    } else if (d.vals) {
      const n = d.ends.length;
      let first = 0; while (first < n - 1 && num(d.vals[first]) === null) first++;
      const ends = d.ends.slice(first), vals = d.vals.slice(first);
      if (unit === 'p' || unit === 'x') drawLines(host, [{ name: chosen[1], color: css('--c1'), points: ends.map((e, i) => [ts(e), vals[i]]).filter((p) => num(p[1]) !== null), width: 1.8 }], unit, chosen[1]);
      else drawBars(host, ends.map((e) => lab(e, S.chFreq, f)), vals, unit, chosen[1]);
      const lv = lastNum(vals);
      caption = lv !== null ? `Latest: ${fmtU(unit)(lv)}${S.chFreq === 'quarterly' ? (unit === 'm' ? ', trailing 12 months' : '') : ''}.` : '';
    } else if (d.bars) {
      drawBars(host, d.bars.labels, d.bars.values, unit, chosen[1]);
    } else if (d.bars2) {
      requestAnimationFrame(() => C.barChart(host, { labels: d.bars2.labels, height: 220, label: chosen[1], fmt: fmtU(unit),
        bars: [{ name: (d.bars2.names || ['Prior / consensus'])[0], color: css('--sb3'), values: d.bars2.a }, { name: (d.bars2.names || [, 'Latest / actual'])[1], color: css('--sb1'), negColor: css('--bad'), values: d.bars2.b }] }));
      caption = d.bars2.names ? 'Light bars reported, dark bars forecast.' : 'Light bars: prior year or consensus. Dark bars: latest or actual.';
    }
    const statementCat = ['income', 'margins', 'cash', 'balance', 'returns', 'pershare'].includes(S.chCat);
    return h('div', null,
      h('div', { class: 'controls', style: { flexWrap: 'wrap' } },
        h('label', { class: 'small muted', style: { display: 'flex', gap: '6px', alignItems: 'center' } }, 'Topic',
          h('select', { class: 'sel', onchange: (e) => { S.chCat = e.target.value; S.chKey = null; X.refresh(); } }, cats.map(([k, n]) => h('option', { value: k, selected: k === S.chCat ? '' : null }, n)))),
        statementCat ? seg([['annual', 'Annual'], ['quarterly', f && F.ppyOf(f) === 2 ? 'Half-yearly (TTM)' : 'Quarterly (TTM)']], S.chFreq, (k) => { S.chFreq = k; X.refresh(); }, 'Period') : null),
      h('div', { class: 'chip-row', role: 'tablist', 'aria-label': 'Chart' }, inCat.map((c) => h('button', { type: 'button', class: 'chip' + (c[0] === S.chKey ? ' on' : ''), 'aria-pressed': c[0] === S.chKey ? 'true' : 'false', onclick: () => { S.chKey = c[0]; X.refresh(); } }, c[1]))),
      h('h3', { style: { margin: '14px 0 6px' } }, chosen[1]),
      host,
      caption ? h('p', { class: 'small', style: { marginTop: '6px' } }, caption) : null,
      note(`${usable.length} charts available for ${X.nameOf(t)}. Statements: SEC filings (GAAP); quarterly views use trailing-twelve-month flows. Prices: Yahoo Finance, dividend-adjusted for total return. Valuation multiples use the close at each quarter end over trailing results.`));
  }

  function chartsTile(t, X) {
    const hs = X.dat(t, 'history');
    const bars = (hs && hs.bars) || [];
    const pts = bars.slice(-252).map((b) => b[4]);
    return X.tile('charts', 'gallery', 'Charts', [X.big(String(STMT_CHARTS.length + 20) + '+', 'chart views'), window.UI.spark(pts, { w: 220, h: 34 })],
      ['Price, statements, returns, valuation, estimates, segments, forecast']);
  }

  window.CompanyExt = (window.CompanyExt || []).concat([
    { id: 'greenwald', title: 'Greenwald: barriers to entry and value', wide: true, tile: gwTile, build: wGreenwald, after: 'moat' },
    { id: 'model', title: 'Financial model', wide: true, tile: modelTile, build: wModel, after: 'valuation' },
    { id: 'charts', title: 'Charts', wide: true, tile: chartsTile, build: wCharts, after: 'price' },
  ]);
  window.MoatModels = { downloadModel, fetchModel, heroStrip };
})();
