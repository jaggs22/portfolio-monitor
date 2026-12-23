/* ranker.js: rank stocks on one or more of six metrics, each over a period the user picks.
     FCF margin          free cash flow / revenue, averaged over the last N fiscal years (or the last twelve months)
     ROE                 net income / average equity, averaged over the last N fiscal years (or the last twelve months)
     Revenue growth      compound annual growth over N fiscal years (or year on year, last twelve months)
     EPS growth          compound annual growth in diluted EPS over N fiscal years (or year on year, last twelve months)
     TSR                 total shareholder return with dividends reinvested, from dividend-adjusted prices; annualised
                         for periods of a year or more
     Consensus EPS change  change in the mean analyst EPS estimate for the current fiscal year over the period, between
                         two stored points for the same fiscal year (Yahoo gives 90 days; the pipeline archive extends it)
   Each metric is scored by percentile within the names being ranked (higher is better for all six), and the composite
   is the weighted average of the chosen metrics' scores. A name without data for a chosen metric and period is listed
   as unranked, with the reason, never ranked on a guess. Pure functions are exported for the tests. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.Ranker = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  const num = (x) => (typeof x === 'number' && isFinite(x) ? x : null);
  const DAY = 86400;

  const METRICS = {
    fcfm: { label: 'FCF margin', short: 'FCF margin', unit: 'p', kind: 'level' },
    roe: { label: 'Return on equity', short: 'ROE', unit: 'p', kind: 'level' },
    revg: { label: 'Revenue growth', short: 'Revenue growth', unit: 'p', kind: 'growth' },
    epsg: { label: 'EPS growth', short: 'EPS growth', unit: 'p', kind: 'growth' },
    tsr: { label: 'Total shareholder return', short: 'TSR', unit: 'p', kind: 'tsr' },
    cons: { label: 'Consensus EPS change', short: 'Cons. EPS chg', unit: 'p', kind: 'cons' },
  };

  /* ---------- statement metrics ---------- */
  function annual(f) {
    const a = (f && f.annual) || {};
    return { ends: a.period_ends || [], rows: a.rows || {} };
  }
  function ttmFlow(f, key, back) {
    const q = (f && f.quarterly) || {}, xs = (q.rows || {})[key] || [];
    const n = (f && f.meta && f.meta.periods_per_year) || 4;
    const end = xs.length - (back || 0);
    const w = xs.slice(Math.max(0, end - n), end);
    return w.length === n && w.every((x) => num(x) !== null) ? w.reduce((s, x) => s + x, 0) : null;
  }
  function lastBs(f, key, back) {
    const xs = ((f && f.quarterly && f.quarterly.rows) || {})[key] || [];
    const v = xs[xs.length - 1 - (back || 0)];
    return num(v);
  }
  /* Indexes of the last n fiscal years that have both values. */
  const lastYears = (a, n) => a.ends.map((_, i) => i).slice(-n);

  /* A bank's operating cash flow carries loan and deposit flows, so free cash flow says nothing about it. */
  const isBank = (f) => /bank/i.test(((f && f.profile) || {}).industry || '');
  function fcfMargin(f, period) {
    if (isBank(f)) return null;
    if (period === 'ttm') {
      const fcf = ttmFlow(f, 'fcf') ?? (ttmFlow(f, 'cfo') !== null && ttmFlow(f, 'capex') !== null ? ttmFlow(f, 'cfo') - ttmFlow(f, 'capex') : null);
      const rev = ttmFlow(f, 'revenue');
      return fcf !== null && rev ? { v: fcf / rev, basis: 'last twelve months' } : null;
    }
    const a = annual(f), n = +period, idx = lastYears(a, n);
    if (idx.length < n) return null;
    const vals = idx.map((i) => {
      const r = a.rows.revenue && a.rows.revenue[i], fc = a.rows.fcf && num(a.rows.fcf[i]) !== null ? a.rows.fcf[i]
        : (num((a.rows.cfo || [])[i]) !== null && num((a.rows.capex || [])[i]) !== null ? a.rows.cfo[i] - a.rows.capex[i] : null);
      return num(r) && r > 0 && num(fc) !== null ? fc / r : null;
    });
    if (vals.some((v) => v === null)) return null;
    return { v: vals.reduce((s, x) => s + x, 0) / n, basis: `average of FY${a.ends[idx[0]].slice(0, 4)}-FY${a.ends[idx[n - 1]].slice(0, 4)}` };
  }

  function roe(f, period) {
    if (period === 'ttm') {
      const ni = ttmFlow(f, 'net_income'), e0 = lastBs(f, 'equity'), e1 = lastBs(f, 'equity', (f.meta && f.meta.periods_per_year) || 4);
      const avg = num(e0) !== null && num(e1) !== null ? (e0 + e1) / 2 : e0;
      if (ni === null || !(avg > 0)) return null;
      return { v: ni / avg, basis: 'last twelve months, average equity' };
    }
    const a = annual(f), n = +period, idx = lastYears(a, n);
    if (idx.length < n) return null;
    const eq = a.rows.equity || [], ni = a.rows.net_income || [];
    const vals = idx.map((i) => {
      const avg = i > 0 && num(eq[i - 1]) !== null && num(eq[i]) !== null ? (eq[i] + eq[i - 1]) / 2 : num(eq[i]);
      return num(ni[i]) !== null && avg > 0 ? ni[i] / avg : null; // negative or missing equity: not meaningful
    });
    if (vals.some((v) => v === null)) return null;
    return { v: vals.reduce((s, x) => s + x, 0) / n, basis: `average of FY${a.ends[idx[0]].slice(0, 4)}-FY${a.ends[idx[n - 1]].slice(0, 4)}` };
  }

  function cagr(f, key, period) {
    if (period === 'ttm') {
      const P = (f.meta && f.meta.periods_per_year) || 4;
      let now, then;
      if (key === 'eps_diluted') { now = ttmFlow(f, key); then = ttmFlow(f, key, P); } else { now = ttmFlow(f, key); then = ttmFlow(f, key, P); }
      return now !== null && then > 0 && now > 0 ? { v: now / then - 1, basis: 'last twelve months, year on year' } : null;
    }
    const a = annual(f), n = +period, xs = a.rows[key] || [], last = xs.length - 1;
    if (last - n < 0) return null;
    const v1 = num(xs[last]), v0 = num(xs[last - n]);
    if (!(v1 > 0) || !(v0 > 0)) return null; // a loss at either end has no growth rate
    return { v: Math.pow(v1 / v0, 1 / n) - 1, basis: `FY${a.ends[last - n].slice(0, 4)}-FY${a.ends[last].slice(0, 4)}, a year` };
  }

  /* Longest annual period available for a statement metric (years). */
  function maxYears(f, m) {
    const a = annual(f), n = a.ends.length;
    if (!n) return 0;
    for (let y = Math.min(10, m === 'revg' || m === 'epsg' ? n - 1 : n); y >= 1; y--) {
      const r = m === 'fcfm' ? fcfMargin(f, y) : m === 'roe' ? roe(f, y) : cagr(f, m === 'revg' ? 'revenue' : 'eps_diluted', y);
      if (r) return y;
    }
    return 0;
  }

  /* ---------- total shareholder return ---------- */
  const TSR_PERIODS = [['1m', '1 month', 30], ['3m', '3 months', 91], ['6m', '6 months', 182], ['ytd', 'Year to date', null], ['1y', '1 year', 365],
    ['3y', '3 years', 3 * 365], ['5y', '5 years', 5 * 365], ['10y', '10 years', 3652], ['20y', '20 years', 7305], ['max', 'Since listing', -1]];

  /* Dividend-adjusted series: daily bars (5 years, adj in column 7) joined to monthly bars (full history) for older dates. */
  function adjSeries(hist) {
    const daily = ((hist && hist.bars) || []).filter((b) => b.length > 6 && num(b[6]) !== null).map((b) => [b[0], b[6]]);
    const monthly = ((hist && hist.monthly) || []).filter((b) => num(b[2]) !== null).map((b) => [b[0], b[2]]);
    return { daily, monthly };
  }
  function at(series, t) { // last point on or before t
    let lo = 0, hi = series.length - 1, best = null;
    while (lo <= hi) { const mid = (lo + hi) >> 1; if (series[mid][0] <= t) { best = series[mid]; lo = mid + 1; } else hi = mid - 1; }
    return best;
  }
  function tsr(hist, period) {
    const { daily, monthly } = adjSeries(hist);
    const end = daily.length ? daily[daily.length - 1] : monthly[monthly.length - 1];
    if (!end) return null;
    const spec = TSR_PERIODS.find((p) => p[0] === period);
    if (!spec) return null;
    let t0;
    if (period === 'ytd') { const y = new Date(end[0] * 1000).getUTCFullYear(); t0 = Date.UTC(y - 1, 11, 31, 23) / 1000; }
    else if (period === 'max') t0 = (monthly[0] || daily[0])[0];
    else t0 = end[0] - spec[2] * DAY;
    const inDaily = daily.length && daily[0][0] <= t0 + 5 * DAY;
    const startPt = inDaily ? at(daily, t0) : (monthly.length && monthly[0][0] <= t0 + 32 * DAY ? at(monthly, t0) || monthly[0] : null);
    if (!startPt || !(startPt[1] > 0)) return null;
    // monthly bars are stamped at the start of the month: their adjusted close is the month-end value
    const total = end[1] / startPt[1] - 1;
    const years = (end[0] - startPt[0]) / (365.25 * DAY);
    const annualise = years >= 0.99;
    const v = annualise ? Math.pow(1 + total, 1 / years) - 1 : total;
    const d = (x) => new Date(x * 1000).toISOString().slice(0, 10);
    return { v, basis: `${d(startPt[0])} to ${d(end[0])}, ${annualise ? 'a year' : 'cumulative'}, dividends reinvested`, total, years };
  }
  function tsrAvailable(hist) {
    const { daily, monthly } = adjSeries(hist);
    if (!daily.length && !monthly.length) return 0;
    const first = Math.min(daily.length ? daily[0][0] : Infinity, monthly.length ? monthly[0][0] : Infinity);
    const last = (daily.length ? daily[daily.length - 1] : monthly[monthly.length - 1])[0];
    return (last - first) / DAY;
  }

  /* ---------- consensus revisions ---------- */
  const CONS_PERIODS = [['7d', '1 week', 7], ['1m', '1 month', 30], ['2m', '2 months', 60], ['3m', '3 months', 90], ['6m', '6 months', 182], ['1y', '1 year', 365], ['2y', '2 years', 730], ['3y', '3 years', 1095]];
  function consChange(c, period, which) {
    if (!c || !c.history || !c.history.length) return null;
    const spec = CONS_PERIODS.find((p) => p[0] === period);
    if (!spec) return null;
    const label = (c.labels || {})[which || 'fy0'];
    const H = c.history, last = H[H.length - 1];
    if (!label || num((last.eps || {})[label]) === null) return null;
    const end = Date.parse(last.d) / 1000, target = end - spec[2] * DAY, tol = Math.max(3, Math.floor(spec[2] / 10)) * DAY;
    let best = null;
    for (let i = 0; i < H.length - 1; i++) {
      const v = num((H[i].eps || {})[label]);
      if (v === null || !v) continue;
      const gap = Math.abs(Date.parse(H[i].d) / 1000 - target);
      if (gap <= tol && (!best || gap < best.gap)) best = { gap, h: H[i], v };
    }
    if (!best) return null;
    return { v: last.eps[label] / best.v - 1, basis: `${label} EPS, ${best.h.d} to ${last.d}: $${best.v.toFixed(2)} to $${last.eps[label].toFixed(2)}` };
  }
  function consAvailable(c) {
    if (!c || !c.history || !c.history.length) return 0;
    const label = (c.labels || {}).fy0;
    const pts = c.history.filter((h) => num((h.eps || {})[label]) !== null);
    return pts.length > 1 ? (Date.parse(pts[pts.length - 1].d) - Date.parse(pts[0].d)) / 864e5 : 0;
  }

  /* ---------- periods on offer ---------- */
  function periodOptions(metric, data) {
    // data: [{ticker, f, hist, cons}]; options run to the longest any name supports
    if (metric === 'tsr') {
      const maxDays = Math.max(0, ...data.map((d) => tsrAvailable(d.hist)));
      return TSR_PERIODS.filter((p) => p[0] === 'ytd' || p[0] === 'max' || p[2] <= maxDays + 5).map((p) => [p[0], p[1]]);
    }
    if (metric === 'cons') {
      const maxDays = Math.max(0, ...data.map((d) => consAvailable(d.cons)));
      return CONS_PERIODS.filter((p) => p[2] <= maxDays + Math.max(3, p[2] / 10)).map((p) => [p[0], p[1]]);
    }
    const maxY = Math.max(0, ...data.map((d) => maxYears(d.f, metric)));
    const opts = [['ttm', 'Last 12 months']];
    for (let y = 1; y <= maxY; y++) opts.push([String(y), y === 1 ? 'Latest fiscal year' : `${y} years`]);
    return opts;
  }

  function value(metric, period, d) {
    if (metric === 'fcfm') return d.f ? fcfMargin(d.f, period) : null;
    if (metric === 'roe') return d.f ? roe(d.f, period) : null;
    if (metric === 'revg') return d.f ? cagr(d.f, 'revenue', period) : null;
    if (metric === 'epsg') return d.f ? cagr(d.f, 'eps_diluted', period) : null;
    if (metric === 'tsr') return d.hist ? tsr(d.hist, period) : null;
    if (metric === 'cons') return consChange(d.cons, period, 'fy0');
    return null;
  }

  /* Percentile score within the ranked set: best = 100, worst = 0, ties share the average rank. */
  function scores(vals) {
    const n = vals.length;
    if (n === 1) return [100];
    const order = vals.map((v, i) => [v, i]).sort((a, b) => a[0] - b[0]);
    const out = new Array(n);
    let i = 0;
    while (i < n) {
      let j = i;
      while (j + 1 < n && order[j + 1][0] === order[i][0]) j++;
      const r = (i + j) / 2;
      for (let k = i; k <= j; k++) out[order[k][1]] = r / (n - 1) * 100;
      i = j + 1;
    }
    return out;
  }

  /* picks: [{metric, period, weight}]. Returns {ranked:[{ticker, score, cells:{metric:{v,basis,score}}}], unranked:[{ticker, missing:[label]}]} */
  function rank(picks, data) {
    const cells = data.map((d) => { const c = {}; picks.forEach((p) => { c[p.metric] = value(p.metric, p.period, d); }); return { d, c }; });
    const ok = cells.filter((x) => picks.every((p) => x.c[p.metric] && num(x.c[p.metric].v) !== null));
    const unranked = cells.filter((x) => !ok.includes(x)).map((x) => ({ ticker: x.d.ticker, bank: isBank(x.d.f), missing: picks.filter((p) => !(x.c[p.metric] && num(x.c[p.metric].v) !== null)).map((p) => METRICS[p.metric].label), cells: x.c }));
    picks.forEach((p) => {
      const sc = scores(ok.map((x) => x.c[p.metric].v));
      ok.forEach((x, i) => { x.c[p.metric] = Object.assign({}, x.c[p.metric], { score: sc[i] }); });
    });
    const wsum = picks.reduce((s, p) => s + (p.weight || 1), 0) || 1;
    const ranked = ok.map((x) => ({ ticker: x.d.ticker, cells: x.c, score: picks.reduce((s, p) => s + x.c[p.metric].score * (p.weight || 1), 0) / wsum }))
      .sort((a, b) => b.score - a.score || a.ticker.localeCompare(b.ticker));
    return { ranked, unranked };
  }

  return { isBank, METRICS, TSR_PERIODS, CONS_PERIODS, fcfMargin, roe, cagr, tsr, consChange, periodOptions, value, scores, rank, maxYears, tsrAvailable, consAvailable };
});
