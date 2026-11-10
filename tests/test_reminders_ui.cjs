// Reminder UI behavior without a browser, HTTP listener, model or real notification.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');
assert.match(source, /async function loadSnapshot\(/, 'fixture must use the app\'s actual refresh entrypoint');
const nodes = new Map();
const makeNode = () => ({children: [], handlers: {}, dataset: {}, value: '', hidden: false,
  checked: false, disabled: false, textContent: '',
  append(...items) {this.children.push(...items);}, replaceChildren() {this.children = [];},
  get childElementCount() {return this.children.length;},
  addEventListener(name, fn) {this.handlers[name] = fn;}});
const get = id => {if (!nodes.has(id)) nodes.set(id, makeNode()); return nodes.get(id);};
let idSequence = 0;
let failNext = false;
let holdNext = false;
let release;
let failRefresh = false;
let refreshCount = 0;
const requests = [];
const ctx = vm.createContext({$: get, token: 'control-token', Date, AbortController,
  crypto: {randomUUID: () => `12345678-1234-4234-8234-${String(++idSequence).padStart(12, '0')}`},
  document: {querySelectorAll() {return []; }},
  setTimeout() {return 1;}, clearTimeout() {}, activeLease: value => value?.active === true,
  fmtDateTime: value => value,
  async loadSnapshot() {refreshCount++; if (failRefresh) throw new Error('snapshot unavailable');},
  el(tag, cls, label) {return Object.assign(makeNode(), {tag, cls, textContent: label});},
  async fetch(path, options) {
    requests.push({path, options});
    if (failNext) {failNext = false; throw new Error('network failure');}
    if (holdNext) {holdNext = false; await new Promise(resolve => {release = resolve;});}
    const payload = JSON.parse(options.body);
    const operation = path.split('/').at(-1);
    const result = operation === 'preview' ? {request_id: payload.request_id,
      summary: {reminder_id: payload.reminder_id, title: payload.title, due_at: payload.due_at},
      confirmation_token: 'signed-token', expires_at: new Date(Date.now() + 60000).toISOString()}
      : {operation, request_id: payload.request_id, reminder: {reminder_id: payload.reminder_id,
        status: operation === 'cancel' ? 'cancelled' : operation === 'acknowledge' ? 'acknowledged' : 'scheduled', version: 2}};
    return {ok: true, status: 200, async json() {return {ok: true, result};}};
  }
});
vm.runInContext(source.slice(source.indexOf('let reminderDraft = null;'), source.indexOf('let noteReadRevision = 0;')), ctx);

(async () => {
  const event = {preventDefault() {}};
  await ctx.previewReminder(event);
  assert.equal(requests.length, 0, 'blank reminder cannot send a preview');
  const title = '<script>literal user title</script>';
  get('reminder-title').value = title;
  get('reminder-due').value = '2026-11-04T10:20';
  await ctx.previewReminder(event);
  assert.equal(requests.length, 1, 'preview only, no create');
  const draftRequest = JSON.parse(requests[0].options.body);
  assert.deepEqual(Object.keys(draftRequest).sort(), ['due_at', 'reminder_id', 'request_id', 'title']);
  assert.equal(draftRequest.due_at, new Date('2026-11-04T10:20').toISOString());
  assert.equal(draftRequest.title, title);
  assert.match(get('reminder-preview-text').textContent, /UTC[+-]\d\d:\d\d \/ UTC /);
  assert.ok(get('reminder-preview-text').textContent.startsWith(title), 'preview uses literal textContent');
  assert.equal(get('reminder-confirm-check').checked, false);
  await ctx.confirmReminderCreate();
  assert.equal(requests.length, 1, 'unchecked confirmation cannot create');
  get('reminder-confirm-check').checked = true;
  await ctx.confirmReminderCreate();
  assert.equal(requests.length, 2);
  const created = JSON.parse(requests[1].options.body);
  assert.equal(requests[1].path, '/api/reminders/create');
  assert.equal(requests[1].options.headers['X-Control-Token'], 'control-token');
  assert.equal(created.confirmed, true);
  assert.equal(created.request_id, draftRequest.request_id);
  assert.equal(created.confirmation_token, 'signed-token');
  assert.equal(get('reminder-confirm-panel').hidden, true);
  assert.match(get('reminder-feedback').textContent, /持久回执/);
  assert.equal(refreshCount, 1, 'confirmed mutation uses the real loadSnapshot entrypoint');
  await ctx.previewReminder(event);
  get('reminder-form').handlers.input();
  assert.equal(get('reminder-confirm-panel').hidden, true, 'editing invalidates signed preview');
  assert.equal(get('reminder-confirm-check').checked, false);
  get('reminder-due').value = '';
  await ctx.previewReminder(event);
  assert.equal(JSON.parse(requests.at(-1).options.body).due_at, null, 'blank due means undated todo');

  const item = {reminder_id: draftRequest.reminder_id, title, due_at: null, status: 'scheduled', version: 7};
  const countBeforeRender = requests.length;
  ctx.renderReminders([item, {...item, status: 'fired', due_at: new Date().toISOString()},
    {...item, status: 'scheduled', due_at: new Date().toISOString()}, {...item, status: 'acknowledged'}], null, null);
  assert.equal(requests.length, countBeforeRender, 'refresh/render never fires or creates reminders');
  const rows = get('reminder-inbox').children;
  assert.equal(rows[0].children[0].textContent, title, 'inbox title remains literal text');
  assert.equal(rows[0].children.length, 5, 'undated todo offers cancel and complete');
  assert.equal(rows[1].children.length, 5, 'fired inbox offers cancel and acknowledgement');
  assert.equal(rows[2].children.length, 4, 'scheduled dated reminder cannot be acknowledged before firing');
  assert.equal(rows[3].children.length, 3, 'terminal record offers no mutation');
  item.version = 99;
  failNext = true;
  await rows[0].children[3].handlers.click();
  const unknown = requests.at(-1);
  const bound = JSON.parse(unknown.options.body);
  assert.equal(bound.expected_version, 7, 'CAS binding is captured from the rendered record');
  assert.equal(bound.expected_status, 'scheduled');
  assert.equal('title' in bound, false, 'cancel sends identifiers/status/version only');
  assert.match(get('reminder-feedback').textContent, /结果未知/);
  const beforeBlocked = requests.length;
  await rows[0].children[4].handlers.click();
  assert.equal(requests.length, beforeBlocked, 'unknown outcome blocks new mutation IDs');
  await get('reminder-retry').handlers.click();
  assert.equal(requests.at(-1).path, unknown.path);
  assert.equal(requests.at(-1).options.body, unknown.options.body, 'retry preserves exact request ID and binding');
  assert.match(get('reminder-feedback').textContent, /持久回执/);

  holdNext = true;
  const pending = rows[1].children[4].handlers.click();
  const beforeDuplicate = requests.length;
  await rows[1].children[4].handlers.click();
  assert.equal(requests.length, beforeDuplicate, 'double submit sends once');
  release(); await pending;
  assert.equal(JSON.parse(requests.at(-1).options.body).expected_status, 'fired');
  failRefresh = true;
  await rows[0].children[3].handlers.click();
  assert.match(get('reminder-feedback').textContent, /持久回执/);
  assert.match(get('reminder-feedback').textContent, /列表刷新失败/);
  assert.doesNotMatch(get('reminder-feedback').textContent, /结果未知/);
  assert.equal(get('reminder-retry').hidden, true, 'known success must never become an unknown mutation');
  failRefresh = false;
  const runId = 'run-id';
  const worker = {state: 'running', parent_run_id: runId, last_checked_at: new Date().toISOString(), fired_count: 2};
  const lifecycle = {run: {run_id: runId, status: 'running'}, lease: {active: true}};
  ctx.renderReminders([], worker, lifecycle);
  assert.match(get('reminder-worker-status').textContent, /运行中/);
  ctx.renderReminders([], {...worker, last_checked_at: new Date(Date.now() - 60000).toISOString()}, lifecycle);
  assert.match(get('reminder-worker-status').textContent, /不可用/);
  ctx.renderReminders([], worker, {...lifecycle, run: {...lifecycle.run, status: 'paused'}});
  assert.match(get('reminder-worker-status').textContent, /不可用/);
  assert.equal(source.includes('innerHTML'), false);
  assert.equal(source.includes('localStorage'), false);
  assert.equal(source.includes('sessionStorage'), false);
  console.log('Reminder UI: signed preview/create, local/UTC labels, literal titles, CAS, exact retry, double submit, stale worker and confirmed-receipt refresh failure passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
