const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');

const html = fs.readFileSync('autonomous_ai/dashboard_static/index.html', 'utf8');
const app = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');

test('dashboard exposes observation-only pause and resume controls', () => {
  assert.match(html, /id="observation-controls"/);
  assert.match(html, /data-supervisor-action="supervisor_pause"/);
  assert.match(html, /data-supervisor-action="supervisor_resume"/);
  assert.match(html, /静默只停止新的前台 UIA 采样和由其触发的模型分析/);
  assert.match(app, /renderSupervisorControls\(data\)/);
  assert.match(app, /\['monitoring','paused'\]\.includes\(status\)/);
  assert.match(app, /lease\.active && lease\.run_id === runId/);
});

test('supervisor requests use checked preconditions and a dedicated receipt namespace', () => {
  assert.match(app, /sendSupervisorAction\(\{action, expected_run_id: runId, expected_status: status\}\)/);
  assert.match(app, /action: 'supervisor_receipt_lookup'/);
  assert.match(app, /receiptNamespace: 'supervisor'/);
  assert.match(app, /lookupSupervisorReceipt\(item\.request_id\)/);
  assert.doesNotMatch(app, /data-supervisor-action="supervisor_stop"/);
});
