// Fixed workflow UI behavior: no service, model, file write or automatic approval.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('autonomous_ai/dashboard_static/app.js', 'utf8');
const html = fs.readFileSync('autonomous_ai/dashboard_static/index.html', 'utf8');
assert.match(source, /async function loadSnapshot\(/);
assert.match(html, /accept="[^"]*\.txt,\.md,\.pdf,\.docx,\.pptx,\.xlsx[^"]*"/);
const nodes = new Map();
const makeNode = () => ({children: [], handlers: {}, dataset: {}, value: '', hidden: false,
  checked: false, disabled: false, textContent: '', lastChild: {textContent: ''}, files: [],
  append(...items) {this.children.push(...items);}, replaceChildren() {this.children = [];},
  get childElementCount() {return this.children.length;}, get options() {return this.children;},
  addEventListener(name, fn) {this.handlers[name] = fn;}});
const get = id => {if (!nodes.has(id)) nodes.set(id, makeNode()); return nodes.get(id);};
let sequence = 0;
let workflow = null;
let content = '<script>literal candidate</script>\n摘要正文';
let filename = 'summary.md';
let failNext = false;
let failRefresh = false;
let holdNext = false;
let release;
const calls = [];
const timeoutDelays = [];
const snapshot = () => ({...workflow});
const ctx = vm.createContext({$: get, token: 'control-token', Date, AbortController,
  crypto: {randomUUID: () => `12345678-1234-4234-8234-${String(++sequence).padStart(12, '0')}`},
  btoa: value => Buffer.from(value, 'binary').toString('base64'),
  document: {querySelectorAll() {return []; }},
  setTimeout(_callback, delay) {timeoutDelays.push(delay); return 1;}, clearTimeout() {}, fmtDateTime: value => value,
  async loadSnapshot() {if (failRefresh) throw new Error('refresh failed');},
  el(tag, cls, label) {return Object.assign(makeNode(), {tag, cls, textContent: label});},
  async fetch(path, options) {
    calls.push({path, options});
    if (failNext) {failNext = false; throw new Error('network failed');}
    if (holdNext) {holdNext = false; await new Promise(resolve => {release = resolve;});}
    const payload = JSON.parse(options.body);
    const operation = path.replace('/api/note-workflows/', '');
    let result;
    if (operation === 'source/import') {
      const document = payload.filename.endsWith('.xlsx');
      workflow = {workflow_id: payload.workflow_id, source_kind: document ? 'converted_document' : 'uploaded_file', source_id: 'opaque-source-id',
        source_revision: 1, source_note_id: null, source_filename: payload.filename, source_sha256: 'c'.repeat(64),
        source_utf8_bytes: document ? 61 : 15, source_chars: document ? 58 : 12, source_bom: !document,
        ...(document ? {source_original_sha256: 'd'.repeat(64), source_original_bytes: 16,
          source_format: 'xlsx', source_converter: 'markitdown', source_converter_version: '0.1.9'} : {}),
        state: 'source_selected', version: 2, candidate_revision: 0, paused: false, source_authorized_at: null};
    } else if (operation === 'select') {
      workflow = {workflow_id: payload.workflow_id, source_note_id: payload.source_note_id,
        source_filename: 'source.md', source_sha256: 'a'.repeat(64), source_chars: 42,
        state: 'source_selected', version: 1, candidate_revision: 0, paused: false};
    } else if (operation === 'source-preview') {
      result = ['uploaded_file', 'converted_document'].includes(workflow.source_kind)
        ? {request_id: payload.request_id, summary: {workflow_id: workflow.workflow_id,
            expected_version: workflow.version, source_kind: workflow.source_kind, source_id: workflow.source_id,
            source_revision: workflow.source_revision, source_filename: workflow.source_filename,
            source_utf8_bytes: workflow.source_utf8_bytes, source_chars: workflow.source_chars,
            source_bom: workflow.source_bom, source_sha256: workflow.source_sha256, local_model: 'local-fixture',
            ...(workflow.source_kind === 'converted_document' ? {
              source_original_sha256: workflow.source_original_sha256,
              source_original_bytes: workflow.source_original_bytes, source_format: workflow.source_format,
              source_converter: workflow.source_converter, source_converter_version: workflow.source_converter_version} : {})},
          filename: workflow.source_filename,
          content: workflow.source_kind === 'converted_document' ? '## Tasks\n\n| Task | Status |' : '完整私有快照正文',
          content_chars: workflow.source_chars,
          content_utf8_bytes: workflow.source_utf8_bytes, source_bom: true, source_kind: workflow.source_kind,
          source_id: workflow.source_id, source_revision: workflow.source_revision, source_sha256: workflow.source_sha256,
          ...(workflow.source_kind === 'converted_document' ? {
            source_original_sha256: workflow.source_original_sha256,
            source_original_bytes: workflow.source_original_bytes, source_format: workflow.source_format,
            source_converter: workflow.source_converter, source_converter_version: workflow.source_converter_version} : {}),
          verified: true, retention_notice: '保留在本机私有目录'}
        : {request_id: payload.request_id, summary: {workflow_id: workflow.workflow_id,
            expected_version: workflow.version, source_note_id: workflow.source_note_id,
            source_sha256: workflow.source_sha256, local_model: 'local-fixture'}, filename: 'source.md', content_chars: 42};
      result.confirmation_token = 'source-token'; result.expires_at = new Date(Date.now() + 60000).toISOString();
    } else if (operation === 'authorize') {
      workflow = {...workflow, state: 'source_authorized', local_model: payload.local_model, version: workflow.version + 1};
    } else if (operation === 'candidate/read') {
      result = {workflow_id: workflow.workflow_id, candidate_revision: workflow.candidate_revision,
        filename, content, content_sha256: workflow.candidate_sha256, verified: true,
        request_id: payload.request_id, confirmation_token: 'candidate-token',
        expires_at: new Date(Date.now() + 60000).toISOString(), summary: {workflow_id: workflow.workflow_id,
          expected_version: workflow.version, candidate_revision: workflow.candidate_revision,
          candidate_sha256: workflow.candidate_sha256, filename}};
    } else if (operation === 'candidate/edit') {
      content = payload.content; filename = payload.filename;
      workflow = {...workflow, version: workflow.version + 2, candidate_revision: workflow.candidate_revision + 1,
        candidate_sha256: 'b'.repeat(64), state: 'candidate_ready', save_requested: false, action_id: null};
    } else if (operation === 'save-proposal') {
      workflow = {...workflow, version: workflow.version + 1, state: 'awaiting_save_approval', save_requested: true, action_id: null};
    } else if (operation === 'pause' || operation === 'continue') {
      workflow = {...workflow, version: workflow.version + 1, paused: operation === 'pause'};
    }
    result ||= {operation, request_id: payload.request_id, workflow: snapshot()};
    return {ok: true, status: 200, async json() {return {ok: true, result};}};
  }
});
vm.runInContext(source.slice(source.indexOf('let workflowBusy = false;'), source.indexOf('let reminderDraft = null;')), ctx);

(async () => {
  ctx.renderNoteWorkflows([], [{note_id: 'source-id', filename: '<source>.md', content_chars: 42, verified: true}]);
  assert.equal(calls.length, 0, 'render/poll never starts a model or reads candidate bodies');
  get('workflow-source-note').value = 'source-id';
  await ctx.selectWorkflowSource({preventDefault() {}});
  assert.deepEqual(calls.map(item => item.path.split('/').at(-1)), ['select', 'source-preview']);
  assert.match(get('workflow-source-preview').textContent, /local-fixture/);
  assert.match(get('workflow-source-preview').textContent, /42 字符/);
  assert.equal(get('workflow-source-confirm').checked, false);
  await ctx.authorizeWorkflowSource();
  assert.equal(calls.length, 2, 'viewing source preview never grants model-read permission');
  get('workflow-source-confirm').checked = true;
  await ctx.authorizeWorkflowSource();
  const auth = JSON.parse(calls.at(-1).options.body);
  assert.deepEqual(Object.keys(auth).sort(), ['confirmed', 'confirmation_token', 'expected_version', 'local_model', 'request_id', 'source_sha256', 'workflow_id'].sort());
  assert.equal(auth.confirmed, true); assert.equal(auth.local_model, 'local-fixture');
  assert.equal(auth.confirmation_token, 'source-token');

  const rawUpload = Uint8Array.from([0xef, 0xbb, 0xbf, 0x23, 32, 76, 111, 99, 97, 108, 32, 102, 105, 108, 101]);
  get('workflow-source-file').files = [{name: 'picked.md', size: rawUpload.length,
    async arrayBuffer() {return rawUpload.buffer;}}];
  const beforeUpload = calls.length;
  await ctx.importWorkflowSource({preventDefault() {}});
  assert.deepEqual(calls.slice(beforeUpload).map(item => item.path.replace('/api/note-workflows/', '')), ['source/import', 'source-preview']);
  const upload = JSON.parse(calls[beforeUpload].options.body);
  assert.deepEqual(Object.keys(upload).sort(), ['workflow_id', 'request_id', 'filename', 'content_base64'].sort());
  assert.equal(upload.filename, 'picked.md');
  assert.equal(Buffer.from(upload.content_base64, 'base64').toString('hex'), Buffer.from(rawUpload).toString('hex'));
  assert.equal(workflow.state, 'source_selected', 'upload stages a private snapshot without authorizing model access');
  assert.match(get('workflow-source-preview').textContent, /原始字节 15/);
  assert.match(get('workflow-source-preview').textContent, /UTF-8 BOM/);
  assert.equal(get('workflow-source-content').textContent, '完整私有快照正文');
  assert.match(get('workflow-source-retention').textContent, /保留在本机私有目录/);
  assert.equal(get('workflow-source-confirm').checked, false);
  const beforeGrant = calls.length;
  await ctx.authorizeWorkflowSource();
  assert.equal(calls.length, beforeGrant, 'upload/preview alone cannot authorize model reading');
  get('workflow-source-confirm').checked = true;
  await ctx.authorizeWorkflowSource();
  const uploadGrant = JSON.parse(calls.at(-1).options.body);
  assert.deepEqual(Object.keys(uploadGrant).sort(), ['workflow_id', 'expected_version', 'source_sha256', 'local_model',
    'request_id', 'confirmed', 'confirmation_token', 'source_kind', 'source_id', 'source_revision',
    'source_filename', 'source_utf8_bytes', 'source_bom'].sort());
  assert.equal(uploadGrant.source_kind, 'uploaded_file');
  assert.equal(uploadGrant.source_id, 'opaque-source-id');
  assert.equal(uploadGrant.source_revision, 1);
  assert.equal(uploadGrant.confirmed, true);
  assert.equal(get('workflow-source-content').textContent, '', 'confirmed source body is cleared from the preview');

  const rawDocument = Uint8Array.from(Buffer.from('FAKE-XLSX-BINARY'));
  get('workflow-source-file').files = [{name: 'tasks.xlsx', size: rawDocument.length,
    async arrayBuffer() {return rawDocument.buffer;}}];
  const beforeDocument = calls.length;
  await ctx.importWorkflowSource({preventDefault() {}});
  assert.deepEqual(calls.slice(beforeDocument).map(item => item.path.replace('/api/note-workflows/', '')),
    ['source/import', 'source-preview']);
  assert.ok(timeoutDelays.includes(60000), 'document conversion import receives the bounded 60 second client timeout');
  assert.match(get('workflow-source-preview').textContent, /原始格式 XLSX/);
  assert.match(get('workflow-source-preview').textContent, /markitdown 0\.1\.9/);
  assert.equal(get('workflow-source-content').textContent, '## Tasks\n\n| Task | Status |');
  get('workflow-source-confirm').checked = true;
  await ctx.authorizeWorkflowSource();
  const documentGrant = JSON.parse(calls.at(-1).options.body);
  assert.equal(documentGrant.source_kind, 'converted_document');
  assert.equal(documentGrant.source_original_sha256, 'd'.repeat(64));
  assert.equal(documentGrant.source_original_bytes, 16);
  assert.equal(documentGrant.source_format, 'xlsx');
  assert.equal(documentGrant.source_converter, 'markitdown');
  assert.equal(documentGrant.source_converter_version, '0.1.9');

  workflow = {...workflow, version: 5, state: 'candidate_ready', candidate_revision: 1, candidate_sha256: 'a'.repeat(64)};
  await ctx.readWorkflowCandidate(snapshot());
  assert.equal(get('workflow-candidate-content').value, content, 'full candidate is literal editable text');
  assert.equal(get('workflow-save-confirm').checked, false);
  const beforeSave = calls.length;
  await ctx.requestWorkflowSave();
  assert.equal(calls.length, beforeSave, 'candidate read does not approve saving');
  get('workflow-candidate-content').value = '用户修改后的摘要';
  get('workflow-candidate-filename').value = 'edited.md';
  get('workflow-save-confirm').checked = true;
  await ctx.requestWorkflowSave();
  assert.equal(calls.length, beforeSave, 'changed DOM values cannot reuse a preview even without an input event');
  get('workflow-candidate-content').handlers.input();
  get('workflow-save-confirm').checked = true;
  await ctx.requestWorkflowSave();
  assert.equal(calls.length, beforeSave, 'editing invalidates the prior candidate preview');
  await ctx.editWorkflowCandidate();
  assert.equal(calls.at(-2).path, '/api/note-workflows/candidate/edit');
  assert.equal(calls.at(-1).path, '/api/note-workflows/candidate/read', 'new candidate revision must be independently read again');
  assert.equal(get('workflow-candidate-content').value, '用户修改后的摘要');
  assert.equal(get('workflow-candidate-filename').value, 'edited.md');
  get('workflow-save-confirm').checked = true;
  await ctx.requestWorkflowSave();
  const save = JSON.parse(calls.at(-1).options.body);
  assert.equal(calls.at(-1).path, '/api/note-workflows/save-proposal');
  assert.equal(save.candidate_revision, 2);
  assert.equal('content' in save, false, 'save queue contains metadata bindings, never body');
  assert.equal('filename' in save, false, 'filename is taken from the verified candidate revision');
  assert.equal(save.confirmation_token, 'candidate-token');
  assert.equal(workflow.action_id, null, 'HTTP does not invent an action ID');
  assert.match(get('workflow-feedback').textContent, /save-proposal.*awaiting_save_approval.*版本 8/);
  assert.equal(calls.some(item => item.path === '/api/actions/decision'), false, 'workflow UI never auto-approves an action');
  workflow = {...workflow, version: 9, state: 'saved_verified', save_requested: false,
    saved_note_id: 'c4ee096b-3b76-4330-8361-c390f2a18865'};
  ctx.renderNoteWorkflows([snapshot()], []);
  assert.match(get('workflow-feedback').textContent, /历史回执.*awaiting_save_approval.*版本 8.*当前流程 新笔记已写入并验证.*版本 9.*c4ee096b-3b76-4330-8361-c390f2a18865/);

  failNext = true;
  const pause = {workflow_id: workflow.workflow_id, expected_version: workflow.version,
    request_id: '12345678-1234-4234-8234-999999999999'};
  await ctx.workflowRequest('pause', pause);
  const unknown = calls.at(-1);
  assert.match(get('workflow-feedback').textContent, /结果未知/);
  await ctx.workflowRequest('continue', {...pause, request_id: 'different'});
  assert.equal(calls.at(-1), unknown, 'unknown result blocks fresh mutation IDs');
  await get('workflow-retry').handlers.click();
  assert.equal(calls.at(-1).options.body, unknown.options.body, 'retry retains exact request ID and CAS fields');
  assert.match(get('workflow-feedback').textContent, /持久回执/);
  failRefresh = true;
  await ctx.workflowRequest('continue', {...pause, request_id: 'fresh', expected_version: workflow.version});
  assert.match(get('workflow-feedback').textContent, /持久回执/);
  assert.match(get('workflow-feedback').textContent, /列表刷新失败/);
  assert.doesNotMatch(get('workflow-feedback').textContent, /结果未知/);
  failRefresh = false;

  holdNext = true;
  const pending = ctx.readWorkflowCandidate(snapshot());
  ctx.closeWorkflowCandidate(); release(); await pending;
  assert.equal(get('workflow-candidate-content').value, '', 'late response cannot reopen cleared private content');
  assert.equal(get('workflow-candidate-panel').hidden, true);
  await ctx.readWorkflowCandidate(snapshot());
  get('workflow-candidate-content').value = 'unsaved user edits';
  ctx.renderNoteWorkflows([{...workflow, version: workflow.version + 1, state: 'needs_attention', error_code: 'workflow_approval_lost'}], []);
  assert.equal(get('workflow-candidate-content').value, 'unsaved user edits', 'polling must not erase edits');
  assert.equal(get('workflow-save-proposal').disabled, true, 'changed server version invalidates save preview');
  const row = get('workflow-list').children[0];
  assert.ok(row.children.some(node => node.textContent?.includes('审批参数已丢失')));
  assert.ok(row.children.some(node => node.textContent === '继续'), 'lost approval can return to explicit review without editing the candidate');
  workflow = {...workflow, state: 'needs_attention', error_code: 'workflow_save_uncertain'};
  await ctx.readWorkflowCandidate(snapshot());
  assert.equal(get('workflow-candidate-content').readOnly, true);
  assert.equal(get('workflow-candidate-edit').disabled, true);
  assert.equal(get('workflow-save-proposal').disabled, true, 'uncertain effect cannot be retried through candidate editing');
  assert.equal(source.includes('innerHTML'), false);
  assert.equal(source.includes('localStorage'), false);
  assert.equal(source.includes('sessionStorage'), false);
  console.log('Workflow UI: explicit source grant, full candidate/edit revision, async save queue, no auto-approval, exact retry, refresh isolation, stale/late content passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
