const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');

const app = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');

test('only paused or failed goal cards expose the checked resume control', () => {
  assert.match(app, /if \(\['paused','failed'\]\.includes\(goal\.status\)\) actions\.append\(actionButton\('恢复', 'goal_resume', goal\)\)/);
  assert.match(app, /\{goal_resume: 'RESUME', goal_cancel: 'CANCEL', goal_wake: 'WAKE'\}/);
  assert.match(app, /const expected = `\$\{verb\} goal \$\{goal\.goal_id\}`/);
  assert.match(app, /expected_version: goal\.version, expected_status: goal\.status/);
});

test('resume is submitted only with the exact target-bound typed confirmation', () => {
  assert.match(app, /\['goal_resume', 'goal_cancel', 'goal_wake'\]\.includes\(action\)/);
  assert.match(app, /if \(answer !== expected\)/);
  assert.match(app, /confirmation: `\$\{\{goal_resume: 'RESUME', goal_cancel: 'CANCEL', goal_wake: 'WAKE'\}\[action\]\} goal \$\{goal\.goal_id\}`/);
});
