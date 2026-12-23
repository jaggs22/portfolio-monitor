const assert = require('assert');
const L = require('../public/lib.js');
// dollars become shares at the entry price
let hs = L.dollarsToShares([{ ticker: 'V', weight: 10000 }, { ticker: 'LIN', weight: 5000 }, { ticker: 'XYZ', weight: 100 }], { V: 400, LIN: 500 }, 7);
assert.deepStrictEqual(hs[0], { ticker: 'V', weight: 10000, shares: 25, cost: 400, at: 7 });
assert.strictEqual(hs[2].shares, undefined, 'no price: stays in dollars');
// positions already in shares are kept as they are
assert.strictEqual(L.dollarsToShares(hs, { V: 999 })[0].cost, 400);
// the book is valued at the latest price, not the dollars typed in
const b = L.valueBook(hs, { V: { price: 440, prev: 430 }, LIN: { price: 450, prev: 455 } });
assert.strictEqual(b.value, 25 * 440 + 10 * 450 + 100);
assert.strictEqual(Math.round(b.gain), 1000 - 500);
assert.strictEqual(b.day, 25 * 10 - 10 * 5);
// clean keeps the share fields
assert.strictEqual(L.cleanHoldings([{ ticker: 'v', weight: 1, shares: 2, cost: 3, at: 4 }])[0].shares, 2);
console.log('book tests passed');
