const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');

const html = fs.readFileSync('autonomous_ai/dashboard_static/index.html', 'utf8');
const app = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');

test('goal continuity is an explicit read-only POST and renders projection fields as text', () => {
  assert.match(html, /id="goal-continuity-form"/);
  assert.match(html, /查看上次进度/);
  assert.match(html, /id="continuity-unknown"/);
  assert.match(app, /fetch\('\/api\/goal-continuity', \{method: 'POST', cache: 'no-store'/);
  assert.match(app, /goal_id: goalId/);
  assert.match(app, /\$\(ids\[index\]\)\.textContent = item/);
  assert.match(app, /continuity-evidence'\)\.textContent/);
  assert.match(app, /slice\(0, 12\)/);
  assert.doesNotMatch(app, /continuity-[^\n]*innerHTML/);
});

test('goal cards offer ID selection without embedding private goal content in continuity controls', () => {
  assert.match(app, /selectContinuity\.dataset\.continuityGoal = goal\.goal_id/);
  assert.match(app, /goal-continuity-id'\)\.value = button\.dataset\.continuityGoal/);
  assert.match(html, /pattern="\[A-Za-z0-9._:-\]\{1,128\}"/);
});
