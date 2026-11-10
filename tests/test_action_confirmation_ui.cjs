// Behavioral checks for the embedded-browser approval form. No HTTP or tool calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');
const nodes = new Map();
const get = id => {
  if (!nodes.has(id)) nodes.set(id, {
    value: '', hidden: true, disabled: false, textContent: '', handlers: {},
    focus() {}, addEventListener(event, fn) { this.handlers[event] = fn; }
  });
  return nodes.get(id);
};
let calls = [];
let release;
const ctx = vm.createContext({
  $: get, text: (id, value) => { get(id).textContent = value; },
  crypto: {randomUUID: () => '12345678-1234-4234-8234-123456789abc'},
  actionDecisionsInFlight: new Set(), unresolvedActionDecisions: new Map(),
  refreshActionApprovalControls() {},
  async submitActionApprovalDecision(payload) {
    calls.push(payload);
    await new Promise(resolve => { release = resolve; });
    return true;
  }
});
vm.runInContext('let pendingActionDecision = null;\n' + source.slice(
  source.indexOf('function beginActionApprovalDecision('),
  source.indexOf('async function submitActionApprovalDecision(')), ctx);

(async () => {
  const item = {action_id: 'action-1', goal_id: 'goal-1', goal_version: 4,
    goal_status: 'in_progress', tool: 'desktop_set_value', arguments_sha256: 'hash-1'};
  ctx.beginActionApprovalDecision(item, 'approve');
  assert.equal(get('action-decision-form').hidden, false);
  assert.equal(get('action-decision-submit').disabled, true);
  assert.equal(calls.length, 0, 'opening the form must not send approval');
  const event = {preventDefault() {}};
  get('action-decision-input').value = 'wrong';
  await ctx.confirmActionApprovalDecision(event);
  assert.equal(calls.length, 0, 'mismatched confirmation must not send approval');
  ctx.cancelActionApprovalDecision();
  assert.equal(get('action-decision-form').hidden, true);
  assert.equal(calls.length, 0, 'cancel must not send approval');
  ctx.beginActionApprovalDecision(item, 'deny');
  assert.equal(get('action-decision-phrase').textContent, 'DENY action action-1');
  ctx.cancelActionApprovalDecision();
  ctx.beginActionApprovalDecision(item, 'approve');
  get('action-decision-input').value = 'APPROVE action action-1';
  get('action-decision-input').handlers.input();
  assert.equal(get('action-decision-submit').disabled, false);
  item.arguments_sha256 = 'changed-after-opening';
  const pending = ctx.confirmActionApprovalDecision(event);
  await ctx.confirmActionApprovalDecision(event);
  ctx.cancelActionApprovalDecision();
  assert.equal(calls.length, 1, 'double submit must send only once');
  assert.equal(calls[0].arguments_sha256, 'hash-1', 'bind the reviewed proposal');
  assert.equal(get('action-decision-form').hidden, false, 'do not cancel in flight');
  release();
  await pending;
  assert.equal(get('action-decision-input').value, '');
  assert.equal(ctx.actionDecisionsInFlight.size, 0);
  console.log('Inline approval UI: open, mismatch, cancel, deny, exact binding and double submit passed');

  const formElements = Object.fromEntries(['request_id','title','goal_id','kind','priority',
    'max_cycles','max_tool_calls','deadline_at'].map(name => [name, { value: '', focus() {} }]));
  const form = { elements: { namedItem: name => formElements[name] },
    scrollIntoView() {}, reset() {} };
  const draftNodes = new Map();
  const draftGet = id => {
    if (!draftNodes.has(id)) draftNodes.set(id, { hidden: true, checked: true, disabled: false,
      value: '', textContent: '', handlers: {}, addEventListener(event, fn) { this.handlers[event] = fn; },
      scrollIntoView() {}, focus() {} });
    return draftNodes.get(id);
  };
  let draftPreviewCleared = 0;
  const draftCtx = vm.createContext({ crypto: { randomUUID: () => '12345678-1234-4234-8234-123456789abc' },
    createForm: form, createFormRevision: 0, createFormEdited: false, pendingChatGoalDraft: null,
    clearCreatePreview() { draftPreviewCleared++; draftGet('create-confirm').checked = false; }, showToast() {}, el: (tag, cls, label) => ({ tag, cls, label, addEventListener(_event, fn) { this.click = fn; }, type: '' }),
    $: draftGet });
  vm.runInContext(source.slice(source.indexOf('function buildChatGoalDraft('),
    source.indexOf('function invalidateCreatePreviewForFieldChange(')), draftCtx);
  const exactText = '  请整理这份记录\n并保留原格式。  ';
  assert.equal(draftCtx.requestChatGoalDraft(exactText), true);
  assert.equal(formElements.title.value, exactText, 'copy the exact user text');
  assert.equal(formElements.kind.value, 'user_task');
  assert.equal(formElements.priority.value, '80');
  assert.equal(formElements.max_cycles.value, '5');
  assert.equal(formElements.max_tool_calls.value, '1');
  assert.equal(formElements.deadline_at.value, '');
  assert.match(formElements.goal_id.value, /^chat-[0-9a-f-]{36}$/);
  assert.equal(formElements.request_id.value, '');
  assert.equal(draftGet('create-confirm').checked, false);
  assert.equal(draftPreviewCleared, 1);
  const transcript = { children: [], replaceChildren() { this.children = []; },
    append(node) { this.children.push(node); }, scrollTop: 0, scrollHeight: 1 };
  const domNode = () => ({ children: [], append(...items) { this.children.push(...items); },
    addEventListener(_event, fn) { this.click = fn; }, textContent: '', className: '', type: '' });
  draftCtx.document = { createElement: domNode };
  vm.runInContext(source.slice(source.indexOf('function renderConversationMessages('),
    source.indexOf('function conversationCode(')), draftCtx);
  draftGet('conversation-transcript').replaceChildren = transcript.replaceChildren.bind(transcript);
  draftGet('conversation-transcript').append = transcript.append.bind(transcript);
  draftGet('conversation-transcript').scrollTop = 0;
  draftCtx.renderConversationMessages([{ role: 'user', text: exactText }, { role: 'assistant', text: 'model reply' }]);
  assert.equal(transcript.children.length, 2);
  assert.equal(transcript.children[0].children.length, 4, 'user message includes goal and note draft buttons');
  assert.equal(transcript.children[1].children.length, 2, 'assistant message has no draft button');
  transcript.children[0].children[2].click();
  assert.equal(formElements.title.value, exactText, 'message button uses exact user-authored text');
  transcript.children[0].children[3].click();
  assert.equal(formElements.kind.value, 'note', 'explicit note affordance selects NOTE only');
  assert.equal(formElements.title.value, exactText, 'note draft preserves exact user instruction');
  assert.equal(draftGet('create-confirm').checked, false, 'note draft cannot reuse goal confirmation');
  draftCtx.createFormEdited = false;
  draftGet('conversation-input').value = 'composer text';
  draftGet('conversation-goal-draft').handlers.click();
  assert.equal(formElements.title.value, 'composer text', 'composer action copies only the current user input');
  draftGet('conversation-note-draft').handlers.click();
  assert.equal(formElements.kind.value, 'note');
  assert.equal(formElements.title.value, 'composer text');
  assert.equal(draftCtx.buildChatGoalDraft('not authorized', 'unknown'), null);
  assert.equal(draftCtx.requestChatGoalDraft('  \n'), false, 'reject blank messages');
  assert.equal(draftCtx.requestChatGoalDraft('x'.repeat(501)), false, 'reject overlong messages without truncation');
  formElements.title.value = 'existing edited title';
  draftCtx.createFormEdited = true;
  assert.equal(draftCtx.requestChatGoalDraft('replace me'), true);
  assert.equal(draftGet('chat-goal-overwrite').hidden, false, 'ask inline before overwriting edited form');
  assert.equal(formElements.title.value, 'existing edited title', 'retain edits until confirmed');
  draftCtx.cancelChatGoalDraftOverwrite();
  assert.equal(draftGet('chat-goal-overwrite').hidden, true);
  draftCtx.requestChatGoalDraft('confirmed replacement');
  draftCtx.confirmChatGoalDraftOverwrite();
  assert.equal(formElements.title.value, 'confirmed replacement');
  console.log('Chat-to-goal draft: exact text, limits, defaults, cleared confirmation and inline overwrite passed');

  const noteNodes = new Map();
  const makeNode = () => ({ children: [], textContent: '', hidden: false, handlers: {},
    append(...items) { this.children.push(...items); }, replaceChildren() { this.children = []; },
    get childElementCount() { return this.children.length; },
    addEventListener(name, fn) { this.handlers[name] = fn; } });
  const noteGet = id => {
    if (!noteNodes.has(id)) noteNodes.set(id, makeNode());
    return noteNodes.get(id);
  };
  const noteRequests = [];
  const privateContent = '<script>not markup</script>\n完整正文';
  const noteId = '12345678-1234-4234-8234-123456789abc';
  let failRead = false;
  let holdRead = null;
  const noteCtx = vm.createContext({ $: noteGet, token: 'control-token', AbortController,
    setTimeout() { return 1; }, clearTimeout() {}, fmtDateTime: value => value,
    el(tag, cls, label) { return Object.assign(makeNode(), {tag, cls, textContent: label}); },
    async fetch(path, options) {
      noteRequests.push({ path, options });
      if (holdRead) await new Promise(resolve => { holdRead = resolve; });
      return {ok: !failRead, async json() { return failRead ? {ok: false} : {ok: true, result: {
        note_id: noteId, filename: '<safe>.md', content: privateContent, verified: true, content_sha256: 'a'.repeat(64)
      }}; }};
    }
  });
  vm.runInContext(source.slice(source.indexOf('let noteReadRevision = 0;'),
    source.indexOf('function renderActionApprovals(')), noteCtx);
  noteCtx.renderNotes([{note_id: noteId, filename: 'safe.md', content_chars: 42, verified: true, status: 'verified',
    content_sha256: 'a'.repeat(64), created_at: 'now'}]);
  assert.equal(noteRequests.length, 0, 'catalog refresh must never retrieve note content');
  await noteGet('notes-catalog').children[0].children[3].handlers.click();
  assert.equal(noteRequests.length, 1);
  assert.equal(noteRequests[0].path, '/api/notes/read');
  assert.equal(noteRequests[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(noteRequests[0].options.body), {note_id: noteId});
  assert.equal(noteRequests[0].options.headers['X-Control-Token'], 'control-token');
  assert.equal(noteGet('note-reader-content').textContent, privateContent, 'body uses literal textContent');
  noteGet('note-reader-close').handlers.click();
  assert.equal(noteGet('note-reader-content').textContent, '', 'close clears private body');
  failRead = true;
  await noteCtx.readNote(noteId);
  assert.equal(noteGet('note-reader-content').textContent, '', 'failed verification must clear old body');
  failRead = false;
  holdRead = true;
  const staleRead = noteCtx.readNote(noteId);
  noteCtx.closeNoteReader();
  holdRead();
  await staleRead;
  assert.equal(noteGet('note-reader').hidden, true);
  assert.equal(noteGet('note-reader-content').textContent, '', 'late response cannot reopen cleared content');
  console.log('Notes UI: explicit read, exact authenticated request, literal content, failure/close clearing and stale response passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
