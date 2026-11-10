const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'index.html'), 'utf8');
const app = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'app.js'), 'utf8');

test('dashboard provides application/window scope editor and effective activity', () => {
  assert.match(html, /id="observation-scope-editor"/);
  assert.match(html, /id="observation-scope-default"/);
  assert.match(html, /id="observation-scope-rules"/);
  assert.match(html, /id="observation-scope-activity"/);
  assert.match(html, /规则会在 UIA 文本读取之前判断/);
  assert.match(app, /target === 'application'/);
  assert.match(app, /window_title/);
  assert.match(app, /matched_deny_rule/);
});

test('scope updates are version-bound and have a dedicated receipt lookup', () => {
  assert.match(app, /action: 'observation_scope_update'/);
  assert.match(app, /expected_version: observationScopeLoadedVersion/);
  assert.match(app, /confirmed: true/);
  assert.match(app, /action: 'observation_scope_receipt_lookup'/);
  assert.match(app, /receiptNamespace: 'observation_scope'/);
});

