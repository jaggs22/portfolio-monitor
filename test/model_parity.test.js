// The app's call must be the Excel model's call: same value and same 12-month target for every covered name.
const assert = require('assert');
const E = require('../public/engine.js');
const idx = require('../public/data/models.json').models;
let n = 0;
for (const t of Object.keys(idx)) {
  if (!idx[t].dcf) continue;
  const r = JSON.parse(JSON.stringify(require(`../public/data/research/${t}.json`)));
  r.dcf = idx[t].dcf;
  assert.ok(Math.abs(E.dcfValue(r, 'base', null) - r.dcf.vps) < 0.01, `${t}: app value differs from the workbook`);
  const pt = E.valueOf(r, { price: 1, beta: 1 }, { rf: 4, erp: 5 }, 'base', null).value;
  assert.ok(Math.abs(pt - r.dcf.pt) < 0.01, `${t}: app target differs from the workbook`);
  // a disputed driver moves the value in the expected direction
  assert.ok(E.dcfValue(r, 'base', { margin_end: r.drivers.margin_end.base + 1 }) > E.dcfValue(r, 'base', null), `${t}: higher margin should raise value`);
  n++;
}
assert.ok(n >= 15, 'every covered name has a model');
console.log(`model parity tests passed (${n} names)`);
