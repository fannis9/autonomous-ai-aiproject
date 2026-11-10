const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'index.html'), 'utf8');
const app = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'app.js'), 'utf8');

test('suggestion queue exposes quiet controls and explicitly caps each presentation at one', () => {
  assert.match(html, /id="suggestion-queue-summary"/);
  assert.match(html, /data-suggestion-quiet-seconds="3600"/);
  assert.match(html, /id="suggestion-quiet-clear"/);
  assert.match(html, /任何时候最多呈现 1 条/);
  assert.match(app, /data\?\.suggestion_queue/);
  assert.match(app, /queue\.max_presented/);
  assert.doesNotMatch(app, /data\.reflection_candidates \|\| \[\]\)\.map/);
});

test('candidate snooze/reject and global quiet use checked durable actions and receipts', () => {
  assert.match(app, /action: 'suggestion_snooze'/);
  assert.match(app, /expected_candidate_version: candidate\.candidate_version/);
  assert.match(app, /action: 'suggestion_reject'/);
  assert.match(app, /action: 'suggestion_quiet'/);
  assert.match(app, /expected_version: version/);
  assert.match(app, /action: 'suggestion_receipt_lookup'/);
  assert.match(app, /receiptNamespace: 'suggestion'/);
});

test('explicit usefulness feedback is version-bound and visible only as safe ratings and counts', () => {
  assert.match(html, /有用\/没帮助/);
  assert.match(app, /action: 'suggestion_feedback'/);
  assert.match(app, /rating/);
  assert.match(app, /candidate\.feedback === rating/);
  assert.match(app, /feedback_summary\?\.rated_count/);
  assert.match(app, /suggestion_feedback: '你的建议评价已记录。'/);
});

