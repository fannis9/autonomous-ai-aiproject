const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'index.html'), 'utf8');
const app = fs.readFileSync(path.join(root, 'autonomous_ai', 'dashboard_static', 'app.js'), 'utf8');

test('conversation profile is explicitly loaded and edits closed persona/context fields', () => {
  assert.match(html, /id="conversation-profile-load"/);
  assert.match(html, /id="conversation-profile-assistant-name"/);
  assert.match(html, /id="conversation-profile-user-name"/);
  assert.match(html, /id="conversation-profile-contexts"/);
  assert.match(html, /不会授予权限、批准动作、创建目标或形成助手承诺/);
  assert.match(app, /action: 'conversation_profile_read'/);
  assert.match(app, /context_entries: contextEntries/);
});

test('profile save is version-bound, confirmed and reconciled by dedicated receipt', () => {
  assert.match(app, /action: 'conversation_profile_update'/);
  assert.match(app, /expected_version: conversationProfileLoaded\.version/);
  assert.match(app, /confirmed: true/);
  assert.match(app, /action: 'conversation_profile_receipt_lookup'/);
  assert.match(app, /receiptNamespace: 'conversation_profile'/);
});

