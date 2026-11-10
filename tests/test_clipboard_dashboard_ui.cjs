const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');

const html = fs.readFileSync('autonomous_ai/dashboard_static/index.html', 'utf8');
const app = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');

test('clipboard preview is rendered as text and cleared on edit, close, expiry, confirmation, and pagehide', () => {
  assert.match(html, /id="clipboard-preview-text"/);
  assert.match(html, /id="clipboard-non-sensitive"/);
  assert.match(app, /\$\('clipboard-preview-text'\)\.textContent\s*=\s*preview\.text/);
  assert.doesNotMatch(app, /clipboard-preview-text[^\n]*innerHTML/);
  assert.match(app, /clipboard-input'\)\.addEventListener\('input'/);
  assert.match(app, /clipboard-close'\)\.addEventListener\('click'/);
  assert.match(app, /setTimeout\(\(\)\s*=>\s*clearClipboardPreview/);
  assert.match(app, /clipboard-confirm'\)\.addEventListener\('click'/);
  assert.match(app, /addEventListener\('pagehide'/);
});

test('confirm request is metadata-only and clipboard body is never added to snapshot state', () => {
  const confirmStart = app.indexOf("clipboardPost('/api/clipboard/confirm'");
  assert.notEqual(confirmStart, -1);
  const confirmBody = app.slice(confirmStart, app.indexOf('});', confirmStart));
  assert.match(confirmBody, /content_sha256/);
  assert.doesNotMatch(confirmBody, /text:\s*pending\.text/);
  assert.doesNotMatch(app, /localStorage|sessionStorage/);
});

test('blank goal input creates a dedicated paused clipboard goal before preview', () => {
  assert.match(html, /id="clipboard-goal-id"[^>]*placeholder="自动创建 clipboard-action-/);
  assert.doesNotMatch(html, /id="clipboard-goal-id"[^>]*required/);
  assert.match(app, /goalId = `clipboard-action-\$\{crypto\.randomUUID\(\)\}`/);
  const prepare = app.indexOf("clipboardPost('/api/clipboard/goal'");
  const propose = app.indexOf("clipboardPost('/api/clipboard/proposal'");
  assert.ok(prepare >= 0 && propose > prepare);
  assert.match(app.slice(prepare, propose), /preparedGoal\.status !== 'paused'/);
});
