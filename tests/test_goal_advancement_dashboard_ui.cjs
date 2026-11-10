const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'index.html'), 'utf8');
const app = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'app.js'), 'utf8');

test('long-term advancement panel distinguishes stale leases and closed goal boundaries', () => {
  assert.match(html, /id="goal-advancement-state"/);
  assert.match(html, /id="goal-advancement-budget"/);
  assert.match(html, /id="goal-advancement-boundaries"/);
  assert.match(app, /function renderGoalAdvancement/);
  assert.match(app, /lifecycle_lease_inactive: '统一生命周期租约已失效'/);
  assert.match(app, /scheduler_lease_inactive: '调度器租约已失效'/);
  assert.match(app, /zero_tool_only' \? '仅零工具认知目标'/);
  assert.match(app, /manual_actions_only' \? '仅人工确认操作'/);
  assert.match(app, /automatic_dispatch_disabled: '仅处理人工确认操作/);
  assert.match(app, /工具预算不等于权限/);
  assert.match(app, /renderGoalAdvancement\(data\)/);
});
