const assert = require('node:assert/strict');
const R = require('../public/ranker.js');
const close = (a, b, e = 1e-9) => assert.ok(Math.abs(a - b) < e, `${a} != ${b}`);

const f = (rev, fcf, ni, eq, eps) => ({ annual: { period_ends: rev.map((_, i) => `${2016 + i}-12-31`), rows: { revenue: rev, fcf, net_income: ni, equity: eq, eps_diluted: eps } },
  quarterly: { period_ends: ['2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31', '2026-03-31', '2026-06-30', '2026-09-30', '2026-12-31'],
    rows: { revenue: [10, 10, 10, 10, 11, 11, 11, 11], fcf: [2, 2, 2, 2, 3, 3, 3, 3], net_income: [1, 1, 1, 1, 2, 2, 2, 2], equity: [10, 10, 10, 10, 12, 12, 12, 12], eps_diluted: [1, 1, 1, 1, 1.2, 1.2, 1.2, 1.2] } } });
const A = f([100, 110, 121], [10, 22, 24.2], [10, 11, 12.1], [100, 100, 110], [1, 1.1, 1.21]);

// FCF margin averages years; revenue CAGR; ROE on average equity; TTM variants
close(R.fcfMargin(A, '2').v, (0.2 + 0.2) / 2);
close(R.cagr(A, 'revenue', '2').v, 0.1);
close(R.roe(A, '1').v, 12.1 / 105);
assert.equal(R.roe(f([1, 1], [1, 1], [1, 1], [-5, -4], [1, 1]), '1'), null, 'negative equity is not meaningful');
assert.equal(R.cagr(f([1, 1], [1, 1], [1, 1], [1, 1], [-1, 2]), 'eps_diluted', '1'), null, 'loss at the start has no growth rate');
close(R.fcfMargin(A, 'ttm').v, 12 / 44);
close(R.cagr(A, 'revenue', 'ttm').v, 44 / 40 - 1);
assert.equal(R.fcfMargin(A, '5'), null, 'no data that old: not guessed');
assert.equal(R.maxYears(A, 'revg'), 2);
assert.equal(R.maxYears(A, 'fcfm'), 3);

// TSR from dividend-adjusted closes, annualised beyond a year
const day = 86400, t0 = Date.UTC(2021, 0, 4) / 1000;
const bars = []; for (let i = 0; i <= 5 * 365; i++) bars.push([t0 + i * day, 0, 0, 0, 100, 0, 100 * Math.pow(1.1, i / 365)]);
const tr = R.tsr({ bars }, '3y');
close(tr.v, 0.1, 1e-3);
assert.ok(R.tsr({ bars: bars.map((b) => b.slice(0, 6)) }, '1y') === null, 'no adjusted prices: no TSR');
close(R.tsr({ bars }, '6m').v, Math.pow(1.1, 182 / 365) - 1, 2e-3);

// consensus change between two stored points for the same fiscal year
const cons = { labels: { fy0: 'FY2027' }, history: [{ d: '2026-09-24', eps: { FY2027: 14 } }, { d: '2026-11-23', eps: { FY2027: 14.5 } }, { d: '2026-12-23', eps: { FY2027: 15 } }] };
close(R.consChange(cons, '3m').v, 15 / 14 - 1);
close(R.consChange(cons, '1m').v, 15 / 14.5 - 1);
assert.equal(R.consChange(cons, '1y'), null);
assert.deepEqual(R.periodOptions('cons', [{ cons }]).map((p) => p[0]), ['7d', '1m', '2m', '3m']);

// percentile scores and a two-metric composite
assert.deepEqual(R.scores([1, 3, 2]), [0, 100, 50]);
assert.deepEqual(R.scores([5, 5]), [50, 50]);
const B = f([100, 105, 110.25], [5, 5.25, 5.5], [5, 5, 5], [100, 100, 100], [1, 1.05, 1.1025]);
const out = R.rank([{ metric: 'revg', period: '2', weight: 1 }, { metric: 'fcfm', period: '1', weight: 2 }], [{ ticker: 'A', f: A }, { ticker: 'B', f: B }, { ticker: 'C', f: null }]);
assert.deepEqual(out.ranked.map((x) => x.ticker), ['A', 'B']);
assert.equal(out.ranked[0].score, 100);
assert.deepEqual(out.unranked, [{ ticker: 'C', bank: false, missing: ['Revenue growth', 'FCF margin'], cells: { revg: null, fcfm: null } }]);
console.log('ranker tests passed');
