const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');

const html = fs.readFileSync('autonomous_ai/dashboard_static/index.html', 'utf8');
const app = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');

test('memory body is loaded only on explicit inspect and rendered as text', () => {
  assert.match(html, /id="memory-load-list"/);
  assert.match(html, /id="memory-inspect"/);
  assert.match(html, /id="memory-content"/);
  assert.match(app, /memory-load-list'\)\.addEventListener\('click'/);
  assert.match(app, /memory-inspect'\)\.addEventListener\('click'/);
  assert.match(app, /\$\('memory-content'\)\.textContent = item\.content/);
  assert.doesNotMatch(app, /memory-content[^\n]*innerHTML/);
  assert.match(app, /fetch\(path, \{method: 'POST', cache: 'no-store'/);
});

test('correction and archive require signed preview, inline human confirmation, and refresh on success', () => {
  assert.match(app, /prepareMemoryChange\('correct'\)/);
  assert.match(app, /prepareMemoryChange\('archive'\)/);
  assert.match(html, /保留既有历史与来源关联/);
  assert.match(app, /confirmation_token: prepared\.confirmation_token/);
  assert.match(app, /human_confirmed: true/);
  assert.match(app, /await loadMemoryList\(receipt\.memory_id\)/);
  assert.match(app, /memory_stale/);
});
