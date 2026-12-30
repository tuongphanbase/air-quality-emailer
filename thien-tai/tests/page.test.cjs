// Run: node --test tests/page.test.cjs   (the status page's pure helpers, no browser)
const test = require('node:test');
const assert = require('node:assert');
const lib = require('../docs/lib.js');

test('numbers use the Vietnamese thousands dot', () => {
  assert.strictEqual(lib.fmtInt(12345.6), '12.346');
  assert.strictEqual(lib.fmtInt(null), '—');
  assert.strictEqual(lib.ddmm('2026-12-31'), '31/12');
});

test('a river chart draws the past, the forecast and the flood levels it reaches', () => {
  const r = {name: 'Sông Hương tại Huế', dates: ['2026-08-22', '2026-08-23', '2026-08-24', '2026-08-25'],
             q: [100, 120, 400, 380], qmax: [null, null, 500, 450],
             thresholds: {q2: 340, q5: 510, q20: 900}};
  const svg = lib.riverSvg(r, {today: '2026-08-24'});
  assert.match(svg, /^<svg /);
  assert.match(svg, /Lũ 2 năm/);
  assert.match(svg, /Lũ 5 năm/);          // 510 is under the chart top (550)
  assert.doesNotMatch(svg, /Lũ 20 năm/);  // 900 is above it
  assert.match(svg, /stroke-dasharray="5 3"/);
  assert.strictEqual(lib.riverSvg({dates: [], q: []}, {}), '');
});

test('names are escaped', () => {
  assert.strictEqual(lib.esc('<b>"x"</b>'), '&lt;b&gt;&quot;x&quot;&lt;/b&gt;');
});

test('a weather cell takes the worst finding of that city and day', () => {
  const findings = [{kind: 'rain', place: 'Huế', date: '2026-08-25', severity: 2},
                    {kind: 'wind', place: 'Huế', date: '2026-08-25', severity: 3},
                    {kind: 'river', place: 'Huế', date: '2026-08-25', severity: 3}];
  assert.strictEqual(lib.cellSeverity(findings, 'Huế', '2026-08-25'), 3);
  assert.strictEqual(lib.cellSeverity(findings.slice(0, 1), 'Huế', '2026-08-25'), 2);
  assert.strictEqual(lib.cellSeverity(findings, 'Huế', '2026-08-26'), 0);
});
