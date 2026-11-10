const token = document.querySelector('meta[name="control-token"]').content;
let snapshot = null;
let goalFilter = 'all';
let toastTimer = null;
const operationResults = [];
const unresolvedActionDecisions = new Map();
const actionDecisionsInFlight = new Set();
let pendingActionDecision = null;
let pendingStop = null;
let conversationSessionId = null;
let conversationActiveRequestId = null;
let conversationBusy = false;
let pendingChatGoalDraft = null;
let clipboardPending = null;
let clipboardExpiryTimer = null;
let memoryInspections = [];
let currentMemoryInspection = null;
let pendingMemoryChange = null;
let observationScopeDirty = false;
let observationScopeLoadedVersion = null;
let conversationProfileLoaded = null;
let conversationProfileDirty = false;

const $ = (id) => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value ?? '—'; };
const statusLabel = (value) => ({
  running: '运行中', monitoring: '监测中', idle: '空闲', resting: '整理记忆',
  paused: '已暂停', stopped: '已停止', faulted: '故障', healthy: '健康',
  unhealthy: '不健康', restart_failed: '恢复失败', restart_started: '恢复中',
  not_configured: '未配置', unknown: '未知', stale: '陈旧',
  offline: '离线', starting: '启动中', pending: '待处理', in_progress: '进行中',
  waiting: '等待中', awaiting_confirmation: '等待确认', completed: '已完成',
  cancelled: '已取消', failed: '失败', budget_exhausted: '预算耗尽'
}[value] || value || '未启动');

function showToast(message, error = false) {
  const toast = $('toast');
  toast.textContent = message;
  toast.className = error ? 'show error' : 'show';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.className = ''; }, 3200);
}

function clearClipboardPreview(message = '', preserveInput = false) {
  clipboardPending = null;
  clearTimeout(clipboardExpiryTimer);
  $('clipboard-preview-text').textContent = '';
  $('clipboard-preview-meta').textContent = '';
  $('clipboard-preview-panel').hidden = true;
  $('clipboard-non-sensitive').checked = false;
  $('clipboard-confirm').disabled = true;
  if (!preserveInput) $('clipboard-input').value = '';
  if (message) $('clipboard-feedback').textContent = message;
}

async function clipboardPost(path, body) {
  const response = await fetch(path, { method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
    body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok || !data.ok) throw new Error(data?.error?.code || 'clipboard_unavailable');
  return data.result;
}

$('clipboard-proposal-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const textValue = $('clipboard-input').value;
  let goalId = $('clipboard-goal-id').value.trim();
  clearClipboardPreview('', true);
  try {
    if (!goalId) {
      goalId = `clipboard-action-${crypto.randomUUID()}`;
      const preparedGoal = await clipboardPost('/api/clipboard/goal', {
        request_id: crypto.randomUUID(), goal_id: goalId });
      if (preparedGoal.status !== 'paused' || preparedGoal.max_tool_calls !== 1) {
        throw new Error('clipboard_binding_stale');
      }
      $('clipboard-goal-id').value = goalId;
    }
    const preview = await clipboardPost('/api/clipboard/proposal', {
      request_id: crypto.randomUUID(), operation: 'clipboard_set_text', goal_id: goalId, text: textValue });
    clipboardPending = preview;
    $('clipboard-preview-text').textContent = preview.text;
    $('clipboard-preview-meta').textContent = `字符 ${preview.content_chars} · UTF-8 字节 ${preview.content_utf8_bytes} · SHA-256 ${preview.content_sha256} · 编码 ${preview.encoding}`;
    $('clipboard-preview-panel').hidden = false;
    $('clipboard-confirm').disabled = false;
    $('clipboard-feedback').textContent = '请逐字核对正文，再勾选非敏感确认。';
    const delay = Math.max(0, Date.parse(preview.expires_at) - Date.now());
    clipboardExpiryTimer = setTimeout(() => clearClipboardPreview('预览已过期，正文已清空。'), delay);
  } catch (_) {
    clearClipboardPreview('无法创建剪贴板预览；请检查 host 状态后重试。');
  }
});

$('clipboard-input').addEventListener('input', () => clearClipboardPreview('', true));
$('clipboard-goal-id').addEventListener('input', () => clearClipboardPreview('', true));
$('clipboard-non-sensitive').addEventListener('change', () => {
  $('clipboard-confirm').disabled = !clipboardPending || !$('clipboard-non-sensitive').checked;
});
$('clipboard-close').addEventListener('click', () => clearClipboardPreview('预览已关闭并清空。'));
$('clipboard-confirm').addEventListener('click', async () => {
  const pending = clipboardPending;
  if (!pending || !$('clipboard-non-sensitive').checked) return;
  $('clipboard-confirm').disabled = true;
  try {
    const result = await clipboardPost('/api/clipboard/confirm', {
      request_id: pending.request_id, action_id: pending.action_id, goal_id: pending.goal_id,
      operation: pending.operation, content_sha256: pending.content_sha256,
      content_chars: pending.content_chars, content_utf8_bytes: pending.content_utf8_bytes,
      confirmed: true, non_sensitive_attested: true });
    clearClipboardPreview();
    $('clipboard-status').textContent = result.status;
    $('clipboard-feedback').textContent = `写入状态：${result.status} · ${result.error_code || '无错误'}`;
  } catch (_) {
    clearClipboardPreview('确认未完成；正文已清空，请重新提交并逐字核对。');
  }
});
window.addEventListener('pagehide', () => clearClipboardPreview());
if (document.querySelector('meta[name="clipboard-available"]').content === 'true') {
  $('clipboard-status').textContent = 'host 已注入';
  $('clipboard-note').textContent = '专用 host capability 已连接；每次写入仍须逐字预览并单独确认。';
}

function fmtTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleTimeString('zh-CN', { hour12: false });
}

function fmtDateTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('zh-CN', { hour12: false });
}

function activeLease(lease) {
  return Boolean(lease?.owner && Number(lease.expires_at || 0) * 1000 > Date.now());
}

function el(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function renderWorkers(data) {
  const lifecycle = data.lifecycle || {};
  const workers = [
    ['SENSOR', '前台监督器', lifecycle.supervisor?.run, '只读 UIA 变化检测', '#41d9ff'],
    ['QUEUE', '目标调度器', lifecycle.scheduler?.run, '优先级与单周期派发', '#9b87ff'],
    ['REST', '空闲反思', data.reflection?.run, '事件证据与内生目标', '#52e6a7'],
    ['HEALTH', '模型守护器', lifecycle.model_health, '健康探测与有界恢复', '#f4bd5b']
  ];
  const grid = $('worker-grid');
  grid.replaceChildren();
  workers.forEach(([code, name, state, description, accent]) => {
    const card = el('article', 'panel worker-card');
    card.style.setProperty('--accent', accent);
    const top = el('div', 'worker-top');
    top.append(el('span', 'worker-code', code));
    const dot = el('i', `worker-dot ${['running','monitoring','idle','resting','healthy'].includes(state?.status) ? 'live' : ''}`);
    top.append(dot);
    card.append(top, el('h3', '', name), el('p', '', description));
    const reason = state?.reason ? ` · ${state.reason}` : '';
    card.append(el('div', 'worker-foot', `${statusLabel(state?.status)}${reason}`));
    grid.append(card);
  });
}

function goalVisible(goal) {
  if (goalFilter === 'all') return true;
  if (goalFilter === 'active') return ['pending','in_progress','waiting'].includes(goal.status);
  return ['paused','failed','awaiting_confirmation','budget_exhausted'].includes(goal.status);
}

function actionButton(label, action, goal, danger = false) {
  const button = el('button', danger ? 'danger' : '', label);
  button.addEventListener('click', async () => {
    const needsConfirmation = ['goal_resume', 'goal_cancel', 'goal_wake'].includes(action);
    if (needsConfirmation) {
      const verb = {goal_resume: 'RESUME', goal_cancel: 'CANCEL', goal_wake: 'WAKE'}[action];
      const expected = `${verb} goal ${goal.goal_id}`;
      const answer = window.prompt(`请输入以下确认文本：\n${expected}`);
      if (answer !== expected) {
        recordOperation({ action, target_id: goal.goal_id, status: 'not_submitted',
          error: answer === null ? 'confirmation_cancelled' : 'confirmation_mismatch' });
        return;
      }
    }
    await sendGoalAction({ action, goal_id: goal.goal_id,
      expected_version: goal.version, expected_status: goal.status,
      ...(needsConfirmation ? { confirmation: `${{goal_resume: 'RESUME', goal_cancel: 'CANCEL', goal_wake: 'WAKE'}[action]} goal ${goal.goal_id}` } : {}) });
  });
  return button;
}

function renderGoals(goals) {
  const list = $('goal-list');
  list.replaceChildren();
  const visible = goals.filter(goalVisible);
  if (!visible.length) { list.append(el('p', 'empty', '当前筛选条件下没有目标')); return; }
  visible.forEach((goal) => {
    const item = el('article', 'goal-item');
    const bar = el('i');
    bar.style.background = goal.kind === 'commitment' ? 'var(--violet)' : goal.kind === 'system_maintenance' ? 'var(--green)' : 'var(--cyan)';
    const copy = el('div');
    copy.append(el('h4', '', goal.goal_id));
    const meta = el('div', 'goal-meta');
    meta.append(el('span', '', statusLabel(goal.status)), el('span', '', `P${goal.priority}`),
      el('span', '', `${goal.cycles_used}/${goal.max_cycles} cycles`),
      el('span', '', `${goal.tool_calls_used}/${goal.max_tool_calls} tools`),
      el('span', '', `期限 ${goal.deadline_at ? fmtTime(goal.deadline_at) : '无'}`), el('span', '', goal.kind));
    copy.append(meta);
    const actions = el('div', 'goal-actions');
    if (['pending','in_progress','waiting','awaiting_confirmation'].includes(goal.status)) actions.append(actionButton('暂停', 'goal_pause', goal));
    if (['paused','failed'].includes(goal.status)) actions.append(actionButton('恢复', 'goal_resume', goal));
    if (goal.status === 'waiting' && goal.wake_at && Date.parse(goal.wake_at) <= Date.now()) actions.append(actionButton('到期唤醒', 'goal_wake', goal));
    if (!['completed','cancelled','budget_exhausted'].includes(goal.status)) actions.append(actionButton('取消', 'goal_cancel', goal, true));
    const selectContinuity = el('button', 'secondary', '选择此目标 ID');
    selectContinuity.type = 'button';
    selectContinuity.dataset.continuityGoal = goal.goal_id;
    actions.append(selectContinuity);
    item.append(bar, copy, actions);
    list.append(item);
  });
}

function renderGoalAdvancement(data) {
  const view = data?.goal_advancement || {};
  const stateLabels = {ready: 'READY', waiting: 'WAITING', blocked: 'BLOCKED',
    paused: 'PAUSED', stopped: 'STOPPED', offline: 'OFFLINE', idle: 'IDLE'};
  const reasonLabels = {
    runnable_goal_available: '存在可推进目标', waiting_for_wake_time: '正在等待到期唤醒',
    confirmation_required: '需要人工确认', goals_paused: '目标已暂停', goals_failed: '目标失败待处理',
    no_runnable_goals: '没有可运行目标', lifecycle_stopped: '统一生命周期已停止',
    lifecycle_paused: '统一生命周期已暂停', lifecycle_lease_inactive: '统一生命周期租约已失效',
    scheduler_stopped: '调度器已停止', scheduler_paused: '调度器已暂停',
    scheduler_lease_inactive: '调度器租约已失效',
    automatic_dispatch_disabled: '仅处理人工确认操作，自动目标调度已关闭'};
  const badge = $('goal-advancement-state');
  badge.textContent = stateLabels[view.state] || 'UNKNOWN';
  badge.className = `state-badge ${view.state === 'ready' ? '' : 'offline'}`;
  const scopeLabel = view.dispatch_scope === 'zero_tool_only' ? '仅零工具认知目标'
    : view.dispatch_scope === 'manual_actions_only' ? '仅人工确认操作'
    : view.dispatch_scope === 'all_goals' ? '全部合格目标' : '范围未知';
  $('goal-advancement-summary').textContent = `${reasonLabels[view.reason] || '推进状态未知'} · 可运行 ${view.runnable_count ?? 0} / 活动目标 ${view.active_goal_count ?? 0} · 生命周期 ${view.lifecycle_active ? '在线' : '离线'} · 调度器 ${view.scheduler_active ? '在线' : '离线'} · 调度范围 ${scopeLabel}`;
  const focus = view.focus_goal;
  $('goal-advancement-focus').textContent = focus
    ? `${focus.goal_id} · ${statusLabel(focus.status)} · P${focus.priority} · ${focus.readiness}`
    : '无';
  $('goal-advancement-budget').textContent = focus
    ? `周期 ${focus.cycles?.remaining ?? '—'}/${focus.cycles?.limit ?? '—'} 剩余 · 工具 ${focus.tool_calls?.remaining ?? '—'}/${focus.tool_calls?.limit ?? '—'} 剩余`
    : '无活动目标';
  const counts = view.blocked_counts || {};
  $('goal-advancement-blocked').textContent = `待确认 ${counts.requires_confirmation ?? 0} · 等待 ${counts.waiting_until ?? 0} · 暂停 ${counts.paused ?? 0} · 失败 ${counts.failed ?? 0} · 截止失效 ${counts.deadline_expired ?? 0} · 预算耗尽 ${counts.budget_exhausted ?? 0}`;
  $('goal-advancement-wake').textContent = view.next_wake_at ? fmtDateTime(view.next_wake_at) : '无';
  $('goal-advancement-boundaries').textContent = '优先级排序；周期/工具预算生效；工具预算不等于权限；动作仍需确认；等待未到期不可运行；暂停/停止阻断派发。';
}

function renderGoalContinuity(value) {
  const fields = ['status', 'last_completed', 'pending', 'blocker', 'next_required_action', 'updated_at'];
  const ids = ['continuity-status', 'continuity-last-completed', 'continuity-pending',
    'continuity-blocker', 'continuity-next-action', 'continuity-updated-at'];
  fields.forEach((field, index) => {
    const item = value && typeof value[field] === 'string' ? value[field] : 'unknown';
    $(ids[index]).textContent = item;
  });
  $('continuity-unknown').textContent = Array.isArray(value?.unknown)
    ? value.unknown.filter(item => typeof item === 'string').join('、') || '无' : 'unknown';
  const evidence = Array.isArray(value?.evidence) ? value.evidence.slice(0, 12) : [];
  $('continuity-evidence').textContent = evidence.map(item =>
    item && typeof item.record_id === 'string' ? `${item.source || 'evidence'} · ${item.record_id}` : 'unknown'
  ).join('\n') || '无';
  $('goal-continuity-result').hidden = false;
}

$('goal-list').addEventListener('click', (event) => {
  const button = event.target.closest('[data-continuity-goal]');
  if (!button) return;
  $('goal-continuity-id').value = button.dataset.continuityGoal;
  $('goal-continuity-id').focus();
});

$('goal-continuity-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const goalId = $('goal-continuity-id').value;
  $('goal-continuity-result').hidden = true;
  $('goal-continuity-feedback').textContent = '正在读取只读进度…';
  try {
    const response = await fetch('/api/goal-continuity', {method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({goal_id: goalId})});
    const envelope = await response.json();
    if (!response.ok || envelope?.ok !== true || envelope.result?.goal_id !== goalId) throw new Error('unknown');
    renderGoalContinuity(envelope.result);
    $('goal-continuity-feedback').textContent = envelope.result.status === 'unknown'
      ? '该目标不存在、记录冲突或证据不足；当前进度标记为未知。' : '只读投影已更新。';
  } catch (_) {
    renderGoalContinuity(null);
    $('goal-continuity-feedback').textContent = '无法读取连续性投影；当前进度标记为未知。';
  }
});

const memoryErrorText = {
  memory_invalid_request: '请求字段无效。', memory_not_found: '记忆不存在或已不可读取。',
  memory_stale: '记忆已变化，请刷新后重新核对。',
  memory_confirmation_required: '需要明确人工确认。',
  memory_terminal_immutable: '该记忆已归档或被替代，不能继续修改。',
  memory_idempotency_conflict: '请求 ID 与现有变更冲突，请刷新并重新预览。',
  memory_content_unchanged: '纠正内容与当前内容相同。', memory_unavailable: '记忆服务暂不可用。'
};

function clearMemoryConfirmation() {
  pendingMemoryChange = null;
  $('memory-confirmation').hidden = true;
  $('memory-confirm-summary').textContent = '';
  $('memory-human-confirmed').checked = false;
  $('memory-commit').disabled = true;
}

function clearMemoryDetail() {
  currentMemoryInspection = null;
  $('memory-content').textContent = '';
  $('memory-new-content').value = '';
  $('memory-detail').hidden = true;
}

async function memoryPost(path, payload) {
  const response = await fetch(path, {method: 'POST', cache: 'no-store',
    headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
    body: JSON.stringify(payload)});
  const envelope = await response.json();
  if (!response.ok || envelope?.ok !== true) {
    const code = envelope?.error?.code;
    throw new Error(Object.hasOwn(memoryErrorText, code) ? code : 'memory_unavailable');
  }
  return envelope.result;
}

async function loadMemoryList(selectId = null) {
  clearMemoryConfirmation();
  clearMemoryDetail();
  $('memory-status').textContent = '读取中';
  $('memory-feedback').textContent = '';
  try {
    const rows = await memoryPost('/api/memory/list', {});
    if (!Array.isArray(rows) || rows.length > 50) throw new Error('memory_unavailable');
    memoryInspections = rows;
    const select = $('memory-select');
    select.replaceChildren();
    select.append(new Option(rows.length ? '选择一条记忆' : '没有记忆记录', ''));
    rows.forEach(row => {
      if (!row || typeof row.memory_id !== 'string' || typeof row.category !== 'string'
          || typeof row.status !== 'string') return;
      const option = new Option(`${row.category} · ${row.status} · ${row.memory_id}`, row.memory_id);
      select.append(option);
    });
    select.disabled = select.options.length <= 1;
    $('memory-inspect').disabled = select.disabled;
    if (selectId && memoryInspections.some(row => row.memory_id === selectId)) select.value = selectId;
    $('memory-status').textContent = '列表已加载';
    $('memory-feedback').textContent = `已显式读取 ${select.options.length - 1} 条记忆元数据；正文尚未读取。`;
  } catch (_) {
    $('memory-status').textContent = '不可用';
    $('memory-feedback').textContent = '无法读取记忆列表。';
  }
}

async function inspectSelectedMemory(memoryId = $('memory-select').value) {
  clearMemoryConfirmation();
  clearMemoryDetail();
  if (!memoryId) return;
  $('memory-feedback').textContent = '正在显式读取所选记忆正文…';
  try {
    const item = await memoryPost('/api/memory/inspect', {memory_id: memoryId});
    if (!item || item.memory_id !== memoryId || typeof item.content !== 'string'
        || typeof item.content_sha256 !== 'string' || !Number.isInteger(item.version)) throw new Error('memory_unavailable');
    currentMemoryInspection = item;
    $('memory-category').textContent = item.category;
    $('memory-record-status').textContent = item.status;
    $('memory-source').textContent = item.source_event_id;
    $('memory-confidence').textContent = String(item.confidence);
    $('memory-version-time').textContent = `${item.version} · ${item.updated_at}`;
    $('memory-hash').textContent = item.content_sha256;
    $('memory-content').textContent = item.content;
    $('memory-new-content').value = item.content;
    const mutable = item.status === 'active' || item.status === 'contested';
    $('memory-new-content').disabled = !mutable;
    $('memory-prepare-correction').disabled = !mutable;
    $('memory-prepare-archive').disabled = !mutable;
    $('memory-detail').hidden = false;
    $('memory-status').textContent = item.status;
    $('memory-feedback').textContent = item.human_authored ? '此版本已由人工纠正。' : '已读取；来源与历史会在变更后保留。';
  } catch (error) {
    $('memory-status').textContent = error.message === 'memory_not_found' ? '不可用' : '需刷新';
    $('memory-feedback').textContent = Object.hasOwn(memoryErrorText, error.message)
      ? memoryErrorText[error.message] : '无法读取记忆；请重新加载列表。';
  }
}

async function prepareMemoryChange(operation) {
  if (!currentMemoryInspection) return;
  clearMemoryConfirmation();
  const inspected = currentMemoryInspection;
  const payload = {request_id: crypto.randomUUID(), memory_id: inspected.memory_id,
    operation, expected_version: inspected.version, expected_updated_at: inspected.updated_at,
    original_content_sha256: inspected.content_sha256,
    new_content: operation === 'correct' ? $('memory-new-content').value : null};
  try {
    const prepared = await memoryPost('/api/memory/prepare', payload);
    if (prepared?.request_id !== payload.request_id || prepared?.summary?.request_id !== payload.request_id
        || typeof prepared?.confirmation_token !== 'string'
        || typeof prepared?.summary?.new_content_sha256 !== 'string') throw new Error('memory_unavailable');
    pendingMemoryChange = {...payload, human_confirmed: true, confirmation_token: prepared.confirmation_token};
    const summary = prepared.summary;
    $('memory-confirm-title').textContent = operation === 'correct' ? '确认纠正记忆' : '确认归档记忆';
    $('memory-confirm-summary').textContent = `${summary.operation} · ${summary.category} · ${summary.memory_id}\n原版本 ${summary.expected_version} · ${summary.original_content_sha256}\n新内容 SHA-256 ${summary.new_content_sha256} · ${summary.new_chars ?? '保留原内容'}\n确认截止 ${prepared.expires_at}`;
    $('memory-confirmation').hidden = false;
    $('memory-feedback').textContent = '确认预览已签名，尚未写入。';
  } catch (error) {
    $('memory-feedback').textContent = memoryErrorText[error.message] || '无法准备此变更；请刷新并重新核对。';
    if (error.message === 'memory_stale') await inspectSelectedMemory(inspected.memory_id);
  }
}

$('memory-load-list').addEventListener('click', () => loadMemoryList());
$('memory-inspect').addEventListener('click', () => inspectSelectedMemory());
$('memory-select').addEventListener('change', () => {
  clearMemoryConfirmation(); clearMemoryDetail();
});
$('memory-new-content').addEventListener('input', clearMemoryConfirmation);
$('memory-prepare-correction').addEventListener('click', () => prepareMemoryChange('correct'));
$('memory-prepare-archive').addEventListener('click', () => prepareMemoryChange('archive'));
$('memory-human-confirmed').addEventListener('change', () => {
  $('memory-commit').disabled = !pendingMemoryChange || !$('memory-human-confirmed').checked;
});
$('memory-cancel-confirmation').addEventListener('click', () => {
  clearMemoryConfirmation(); $('memory-feedback').textContent = '确认已取消，尚未写入。';
});
$('memory-commit').addEventListener('click', async () => {
  if (!pendingMemoryChange || !$('memory-human-confirmed').checked) return;
  const commit = pendingMemoryChange;
  $('memory-commit').disabled = true;
  try {
    const receipt = await memoryPost('/api/memory/commit', commit);
    clearMemoryConfirmation();
    $('memory-feedback').textContent = `${receipt.status === 'replayed' ? '已核对先前提交' : '已提交'}：${receipt.operation} · 版本 ${receipt.version}。正在重新读取。`;
    await loadMemoryList(receipt.memory_id);
    await inspectSelectedMemory(receipt.memory_id);
  } catch (error) {
    if (error.message === 'memory_stale') {
      const memoryId = currentMemoryInspection?.memory_id;
      clearMemoryConfirmation();
      await loadMemoryList(memoryId);
      if (memoryId) await inspectSelectedMemory(memoryId);
      $('memory-feedback').textContent = '记录已变化，已重新读取最新版本；请再次核对。';
    } else {
      $('memory-feedback').textContent = memoryErrorText[error.message] || '提交结果暂不可用；可用相同确认重试或重新读取。';
      $('memory-commit').disabled = !pendingMemoryChange || !$('memory-human-confirmed').checked;
    }
  }
});

const suggestionGoalDrafts = Object.freeze({
  GOAL_REVIEW: Object.freeze({ candidateType: 'goal', title: '复核一项目标建议',
    kind: 'exploration', priority: '60', maxCycles: '3', maxToolCalls: '0' }),
  MEMORY_REVIEW: Object.freeze({ candidateType: 'memory', title: '复核一条记忆建议',
    kind: 'system_maintenance', priority: '50', maxCycles: '2', maxToolCalls: '0' }),
  MEMORY_ORGANIZE: Object.freeze({ candidateType: 'memory', title: '整理一条记忆建议',
    kind: 'system_maintenance', priority: '45', maxCycles: '2', maxToolCalls: '0' }),
  SUPERVISOR_FOLLOW_UP: Object.freeze({ candidateType: 'supervisor', title: '复核一项跟进建议',
    kind: 'exploration', priority: '55', maxCycles: '3', maxToolCalls: '0' })
});

function populateSuggestionGoalDraft(candidateId, suggestionCode) {
  if (!Object.hasOwn(suggestionGoalDrafts, suggestionCode)) return false;
  const draft = suggestionGoalDrafts[suggestionCode];
  const validCandidateId = draft.candidateType === 'goal' ? /^goal-[0-9a-f]{24}$/.test(candidateId)
    : draft.candidateType === 'memory' ? /^mem-[0-9a-f]{24}$/.test(candidateId)
    : draft.candidateType === 'supervisor' ? /^[0-9a-f]{24}$/.test(candidateId) : false;
  if (!validCandidateId) return false;
  createFormRevision += 1;
  createFormEdited = true;
  clearCreatePreview();
  createForm.elements.namedItem('request_id').value = '';
  createForm.elements.namedItem('title').value = draft.title;
  createForm.elements.namedItem('goal_id').value = `suggestion-${candidateId}`;
  createForm.elements.namedItem('kind').value = draft.kind;
  createForm.elements.namedItem('priority').value = draft.priority;
  createForm.elements.namedItem('max_cycles').value = draft.maxCycles;
  createForm.elements.namedItem('max_tool_calls').value = draft.maxToolCalls;
  createForm.elements.namedItem('deadline_at').value = '';
  $('suggestion-draft-note').hidden = false;
  createForm.scrollIntoView({ behavior: 'smooth', block: 'start' });
  createForm.elements.namedItem('title').focus({ preventScroll: true });
  showToast('仅填入草案，仍需预览并确认');
  return true;
}

function renderSuggestionGovernance(data) {
  const queue = data?.suggestion_queue || {};
  $('suggestion-quiet-status').textContent = queue.error ? 'ERROR' : queue.quiet_active ? 'QUIET' : 'ACTIVE';
  $('suggestion-quiet-status').className = `state-badge ${queue.error || queue.quiet_active ? 'offline' : 'neutral'}`;
  $('suggestion-queue-summary').textContent = queue.error
    ? '建议控制状态无效；呈现已安全关闭。'
    : `${queue.quiet_active ? `静默至 ${fmtDateTime(queue.quiet_until)}` : '当前允许呈现'} · 有效队列 ${queue.queued_count ?? 0} · 本次呈现 ${queue.presented_count ?? 0} · 隐藏积压 ${queue.hidden_backlog_count ?? 0} · 暂缓 ${queue.snoozed_count ?? 0} · 已拒绝 ${queue.rejected_count ?? 0} · 已评价 ${queue.feedback_summary?.rated_count ?? 0}（有用 ${queue.feedback_summary?.useful_count ?? 0} / 没帮助 ${queue.feedback_summary?.not_useful_count ?? 0}） · 每次上限 ${queue.max_presented ?? 1}`;
  const versionValid = Number.isInteger(queue.settings_version);
  document.querySelectorAll('[data-suggestion-quiet-seconds]').forEach(button => {
    button.disabled = !versionValid;
  });
  $('suggestion-quiet-clear').disabled = !versionValid || !queue.quiet_active;
}

function renderCandidates(data) {
  renderSuggestionGovernance(data);
  const grid = $('candidate-grid');
  grid.replaceChildren();
  const queue = data?.suggestion_queue || {};
  const items = Array.isArray(queue.items) ? queue.items : [];
  if (queue.error) { grid.append(el('article', 'panel empty', '建议治理状态无效，已停止呈现。')); return; }
  if (queue.quiet_active) { grid.append(el('article', 'panel empty', '建议呈现处于静默；积压只计数，不会批量展示。')); return; }
  if (!items.length) { grid.append(el('article', 'panel empty', '目前没有可呈现的建议')); return; }
  items.forEach((candidate) => {
    const card = el('article', 'panel candidate-card');
    const badge = el('span', 'state-badge neutral', candidate.candidate_type === 'supervisor' ? '监督建议' : '反思候选');
    card.append(badge, el('h4', '', candidate.candidate_type || 'goal'),
      el('p', '', '候选正文按隐私策略隐藏；建议控制只影响呈现，不改变候选审核状态。'));
    card.append(el('div', 'candidate-meta', `置信度 ${candidate.confidence_bucket || '—'} · 候选版本 ${candidate.candidate_version ?? '—'}`));
    card.append(el('div', 'candidate-meta', `创建于 ${fmtTime(candidate.created_at)} · ID ${candidate.candidate_id || '未知'}`));
    const controls = el('div', 'suggestion-card-actions');
    [['useful','有用'], ['not_useful','没帮助']].forEach(([rating, label]) => {
      const button = el('button', 'secondary', candidate.feedback === rating ? `${label}（已记录）` : label);
      button.type = 'button';
      button.disabled = candidate.feedback === rating;
      button.addEventListener('click', () => sendSuggestionAction({action: 'suggestion_feedback',
        candidate_id: candidate.candidate_id, expected_candidate_version: candidate.candidate_version,
        rating}));
      controls.append(button);
    });
    [[3600,'暂缓 1 小时'], [86400,'暂缓 1 天'], [604800,'暂缓 7 天']].forEach(([seconds, label]) => {
      const button = el('button', 'secondary', label); button.type = 'button';
      button.addEventListener('click', () => sendSuggestionAction({action: 'suggestion_snooze',
        candidate_id: candidate.candidate_id, expected_candidate_version: candidate.candidate_version,
        duration_seconds: seconds}));
      controls.append(button);
    });
    const reject = el('button', 'secondary', '拒绝此建议'); reject.type = 'button';
    reject.addEventListener('click', () => sendSuggestionAction({action: 'suggestion_reject',
      candidate_id: candidate.candidate_id, expected_candidate_version: candidate.candidate_version}));
    controls.append(reject);
    const suggestion = el('div', 'suggestion-display');
    suggestion.hidden = true;
    const viewButton = el('button', 'secondary', '查看建议');
    viewButton.type = 'button';
    viewButton.addEventListener('click', async () => {
      viewButton.disabled = true;
      suggestion.hidden = false;
      suggestion.replaceChildren(el('p', 'candidate-meta', '正在读取只读建议…'));
      try {
        const response = await fetch('/api/candidates/suggestion', {
          method: 'POST', cache: 'no-store',
          headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
          body: JSON.stringify({ candidate_id: candidate.candidate_id })
        });
        const result = await response.json();
        const keys = ['candidate_id', 'candidate_type', 'suggestion_code', 'display_text',
          'created_at', 'confidence_bucket', 'actionable'];
        if (!response.ok || !result || Object.keys(result).length !== keys.length
            || keys.some(key => !Object.hasOwn(result, key))
            || result.candidate_id !== candidate.candidate_id
            || typeof result.display_text !== 'string' || result.actionable !== false) {
          throw new Error('unavailable');
        }
        if (!Object.hasOwn(suggestionGoalDrafts, result.suggestion_code)) throw new Error('unavailable');
        const draft = suggestionGoalDrafts[result.suggestion_code];
        if (draft.candidateType !== result.candidate_type) throw new Error('unavailable');
        const draftNote = el('p', 'candidate-meta');
        const draftButton = el('button', 'secondary', '生成目标草案');
        draftButton.type = 'button';
        draftButton.addEventListener('click', () => {
          if (populateSuggestionGoalDraft(result.candidate_id, result.suggestion_code)) {
            draftNote.textContent = '仅填入草案，仍需预览并确认';
          } else {
            draftButton.disabled = true;
            draftNote.textContent = '该建议不支持生成目标草案。';
          }
        });
        suggestion.replaceChildren(
          el('p', 'suggestion-text', result.display_text),
          el('span', 'state-badge neutral', '只读建议 · 不可操作'),
          draftButton,
          draftNote
        );
      } catch (_error) {
        suggestion.replaceChildren(el('p', 'candidate-meta', '暂时无法查看建议。'));
      } finally {
        viewButton.disabled = false;
      }
    });
    card.append(viewButton, controls, suggestion);
    grid.append(card);
  });
}

function renderEvents(events) {
  const stream = $('event-stream');
  stream.replaceChildren();
  if (!events.length) { stream.append(el('p', 'empty', '事件日志为空')); return; }
  events.forEach((event) => {
    const row = el('div', 'event-row');
    row.append(el('span', 'event-time', fmtTime(event.occurred_at)), el('i', 'event-node'),
      el('span', 'event-type', event.event_type));
    stream.append(row);
  });
}

function renderOperations() {
  const list = $('operation-list');
  list.replaceChildren();
  if (!operationResults.length) { list.append(el('p', 'empty', '尚无目标控制请求')); return; }
  operationResults.forEach(item => {
    const row = el('article', 'operation-row');
    const current = item.current_goal || (item.state ? {
      status: item.state.goal_status, version: item.state.version
    } : null);
    const isStop = item.action === 'autonomy_stop';
    const isActionDecision = item.action?.startsWith('action_approval_');
    const displayStatus = isActionDecision
      ? item.status === 'accepted' ? '审批已记录 · 执行状态另行显示'
        : item.status === 'denied' ? '拒绝已记录'
        : item.status === 'outcome_unknown' ? '审批结果未知'
        : item.status === 'failed' ? '审批提交失败' : '审批状态未知'
      : isStop && item.stop_verified ? '停止已由快照确认'
      : isStop && item.state === 'stop_requested' ? '停止已请求 / receipt 已持久化，等待快照确认'
      : item.found === false ? '未找到回执' : item.status || '未知';
    const lifecycle = item.current_lifecycle;
    const lifecycleLabel = lifecycle
      ? `当前 run ${lifecycle.run?.status ?? 'null'} (${lifecycle.run?.run_id ?? 'null'}) · control ${lifecycle.control?.command ?? 'null'} · lease ${lifecycle.lease?.owner_present ? (lifecycle.lease.active ? 'active' : 'expired') : 'released'}`
      : null;
    const supervisor = item.current_supervisor;
    const supervisorLabel = supervisor
      ? `当前观察器 ${supervisor.run?.status ?? 'null'} (${supervisor.run?.run_id ?? 'null'}) · control ${supervisor.control?.command ?? 'null'} · lease ${supervisor.lease?.owner_present ? (supervisor.lease.active ? 'active' : 'expired') : 'released'}`
      : null;
    const scope = item.current_scope;
    const scopeLabel = scope
      ? `当前观察范围 v${scope.version ?? 'unknown'} · 默认${scope.default_action === 'allow' ? '允许' : '拒绝'} · ${(scope.rules || []).length} 条规则`
      : null;
    const profile = item.current_profile;
    const profileLabel = profile
      ? `当前对话配置 v${profile.version ?? 'unknown'} · ${profile.configured ? '已配置' : '默认'} · ${profile.context_entry_count ?? 0} 条上下文`
      : null;
    const suggestionQueue = item.current_suggestion_queue;
    const suggestionLabel = suggestionQueue
      ? `当前建议队列 ${suggestionQueue.quiet_active ? '静默' : '活动'} · 可呈现 ${suggestionQueue.presented_count ?? 0} · 积压 ${suggestionQueue.hidden_backlog_count ?? 0}`
      : null;
    const lookupAction = item.receiptNamespace === 'lifecycle' ? 'autonomy_receipt_lookup'
      : item.receiptNamespace === 'supervisor' ? 'supervisor_receipt_lookup'
      : item.receiptNamespace === 'observation_scope' ? 'observation_scope_receipt_lookup'
      : item.receiptNamespace === 'conversation_profile' ? 'conversation_profile_receipt_lookup'
      : item.receiptNamespace === 'suggestion' ? 'suggestion_receipt_lookup'
      : 'goal_receipt_lookup';
    row.append(el('strong', '', `${item.action || lookupAction} · ${displayStatus}`),
      el('span', '', `目标 ${item.target_id ?? 'null'}${item.action_id ? ` · 动作 ${item.action_id}` : ''} · request ${item.request_id || '—'}`),
      el('span', '', isActionDecision
        ? `决定 ${item.decision === 'approve' ? '批准' : item.decision === 'deny' ? '拒绝' : '未知'} · event_id ${item.event_id ?? 'null'} · receipt ${item.receipt_id ?? 'null'}`
        : `结果 ${item.result ?? item.state ?? 'null'} · receipt status ${item.receipt_status ?? item.status ?? 'null'} · event_id ${item.event_id ?? 'null'} · receipt ${item.receipt_id ?? 'null'}`),
      el('span', '', suggestionLabel || profileLabel || scopeLabel || supervisorLabel || lifecycleLabel || `当前目标 ${current ? `${current.status || 'unknown'} · v${current.version ?? 'unknown'}` : 'null / unknown'}`),
      el('span', 'operation-error', item.error_detail || item.error || ''),
      el('span', '', item.stop_detail || ''));
    if (item.retryPayload) {
      const retry = el('button', 'secondary', '使用相同 request ID 重试');
      retry.type = 'button';
      retry.disabled = actionDecisionsInFlight.has(item.action_id);
      retry.addEventListener('click', async () => {
        const actionId = item.retryPayload.action_id;
        if (actionDecisionsInFlight.has(actionId)) return;
        actionDecisionsInFlight.add(actionId);
        retry.disabled = true;
        try {
          await submitActionApprovalDecision(item.retryPayload);
        } finally {
          actionDecisionsInFlight.delete(actionId);
          refreshActionApprovalControls();
        }
      });
      row.append(retry);
    }
    if (!item.action?.startsWith('action_approval_') && item.request_id
        && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(item.request_id)) {
      const check = el('button', 'secondary', '核对持久回执');
      check.type = 'button';
      check.addEventListener('click', () => {
        if (item.receiptNamespace === 'suggestion' || item.action?.startsWith('suggestion_')) {
          $('suggestion-receipt-id').value = item.request_id;
          lookupSuggestionReceipt(item.request_id);
        } else if (item.receiptNamespace === 'conversation_profile' || item.action?.startsWith('conversation_profile_')) {
          $('conversation-profile-receipt-id').value = item.request_id;
          lookupConversationProfileReceipt(item.request_id);
        } else if (item.receiptNamespace === 'observation_scope' || item.action?.startsWith('observation_scope_')) {
          $('observation-scope-receipt-id').value = item.request_id;
          lookupObservationScopeReceipt(item.request_id);
        } else if (item.receiptNamespace === 'lifecycle' || item.action?.startsWith('autonomy_')) {
          $('lifecycle-receipt-request-id').value = item.request_id;
          lookupLifecycleReceipt(item.request_id);
        } else if (item.receiptNamespace === 'supervisor' || item.action?.startsWith('supervisor_')) {
          $('supervisor-receipt-request-id').value = item.request_id;
          lookupSupervisorReceipt(item.request_id);
        } else {
          $('receipt-request-id').value = item.request_id;
          lookupGoalReceipt(item.request_id);
        }
      });
      row.append(check);
    }
    list.append(row);
  });
}

function recordOperation(item) {
  operationResults.unshift({ at: new Date().toISOString(), ...item });
  if (operationResults.length > 20) operationResults.length = 20;
  renderOperations();
}

function clearActionRetry(requestId) {
  operationResults.forEach(item => {
    if (item.request_id === requestId && item.retryPayload) delete item.retryPayload;
  });
}

function refreshActionApprovalControls() {
  renderOperations();
  if (snapshot) renderActionApprovals(snapshot.pending_action_approvals);
}

function statRow(label, value) {
  const row = el('div', 'stats-row');
  row.append(el('span', '', label), el('strong', '', value === null || value === undefined ? '未知' : String(value)));
  return row;
}

function renderDiagnostics(data) {
  const alerts = $('alert-list');
  alerts.replaceChildren();
  if (!(data.alerts || []).length) alerts.append(el('article', 'panel empty', '当前没有派生告警'));
  (data.alerts || []).forEach(alert => {
    const row = el('article', `panel alert-row ${alert.severity || 'info'}`);
    const labels = { lifecycle_fault: '生命周期故障', worker_fault: '工作线程故障',
      stale_heartbeat: '心跳过期', lease_near_expiry: '租约即将到期',
      pending_action_review: '待人工动作复核', pending_candidate_review: '候选待审核',
      stop_incomplete: '停止尚未完成', model_health_fault: '模型健康故障' };
    row.append(el('strong', '', labels[alert.code] || alert.code),
      el('span', '', alert.count === undefined ? (alert.components || []).join(', ') : `数量：${alert.count}`));
    alerts.append(row);
  });

  const domain = $('domain-stats'); domain.replaceChildren();
  const memory = data.memory || {};
  domain.append(statRow('记忆总数', memory.total),
    statRow('记忆分类', Object.entries(memory.by_category || {}).map(([k,v]) => `${k} ${v}`).join(' · ') || '0'),
    statRow('记忆状态', Object.entries(memory.by_status || {}).map(([k,v]) => `${k} ${v}`).join(' · ') || '0'),
    statRow('置信度均值 / 范围', memory.confidence?.average == null ? '未知' : `${Number(memory.confidence.average).toFixed(2)} / ${memory.confidence.minimum}–${memory.confidence.maximum}`),
    statRow('反思运行', data.reflection?.run?.status),
    statRow('反思待处理事件', data.reflection?.cursor?.pending_count),
    statRow('反思候选', data.reflection?.candidate_count),
    statRow('技能数量 / 版本', `${data.skills?.skill_count ?? '未知'} / ${data.skills?.version_count ?? '未知'}`),
    statRow('技能版本状态', Object.entries(data.skills?.by_status || {}).map(([k,v]) => `${k} ${v}`).join(' · ') || '0'));

  const storage = $('storage-stats'); storage.replaceChildren();
  storage.append(statRow('数据库大小', `${((data.storage?.database_bytes || 0) / 1024).toFixed(1)} KiB`),
    statRow('事件总数 / 最新序号', `${data.storage?.event_count ?? '未知'} / ${data.storage?.latest_sequence ?? '未知'}`),
    statRow('最新事件时间', data.storage?.latest_event_at || '未知'),
    statRow('目标队列 eligible / blocked', `${data.lifecycle?.scheduler?.eligible ?? '未知'} / ${data.lifecycle?.scheduler?.blocked ?? '未知'}`),
    statRow('待派发目标', data.lifecycle?.scheduler?.queued),
    statRow('调度器最近派发', data.lifecycle?.scheduler?.checkpoint?.last_dispatch
      ? `${data.lifecycle.scheduler.checkpoint.last_dispatch.status || '未知'} · ${data.lifecycle.scheduler.checkpoint.last_dispatch.cycles_used ?? '未知'} 周期 · ${data.lifecycle.scheduler.checkpoint.last_dispatch.tool_calls_used ?? '未知'} 次工具调用`
      : '未知'),
    statRow('监督器待审核候选', data.supervisor_candidate_count),
    statRow('待人工动作复核', data.metrics?.pending_action_reviews),
    statRow('重启策略', `${data.model?.restart_policy?.enabled ? '启用' : '关闭'} · 每日上限 ${data.model?.restart_policy?.daily_limit ?? '未知'} · 冷却 ${data.model?.restart_policy?.cooldown_seconds ?? '未知'} 秒`));
  storage.append(statRow('健康检查 / 故障阈值', `${data.model?.restart_policy?.health_timeout_seconds ?? '未知'} 秒 / ${data.model?.restart_policy?.failure_threshold ?? '未知'}`),
    statRow('配置策略', `云模型 ${data.configuration?.cloud_enabled ? '开' : '关'} · 反思 ${data.configuration?.reflection_enabled ? '开' : '关'} · 内部只读目标 ${data.configuration?.readonly_internal_goals_enabled ? '开' : '关'}`));

  const leases = $('lease-details'); leases.replaceChildren();
  const components = [
    ['生命周期', data.lifecycle?.lease, data.lifecycle?.run, data.lifecycle?.control],
    ['监督器', data.lifecycle?.supervisor?.lease, data.lifecycle?.supervisor?.run, data.lifecycle?.supervisor?.control],
    ['调度器', data.lifecycle?.scheduler?.lease, data.lifecycle?.scheduler?.run, data.lifecycle?.scheduler?.control],
    ['反思', data.reflection?.lease, data.reflection?.run, null]
  ];
  components.forEach(([name, lease, run, control]) => {
    leases.append(statRow(`${name} · 状态 / 控制`, `${run?.status || '未知'} / ${control?.command || '未知'}`),
      statRow(`${name} · owner / 心跳 / 到期`, `${lease?.owner || '无'} / ${lease?.heartbeat_at || '未知'} / ${lease?.expires_at == null ? '未知' : new Date(lease.expires_at * 1000).toLocaleString('zh-CN')}`));
  });
}

function budgetText(target) {
  if (!target) return '无';
  return `${target.goal_id} · ${statusLabel(target.status)} · 周期 ${target.cycles_used}/${target.cycles_budget}（余 ${target.cycles_remaining}） · 工具 ${target.tool_calls_used}/${target.tool_calls_budget}（余 ${target.tool_calls_remaining}）`;
}

function renderRuntimeHealth(data) {
  const health = data.runtime_health || {};
  const summary = $('runtime-health-summary');
  summary.replaceChildren();
  const error = health.last_error;
  const errorText = error
    ? `${error.component} · ${error.error_type} · ${fmtDateTime(error.occurred_at)}` : '没有可用的持久错误记录';
  const lastDispatch = health.last_dispatch;
  const dispatchText = lastDispatch
    ? `${lastDispatch.status || '未知'} · ${lastDispatch.goal_id || '目标未知'} · ${fmtDateTime(lastDispatch.completed_at)}`
    : '暂无派发记录';
  summary.append(
    statRow('快照生成时间', fmtDateTime(health.snapshot_at || data.generated_at)),
    statRow('持久数据更新时间', health.data_updated_at ? `${fmtDateTime(health.data_updated_at)} · 事件 #${health.latest_event_sequence ?? '未知'}` : '尚无事件'),
    statRow('待审批动作', health.pending_action_approvals ?? 0),
    statRow('最近错误类型 / 时间', errorText),
    statRow('当前目标周期 / 工具预算', budgetText(health.current_target)),
    statRow('最近目标周期 / 工具预算', budgetText(health.last_target)),
    statRow('最近派发', dispatchText)
  );

  const labels = { autonomy: '自治生命周期', supervisor: '监督器', scheduler: '调度器',
    reflection: '反思器', model_guardian: '模型守护器', runtime: '目标运行时' };
  const activities = { active: '活动 · 心跳新鲜', stale: '陈旧 · 心跳过期或租约失效',
    paused: '暂停中', inactive: '未运行', waiting: '等待派发', unknown: '未知' };
  const components = $('runtime-health-components');
  components.replaceChildren();
  Object.entries(health.components || {}).forEach(([key, component]) => {
    const card = el('article', 'panel runtime-health-card');
    card.append(el('strong', '', labels[key] || key),
      el('span', 'state-badge neutral', `${statusLabel(component?.status)} · ${activities[component?.activity] || '未知'}`),
      el('small', '', `更新时间 ${fmtDateTime(component?.updated_at)} · 心跳年龄 ${component?.heartbeat_age_seconds == null ? '未知' : `${component.heartbeat_age_seconds} 秒`}`));
    components.append(card);
  });
  if (!components.childElementCount) components.append(el('p', 'empty', '暂无持久运行状态'));
}

function render(data) {
  snapshot = data;
  const run = data.lifecycle?.run;
  const live = activeLease(data.lifecycle?.lease);
  const runStatus = live ? (run?.status || 'running') : (run?.status || 'stopped');
  text('lifecycle-title', live ? '系统正在持续感知' : runStatus === 'paused' ? '系统已安全暂停' : '系统处于静默状态');
  text('lifecycle-copy', live
    ? '统一生命周期持有租约；监督、调度和模型健康组件正在协同运行。'
    : '当前没有活动的统一生命周期；仅提供经过检查的暂停、继续和停止请求。');
  $('core-orb').classList.toggle('offline', !live);
  const model = data.model_live || {};
  const modelHealthy = model.status === 'healthy' && !model.stale;
  text('model-name', data.project.model_name || '尚未配置模型名称');
  text('model-health', `${statusLabel(model.status)}${model.stale ? ' · 状态陈旧' : ''}`);
  text('model-restart', data.project.autorestart_enabled ? '已启用 / 有界' : '关闭');
  const modelBadge = !model.endpoint_configured ? 'UNCONFIGURED' : modelHealthy ? 'HEALTHY' : model.stale ? 'STALE' : 'OFFLINE';
  text('model-badge', modelBadge);
  $('model-badge').className = `state-badge ${modelHealthy ? '' : 'offline'}`;
  $('model-meter').style.width = modelHealthy ? '100%' : '12%';
  const scopes = { loopback: '本机地址', remote: '远端地址', unknown: '地址范围未知' };
  const endpointConfig = model.endpoint_configured ? `已配置 · ${scopes[model.endpoint_scope] || scopes.unknown}` : '未配置';
  const checked = model.checked_at ? `最近健康记录 ${fmtDateTime(model.checked_at)} · ${model.age_seconds ?? '未知'} 秒前` : '尚无持久健康记录';
  const safeError = model.error_code ? ` · 错误码 ${model.error_code}` : '';
  text('model-endpoint-meta', `Endpoint ${endpointConfig} · scheme ${model.endpoint_scheme || '未知'} · ${checked}${safeError}`);
  text('metric-events', data.metrics.event_count.toLocaleString());
  text('metric-goals', data.metrics.goal_count.toLocaleString());
  text('metric-memories', data.metrics.active_memory_count.toLocaleString());
  text('metric-candidates', data.metrics.candidate_count.toLocaleString());
  const activeGoals = ['pending','in_progress','waiting']
    .reduce((sum, status) => sum + (data.goal_status_counts?.[status] || 0), 0);
  text('goal-subline', `${activeGoals} active`);
  text('last-update', `最近成功刷新：${fmtTime(data.generated_at)}`);
  text('db-status', `数据库状态：${data.project?.database_available ? '本地可用' : '不可用'}（路径不显示）`);
  text('request-error', '请求状态：正常');
  $('request-error').className = '';
  renderModules(data.modules);
  renderRuntimeHealth(data);
  renderActionOutcomes(data.recent_action_outcomes);
  renderActionApprovals(data.pending_action_approvals);
  renderNotes(data.notes);
  renderReminders(data.reminders, data.reminder_worker, data.lifecycle);
  renderNoteWorkflows(data.note_workflows, data.notes);
  renderDiagnostics(data);
  renderWorkers(data); renderGoalAdvancement(data); renderGoals(data.goals || []); renderCandidates(data); renderEvents(data.events || []);
  renderLifecycleControls(data);
  renderSupervisorControls(data);
  renderObservationScope(data);
  renderConversationProfileSummary(data);
  confirmPendingStopFromSnapshot(data);
  renderOperations();
}

function renderModules(modules) {
  const container = $('module-catalog');
  container.replaceChildren();
  const labels = { disabled: '已禁用', waiting_for_lifecycle: '等待生命周期', available: '可用' };
  (Array.isArray(modules) ? modules : []).forEach((module) => {
    const card = el('article', 'module-card');
    const title = el('div', 'module-title');
    title.append(el('h4', '', module.module_id === 'conversation' ? '本机对话' : '内置模块'));
    title.append(el('span', 'state-badge neutral', labels[module.readiness] || '未知'));
    card.append(title);
    card.append(el('p', '', `${module.module_type === 'built_in' ? '内置' : '模块'} · v${module.module_version || '—'}`));
    card.append(el('small', '', `启用：${module.enabled ? '是' : '否'} · 生命周期归属：${module.lifecycle_owner === 'dashboard_process' ? 'Dashboard 进程' : '未知'}`));
    container.append(card);
  });
  if (!container.childElementCount) container.append(el('p', 'empty', '没有模块目录数据'));
}

let workflowBusy = false;
let workflowReceipt = null;
let unresolvedWorkflowRequest = null;
let workflowSourcePreview = null;
let workflowCandidatePreview = null;
let workflowEditBase = null;
let workflowViewRevision = 0;
const workflowErrors = {
  workflow_source_invalid: '文件不符合支持的文本格式、UTF-8 或大小限制；没有保存部分内容。',
  workflow_source_stage_uncertain: '私有快照暂未能独立验证；请勿重复导入同一流程，需先核对状态。',
  workflow_source_missing: '源笔记缺失，请重新选择。', workflow_source_changed: '源笔记已变化，当前授权不可继续。',
  workflow_source_unverified: '源笔记未通过验证。', workflow_candidate_missing: '候选草稿缺失，需要人工处理。',
  workflow_candidate_changed: '候选草稿已变化，请重新读取验证。', workflow_output_invalid: '摘要内容或文件名无效。',
  workflow_output_too_large: '源内容或摘要超过本地处理限制，未静默截断。', workflow_model_unavailable: '本地模型不可用；未使用云端替代。',
  workflow_budget_exhausted: '本次流程预算已用尽。', workflow_filename_conflict: '文件名已存在，请修改为新名称。',
  workflow_approval_lost: '重启后审批参数已丢失，请重新读取候选并提出新的审批。',
  workflow_save_uncertain: '写入结果不确定，只能人工核对，不能重试写入。',
  workflow_generation_interrupted: '生成已中断，检查状态后再继续。', workflow_draft_uncertain: '草稿写入不确定，需要人工核对。',
  workflow_draft_pending: '草稿尚未独立验证。', workflow_paused: '流程已暂停。',
  workflow_state_conflict: '版本已变化，请刷新核对。', workflow_request_conflict: '请求 ID 已绑定其他内容，未提交。',
  workflow_binding_mismatch: '来源、候选或审批绑定已变化。', workflow_invalid_transition: '当前阶段不能执行此操作。',
  workflow_confirmation_required: '需要明确确认。', workflow_invalid_request: '请求字段无效。',
  workflow_context_preflight_unavailable: '本地模型上下文预检不可用；摘要生成未开始。',
  workflow_context_exceeded: '文件超出当前本地模型上下文容量；未截断或转用其他模型。',
  workflow_converter_unavailable: '本机文档转换器未配置或版本不匹配。',
  workflow_conversion_failed: '文档转换失败；没有把部分结果交给模型。',
  workflow_conversion_timeout: '文档转换超时；没有把部分结果交给模型。',
  workflow_not_found: '流程不存在。', workflow_invalid_record: '流程记录未通过验证。'
};
function updateWorkflowControls() {
  const blocked = workflowBusy || !!unresolvedWorkflowRequest;
  $('workflow-select').disabled = blocked;
  $('workflow-upload').disabled = blocked;
  $('workflow-authorize').disabled = blocked || !workflowSourcePreview || !$('workflow-source-confirm').checked;
  $('workflow-save-proposal').disabled = blocked || !workflowCandidatePreview || !$('workflow-save-confirm').checked;
  $('workflow-candidate-edit').disabled = blocked || !workflowEditBase;
  $('workflow-retry').hidden = !unresolvedWorkflowRequest || workflowBusy;
  document.querySelectorAll('[data-workflow-control]').forEach(button => { button.disabled = blocked; });
}
function closeWorkflowCandidate() {
  workflowViewRevision += 1;
  workflowCandidatePreview = null; workflowEditBase = null;
  $('workflow-candidate-content').value = '';
  $('workflow-candidate-filename').value = '';
  $('workflow-save-confirm').checked = false;
  $('workflow-candidate-panel').hidden = true;
  updateWorkflowControls();
}
function closeWorkflowSourcePreview() {
  workflowViewRevision += 1;
  workflowSourcePreview = null;
  $('workflow-source-confirm').checked = false;
  $('workflow-source-panel').hidden = true;
  $('workflow-source-content').textContent = '';
  $('workflow-source-content').hidden = true;
  $('workflow-source-retention').textContent = '';
  $('workflow-source-retention').hidden = true;
  updateWorkflowControls();
}
function invalidateWorkflowCandidate() {
  workflowCandidatePreview = null;
  $('workflow-save-confirm').checked = false;
  updateWorkflowControls();
}
async function workflowRequest(operation, payload, mutation = true, retry = false) {
  if (workflowBusy || (unresolvedWorkflowRequest && !retry)) return null;
  workflowBusy = true;
  if (mutation) unresolvedWorkflowRequest = {operation, payload};
  updateWorkflowControls();
  let accepted = null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), operation === 'source/import' ? 60000 : 8000);
  try {
    const response = await fetch(`/api/note-workflows/${operation}`, {method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify(payload), signal: controller.signal});
    const envelope = await response.json();
    if (!response.ok || envelope?.ok !== true) {
      if (response.status >= 500 && mutation) throw new Error('unknown');
      if (mutation) unresolvedWorkflowRequest = null;
      const code = envelope?.error?.code;
      $('workflow-feedback').textContent = Object.hasOwn(workflowErrors, code) ? workflowErrors[code] : '请求未接受，请核对当前状态。';
      return null;
    }
    const result = envelope.result;
    if (mutation && (result?.request_id !== payload.request_id || result.workflow?.workflow_id !== payload.workflow_id)) {
      throw new Error('unknown');
    }
    accepted = result;
    if (mutation) {
      unresolvedWorkflowRequest = null;
      workflowReceipt = {workflow_id: result.workflow.workflow_id, state: result.workflow.state,
        version: result.workflow.version, request_id: result.request_id, operation: result.operation};
      $('workflow-feedback').textContent = `持久回执 ${result.request_id} · ${result.operation} · ${result.workflow.state} · 版本 ${result.workflow.version}。排队或审批已接受不代表正式笔记已写入。`;
    }
  } catch (_) {
    $('workflow-feedback').textContent = mutation
      ? `请求 ${payload.request_id} 结果未知；请使用相同请求核对，勿重复建立流程或写入。`
      : '无法读取或验证当前预览，未调用模型或执行正式写入。';
  } finally { clearTimeout(timer); workflowBusy = false; updateWorkflowControls(); }
  if (accepted && mutation) {
    try { await loadSnapshot(true); }
    catch (_) { $('workflow-feedback').textContent += ' 列表刷新失败；持久回执仍已确认。'; }
  }
  return accepted;
}
async function previewWorkflowSource(item) {
  closeWorkflowSourcePreview(); closeWorkflowCandidate();
  const revision = workflowViewRevision;
  const result = await workflowRequest('source-preview', {workflow_id: item.workflow_id,
    expected_version: item.version, request_id: crypto.randomUUID()}, false);
  if (revision !== workflowViewRevision || !result?.summary || typeof result.confirmation_token !== 'string'
      || ['uploaded_file', 'converted_document'].includes(result.summary.source_kind)
      && (result.verified !== true || typeof result.content !== 'string')) return;
  workflowSourcePreview = result;
  if (['uploaded_file', 'converted_document'].includes(result.summary.source_kind)) {
    const metadata = result.summary.source_kind === 'converted_document'
      ? `本机私有文档快照 · ${result.filename}\n原始格式 ${result.source_format.toUpperCase()} · 原始字节 ${result.source_original_bytes}\n原始 SHA256 ${result.source_original_sha256}\n转换器 ${result.source_converter} ${result.source_converter_version}\n转换文本 UTF-8 字节 ${result.content_utf8_bytes} · 字符 ${result.content_chars}\n转换文本 SHA256 ${result.source_sha256}`
      : `本机私有文件快照 · ${result.filename}\n原始字节 ${result.content_utf8_bytes} · 解码字符 ${result.content_chars}${result.source_bom ? ' · 检测到 UTF-8 BOM（仅预览/模型文本已剥离）' : ''}\n原始字节 SHA256 ${result.source_sha256}`;
    $('workflow-source-preview').textContent = `${metadata}\n本地模型 ${result.summary.local_model}\n流程 ${result.summary.workflow_id} · 源版本 ${result.summary.source_revision} · 授权预览截止 ${fmtDateTime(result.expires_at)}`;
    $('workflow-source-content').textContent = result.content;
    $('workflow-source-content').hidden = false;
    $('workflow-source-retention').textContent = result.retention_notice;
    $('workflow-source-retention').hidden = false;
    $('workflow-source-confirm-label').lastChild.textContent = '我已核对完整本机快照，并允许将此精确版本交给以上本地模型生成摘要';
  } else {
    $('workflow-source-preview').textContent = `已验证笔记 · ${result.filename} · ${result.content_chars} 字符\nSHA256 ${result.summary.source_sha256}\n本地模型 ${result.summary.local_model}\n授权只覆盖此篇正文；预览截止 ${fmtDateTime(result.expires_at)}`;
    $('workflow-source-confirm-label').lastChild.textContent = '允许将这一篇笔记正文交给以上本地模型生成摘要，并保存私有候选草稿';
  }
  $('workflow-source-panel').hidden = false; updateWorkflowControls();
}
async function selectWorkflowSource(event) {
  event.preventDefault();
  if (workflowBusy || unresolvedWorkflowRequest || !globalThis.crypto?.randomUUID) return;
  const source = $('workflow-source-note').value;
  if (!source) return;
  const result = await workflowRequest('select', {workflow_id: crypto.randomUUID(), source_note_id: source, request_id: crypto.randomUUID()});
  if (result) await previewWorkflowSource(result.workflow);
}
function bytesToBase64(bytes) {
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, Math.min(offset + 0x8000, bytes.length)));
  }
  return btoa(binary);
}
async function importWorkflowSource(event) {
  event.preventDefault();
  if (workflowBusy || unresolvedWorkflowRequest || !globalThis.crypto?.randomUUID) return;
  const input = $('workflow-source-file');
  const file = input.files?.[0];
  if (!file) return;
  const isText = /\.(txt|md)$/i.test(file.name);
  const isDocument = /\.(pdf|docx|pptx|xlsx)$/i.test(file.name);
  const maximum = isText ? 64000 : 8 * 1024 * 1024;
  if ((!isText && !isDocument) || file.size < 1 || file.size > maximum) {
    $('workflow-feedback').textContent = '请选择不超过 64,000 字节的 .txt/.md，或不超过 8 MiB 的 .pdf/.docx/.pptx/.xlsx 文件。';
    input.value = '';
    return;
  }
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (bytes.length !== file.size) throw new Error('file_changed');
    const result = await workflowRequest('source/import', {workflow_id: crypto.randomUUID(),
      request_id: crypto.randomUUID(), filename: file.name, content_base64: bytesToBase64(bytes)});
    input.value = '';
    if (result) await previewWorkflowSource(result.workflow);
  } catch (_) {
    input.value = '';
    $('workflow-feedback').textContent = '无法读取所选文件；尚未建立流程。';
  }
}
async function authorizeWorkflowSource() {
  const preview = workflowSourcePreview;
  if (!preview || !$('workflow-source-confirm').checked || workflowBusy || unresolvedWorkflowRequest) return;
  if (!(Date.parse(preview.expires_at) > Date.now())) {
    workflowSourcePreview = null; updateWorkflowControls();
    $('workflow-feedback').textContent = '来源授权预览已过期，请重新预览。'; return;
  }
  const {workflow_id, expected_version, source_sha256, local_model} = preview.summary;
  const authorization = {workflow_id, expected_version, source_sha256, local_model, request_id: preview.request_id,
    confirmed: true, confirmation_token: preview.confirmation_token};
  if (['uploaded_file', 'converted_document'].includes(preview.summary.source_kind)) {
    for (const key of ['source_kind', 'source_id', 'source_revision', 'source_filename', 'source_utf8_bytes', 'source_bom']) {
      authorization[key] = preview.summary[key];
    }
    if (preview.summary.source_kind === 'converted_document') {
      for (const key of ['source_original_sha256', 'source_original_bytes', 'source_format', 'source_converter', 'source_converter_version']) {
        authorization[key] = preview.summary[key];
      }
    }
  }
  const result = await workflowRequest('authorize', authorization);
  if (result) {
    closeWorkflowSourcePreview();
  }
}
async function readWorkflowCandidate(item) {
  closeWorkflowSourcePreview(); closeWorkflowCandidate();
  const revision = workflowViewRevision;
  const result = await workflowRequest('candidate/read', {workflow_id: item.workflow_id,
    candidate_revision: item.candidate_revision, request_id: crypto.randomUUID()}, false);
  if (revision !== workflowViewRevision || result?.verified !== true || result.workflow_id !== item.workflow_id || typeof result.content !== 'string'
      || typeof result.filename !== 'string' || !result.summary) return;
  const state = result.workflow_state || item.state;
  const paused = result.paused ?? item.paused;
  const unsafe = ['workflow_save_uncertain', 'workflow_draft_uncertain', 'workflow_draft_pending'].includes(result.error_code || item.error_code)
    || ['executing', 'uncertain'].includes(result.save_execution_status || item.save_execution_status);
  const editable = !paused && !unsafe && !['saved_verified', 'cancelled'].includes(state);
  workflowCandidatePreview = editable && state === 'candidate_ready' ? result : null;
  workflowEditBase = editable ? {...result.summary} : null;
  $('workflow-candidate-content').value = result.content;
  $('workflow-candidate-filename').value = result.filename;
  $('workflow-candidate-content').readOnly = !editable;
  $('workflow-candidate-filename').readOnly = !editable;
  $('workflow-candidate-binding').textContent = `流程 ${result.workflow_id} · 候选版本 ${result.candidate_revision} · SHA256 ${result.content_sha256} · 保存预览截止 ${fmtDateTime(result.expires_at)}`;
  $('workflow-candidate-panel').hidden = false; updateWorkflowControls();
}
async function editWorkflowCandidate() {
  if (!workflowEditBase || workflowBusy || unresolvedWorkflowRequest) return;
  const result = await workflowRequest('candidate/edit', {workflow_id: workflowEditBase.workflow_id,
    expected_version: workflowEditBase.expected_version, filename: $('workflow-candidate-filename').value,
    content: $('workflow-candidate-content').value, request_id: crypto.randomUUID()});
  if (result) await readWorkflowCandidate(result.workflow);
}
async function requestWorkflowSave() {
  const preview = workflowCandidatePreview;
  if (!preview || !$('workflow-save-confirm').checked || workflowBusy || unresolvedWorkflowRequest) return;
  if ($('workflow-candidate-content').value !== preview.content || $('workflow-candidate-filename').value !== preview.filename) {
    invalidateWorkflowCandidate();
    $('workflow-feedback').textContent = '正文或文件名已有修改，请先保存为新候选版本并重新读取验证。'; return;
  }
  if (!(Date.parse(preview.expires_at) > Date.now())) {
    invalidateWorkflowCandidate(); $('workflow-feedback').textContent = '候选保存预览已过期，请重新读取。'; return;
  }
  const {workflow_id, expected_version, candidate_revision, candidate_sha256} = preview.summary;
  const result = await workflowRequest('save-proposal', {workflow_id, expected_version, candidate_revision, candidate_sha256,
    request_id: preview.request_id, confirmed: true, confirmation_token: preview.confirmation_token});
  if (result) invalidateWorkflowCandidate();
}
function renderNoteWorkflows(items, notes) {
  const source = $('workflow-source-note'); const previous = source.value; source.replaceChildren();
  (Array.isArray(notes) ? notes.slice(0, 50) : []).forEach(note => {
    if (note.verified !== true) return;
    const option = el('option', '', `${note.filename} · ${note.content_chars} 字符`); option.value = note.note_id; source.append(option);
  });
  if (Array.from(source.options || []).some(option => option.value === previous)) source.value = previous;
  const container = $('workflow-list'); container.replaceChildren();
  const labels = {source_selected: '已选源 · 待明确授权', source_authorized: '已授权 · 等待本地摘要',
    candidate_ready: '候选已验证 · 待审阅', awaiting_save_approval: '等待独立写入审批',
    saved_verified: '新笔记已写入并验证', needs_attention: '需要处理', cancelled: '已取消'};
  (Array.isArray(items) ? items.slice(0, 50) : []).forEach(item => {
    if (!item || !Object.hasOwn(labels, item.state)) return;
    if (workflowSourcePreview?.summary.workflow_id === item.workflow_id
        && workflowSourcePreview.summary.expected_version !== item.version) {
      workflowSourcePreview = null; $('workflow-source-confirm').checked = false;
    }
    if (workflowEditBase?.workflow_id === item.workflow_id && workflowEditBase.expected_version !== item.version) {
      invalidateWorkflowCandidate();
    }
    const row = el('article', 'panel');
    if (workflowReceipt?.workflow_id === item.workflow_id
        && (item.version > workflowReceipt.version || ['saved_verified', 'cancelled'].includes(item.state)
          && item.state !== workflowReceipt.state)) {
      $('workflow-feedback').textContent = `历史回执 ${workflowReceipt.request_id} · ${workflowReceipt.operation} · ${workflowReceipt.state} · 版本 ${workflowReceipt.version}。当前流程 ${labels[item.state]} · 版本 ${item.version}${item.saved_note_id ? ` · 已验证笔记 ID ${item.saved_note_id}` : ''}。`;
    }
    row.append(el('strong', '', `${labels[item.state]}${item.paused ? ' · 已暂停' : ''}`),
      el('p', 'candidate-meta', `${item.source_filename} · 流程 ${item.workflow_id} · 版本 ${item.version}`),
      el('small', '', `源 SHA256 ${item.source_sha256} · 候选版本 ${item.candidate_revision || 0}${item.save_requested ? ' · 保存提议已排队（尚未验证）' : ''}`));
    if (Object.hasOwn(workflowErrors, item.error_code)) row.append(el('p', 'form-note', workflowErrors[item.error_code]));
    if (item.save_execution_status === 'executing') row.append(el('p', 'form-note', '正式写入已开始，结果尚未验证；候选版本已冻结。'));
    if (item.saved_note_id) row.append(el('p', 'form-note', `已验证笔记 ID ${item.saved_note_id}`));
    const button = (label, action) => {const node = el('button', 'secondary', label); node.type = 'button';
      node.dataset.workflowControl = 'true'; node.disabled = workflowBusy || !!unresolvedWorkflowRequest;
      node.addEventListener('click', action); row.append(node);};
    if (item.state === 'source_selected') button('预览来源与本地读取授权', () => previewWorkflowSource({...item}));
    if (item.candidate_revision > 0) button('查看完整候选 / 修改', () => readWorkflowCandidate({...item}));
    if (!['saved_verified', 'cancelled'].includes(item.state)) {
      const manual = ['workflow_save_uncertain', 'workflow_draft_uncertain', 'workflow_draft_pending'].includes(item.error_code)
        || ['executing', 'uncertain'].includes(item.save_execution_status);
      for (const operation of (manual ? ['cancel'] : [item.paused || item.state === 'needs_attention' ? 'continue' : 'pause', 'cancel'])) {
        const binding = {workflow_id: item.workflow_id, expected_version: item.version};
        button(({pause: '暂停', continue: '继续', cancel: '取消'})[operation], () => {
          if (workflowBusy || unresolvedWorkflowRequest) return;
          return workflowRequest(operation, {...binding, request_id: crypto.randomUUID()});
        });
      }
    }
    if (item.action_id) {const link = el('a', '', `动作 ${item.action_id} · 前往单独审批/核对结果`); link.href = '#action-approvals'; row.append(link);}
    container.append(row);
  });
  if (!container.childElementCount) container.append(el('p', 'empty', Array.isArray(items) ? '暂无摘要流程（最多显示 50 条）。' : '验证本机控制令牌后显示流程。'));
  updateWorkflowControls();
}
$('workflow-select-form').addEventListener('submit', selectWorkflowSource);
$('workflow-upload-form').addEventListener('submit', importWorkflowSource);
$('workflow-source-close').addEventListener('click', closeWorkflowSourcePreview);
$('workflow-source-confirm').addEventListener('change', updateWorkflowControls);
$('workflow-authorize').addEventListener('click', authorizeWorkflowSource);
$('workflow-candidate-content').addEventListener('input', invalidateWorkflowCandidate);
$('workflow-candidate-filename').addEventListener('input', invalidateWorkflowCandidate);
$('workflow-candidate-edit').addEventListener('click', editWorkflowCandidate);
$('workflow-save-confirm').addEventListener('change', updateWorkflowControls);
$('workflow-save-proposal').addEventListener('click', requestWorkflowSave);
$('workflow-candidate-close').addEventListener('click', closeWorkflowCandidate);
$('workflow-retry').addEventListener('click', async () => {
  if (unresolvedWorkflowRequest) await workflowRequest(unresolvedWorkflowRequest.operation, unresolvedWorkflowRequest.payload, true, true);
});

let reminderDraft = null;
let reminderBusy = false;
let unresolvedReminderRequest = null;
function reminderTimeLabel(value) {
  if (!value) return '无日期待办';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '时间无效';
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? '+' : '-';
  const hours = String(Math.floor(Math.abs(offset) / 60)).padStart(2, '0');
  const minutes = String(Math.abs(offset) % 60).padStart(2, '0');
  return `${date.toLocaleString('zh-CN', { hour12: false })} UTC${sign}${hours}:${minutes} / UTC ${date.toISOString()}`;
}
function clearReminderPreview() {
  reminderDraft = null;
  $('reminder-confirm-panel').hidden = true;
  $('reminder-preview-text').textContent = '';
  $('reminder-confirm-check').checked = false;
  $('reminder-create').disabled = true;
}
function updateReminderControls() {
  const blocked = reminderBusy || !!unresolvedReminderRequest;
  $('reminder-preview').disabled = blocked;
  $('reminder-create').disabled = blocked || !reminderDraft || !$('reminder-confirm-check').checked;
  $('reminder-retry').hidden = !unresolvedReminderRequest || reminderBusy;
  document.querySelectorAll('[data-reminder-control]').forEach(button => { button.disabled = blocked; });
}
async function reminderPost(path, payload) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(path, {method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify(payload), signal: controller.signal});
    return {response, envelope: await response.json()};
  } finally { clearTimeout(timer); }
}
async function previewReminder(event) {
  event.preventDefault();
  if (reminderBusy || unresolvedReminderRequest) return;
  clearReminderPreview();
  const title = $('reminder-title').value;
  const localDue = $('reminder-due').value;
  if (!title.trim() || title.length > 300 || !globalThis.crypto?.randomUUID) {
    $('reminder-feedback').textContent = '请填写 1–300 字符内容，并使用支持安全请求 ID 的浏览器。';
    return;
  }
  let due = null;
  if (localDue) {
    const date = new Date(localDue);
    if (!Number.isFinite(date.getTime())) {
      $('reminder-feedback').textContent = '请输入有效的当地日期和时间。';
      return;
    }
    due = date.toISOString();
  }
  const payload = {request_id: crypto.randomUUID(), reminder_id: crypto.randomUUID(), title, due_at: due};
  reminderBusy = true; updateReminderControls();
  try {
    const {response, envelope} = await reminderPost('/api/reminders/preview', payload);
    const preview = envelope?.result;
    if (!response.ok || envelope.ok !== true || typeof preview?.confirmation_token !== 'string'
        || preview.request_id !== payload.request_id || preview.summary?.reminder_id !== payload.reminder_id
        || preview.summary.title !== title) throw new Error('preview_failed');
    // Edits made during the request invalidate the returned preview.
    if ($('reminder-title').value !== title || $('reminder-due').value !== localDue) return;
    reminderDraft = {...preview.summary, request_id: payload.request_id,
      confirmation_token: preview.confirmation_token, expires_at: preview.expires_at};
    $('reminder-preview-text').textContent = `${title}\n到期：${reminderTimeLabel(preview.summary.due_at)}\n请求 ${payload.request_id}\n预览截止 ${fmtDateTime(preview.expires_at)}（60 秒）`;
    $('reminder-confirm-panel').hidden = false;
    $('reminder-feedback').textContent = '预览未写入；请核对当地偏移与 UTC，并明确确认。';
  } catch (_) {
    $('reminder-feedback').textContent = '预览失败：请检查内容和未来 365 天内的有效时间，然后重试。';
  } finally { reminderBusy = false; updateReminderControls(); }
}
async function submitReminderMutation(path, payload) {
  if (reminderBusy) return;
  reminderBusy = true;
  unresolvedReminderRequest = {path, payload};
  updateReminderControls();
  $('reminder-feedback').textContent = `正在提交请求 ${payload.request_id}…`;
  let acceptedReceipt = null;
  try {
    const {response, envelope} = await reminderPost(path, payload);
    if (!response.ok || envelope.ok !== true) {
      if (response.status >= 500) throw new Error('unknown_result');
      unresolvedReminderRequest = null;
      $('reminder-feedback').textContent = `请求未接受（${response.status}）；请刷新后核对当前版本或重新预览。请求 ${payload.request_id}`;
      return;
    }
    const result = envelope.result;
    if (result?.request_id !== payload.request_id || result.reminder?.reminder_id !== payload.reminder_id
        || result.operation !== path.split('/').at(-1)) throw new Error('unknown_result');
    unresolvedReminderRequest = null;
    acceptedReceipt = result;
  } catch (_) {
    $('reminder-feedback').textContent = `请求 ${payload.request_id} 的结果未知。请使用相同请求核对持久回执，勿新建重复提醒。`;
  } finally { reminderBusy = false; updateReminderControls(); }
  if (acceptedReceipt) {
    clearReminderPreview();
    $('reminder-feedback').textContent = `持久回执：${acceptedReceipt.request_id} · ${acceptedReceipt.operation} · ${acceptedReceipt.reminder.status} · 版本 ${acceptedReceipt.reminder.version}。到期进入收件箱与用户确认分别记录。`;
    // A failed status refresh cannot undo a confirmed durable receipt.
    try { await loadSnapshot(true); }
    catch (_) { $('reminder-feedback').textContent += ' 列表刷新失败；回执已确认，可手动刷新。'; }
  }
}
function confirmReminderCreate() {
  if (!reminderDraft || !$('reminder-confirm-check').checked || reminderBusy || unresolvedReminderRequest) return;
  if (!(Date.parse(reminderDraft.expires_at) > Date.now())) {
    clearReminderPreview();
    $('reminder-feedback').textContent = '预览已过期，请重新预览。';
    return;
  }
  const {expires_at, ...payload} = reminderDraft;
  return submitReminderMutation('/api/reminders/create', {...payload, confirmed: true});
}
function renderReminders(items, worker, lifecycle) {
  const run = lifecycle?.run;
  const live = activeLease(lifecycle?.lease);
  const age = worker?.last_checked_at ? Date.now() - Date.parse(worker.last_checked_at) : Infinity;
  const running = live && run?.status === 'running' && lifecycle?.control?.command !== 'pause'
    && lifecycle?.control?.command !== 'stop' && worker?.state === 'running'
    && worker.parent_run_id === run.run_id && age >= -5000 && age <= 10000;
  $('reminder-worker-status').textContent = running
    ? `提醒工作线程运行中 · 最近检查 ${fmtDateTime(worker.last_checked_at)} · 本次进程已投递 ${worker.fired_count ?? 0} 条`
    : '提醒工作线程不可用、已暂停或状态陈旧；新的到期投递可能延迟，已投递收件箱仍可查看。';
  const container = $('reminder-inbox'); container.replaceChildren();
  if (!Array.isArray(items)) {
    container.append(el('p', 'empty', '提醒内容需本机控制令牌验证后读取。')); return;
  }
  const labels = {scheduled: '已安排 / 待办', fired: '已到期 · 待你确认', acknowledged: '已确认 / 已完成', cancelled: '已取消'};
  items.slice(0, 50).forEach(item => {
    if (!item || !Object.hasOwn(labels, item.status) || typeof item.title !== 'string') return;
    const row = el('article', 'panel');
    row.append(el('strong', '', item.title), el('p', 'candidate-meta', `${labels[item.status]} · ${reminderTimeLabel(item.due_at)}`),
      el('small', '', `记录 ${item.reminder_id} · 版本 ${item.version}`));
    const controls = [];
    if (item.status === 'scheduled' || item.status === 'fired') controls.push(['cancel', '取消']);
    if (item.status === 'fired' || (item.status === 'scheduled' && item.due_at === null)) {
      controls.push(['acknowledge', item.due_at === null ? '完成待办' : '确认已看到']);
    }
    controls.forEach(([operation, label]) => {
      const button = el('button', 'secondary', label); button.type = 'button';
      button.dataset.reminderControl = operation;
      button.disabled = reminderBusy || !!unresolvedReminderRequest;
      const binding = {reminder_id: item.reminder_id, expected_version: item.version, expected_status: item.status};
      button.addEventListener('click', () => {
        if (reminderBusy || unresolvedReminderRequest || !globalThis.crypto?.randomUUID) return;
        return submitReminderMutation(`/api/reminders/${operation}`, {...binding, request_id: crypto.randomUUID()});
      });
      row.append(button);
    });
    container.append(row);
  });
  if (!container.childElementCount) container.append(el('p', 'empty', '暂无提醒或待办（最多显示 50 条）。'));
}
$('reminder-form').addEventListener('submit', previewReminder);
$('reminder-form').addEventListener('input', clearReminderPreview);
$('reminder-form').addEventListener('change', clearReminderPreview);
$('reminder-confirm-check').addEventListener('change', updateReminderControls);
$('reminder-create').addEventListener('click', confirmReminderCreate);
$('reminder-retry').addEventListener('click', () => {
  if (unresolvedReminderRequest) return submitReminderMutation(unresolvedReminderRequest.path, unresolvedReminderRequest.payload);
});

let noteReadRevision = 0;
function closeNoteReader() {
  noteReadRevision += 1;
  $('note-reader-content').textContent = '';
  $('note-reader-status').textContent = '';
  $('note-reader').hidden = true;
}
async function readNote(noteId) {
  closeNoteReader();
  const revision = noteReadRevision;
  $('note-reader').hidden = false;
  $('note-reader-status').textContent = '正在重新验证并读取文件…';
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch('/api/notes/read', { method: 'POST', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify({ note_id: noteId }), signal: controller.signal });
    const envelope = await response.json();
    if (revision !== noteReadRevision) return;
    const result = envelope?.result;
    if (!response.ok || envelope.ok !== true || result?.verified !== true
        || result.note_id !== noteId || typeof result.content !== 'string'
        || typeof result.filename !== 'string') throw new Error('note_unavailable');
    $('note-reader-content').textContent = result.content;
    $('note-reader-status').textContent = `${result.filename} · 文件已重新验证 · SHA256 ${result.content_sha256}`;
  } catch (_) {
    if (revision !== noteReadRevision) return;
    $('note-reader-content').textContent = '';
    $('note-reader-status').textContent = '无法读取：文件不存在、已变更、权限不足或请求失败。未返回正文。';
  } finally { clearTimeout(timer); }
}
function renderNotes(items) {
  const container = $('notes-catalog');
  container.replaceChildren();
  (Array.isArray(items) ? items.slice(0, 50) : []).forEach(item => {
    if (!item || item.verified !== true || item.status !== 'verified'
        || typeof item.note_id !== 'string' || typeof item.filename !== 'string') return;
    const row = el('article', 'panel');
    row.append(el('strong', '', item.filename),
      el('p', 'candidate-meta', `project_notes/${item.filename} · ${item.content_chars} 字符 · SHA256 ${item.content_sha256}`),
      el('small', '', `动作 ${item.note_id} · ${fmtDateTime(item.created_at)}`));
    const button = el('button', 'secondary', '查看正文（重新验证）');
    button.type = 'button';
    button.addEventListener('click', () => readNote(item.note_id));
    row.append(button);
    container.append(row);
  });
  if (!container.childElementCount) container.append(el('p', 'empty', '暂无已验证笔记。请从对话区创建笔记任务草案。'));
}
$('note-reader-close').addEventListener('click', closeNoteReader);

function renderActionApprovals(items) {
  const container = $('pending-action-approvals');
  container.replaceChildren();
  const rows = Array.isArray(items) ? items.slice(0, 50) : [];
  if (!rows.length) {
    container.append(el('article', 'panel empty', '当前没有待确认的操作'));
    return;
  }
  rows.forEach((item) => {
    const projection = item?.safe_projection;
    if (!item || !projection || !['desktop_set_value', 'workspace_create_note'].includes(item.tool)
        || projection.operation !== item.tool
        || typeof item.action_id !== 'string' || typeof item.goal_id !== 'string'
        || typeof item.arguments_sha256 !== 'string') return;
    const card = el('article', 'panel action-approval-card');
    card.append(el('div', 'panel-head', '待确认操作'));
    card.append(el('div', 'candidate-meta', `目标 ${item.goal_id} · 提议时版本 ${item.goal_version} · 提议时状态 ${statusLabel(item.goal_status)}`));
    card.append(el('div', 'candidate-meta', `动作 ${item.action_id} · 工具 ${item.tool}`));
    if (item.tool === 'workspace_create_note') {
      card.append(el('div', 'candidate-meta', `文件 ${projection.filename} · 固定目录 project_notes（notes/）`));
      card.append(el('div', 'candidate-meta', `目录标识 ${projection.directory_id}`));
      card.append(el('div', 'candidate-meta', `正文字符数 ${projection.content_chars} · SHA256 ${projection.content_sha256}`));
    } else {
      card.append(el('div', 'candidate-meta', `窗口指纹 ${projection.window_fingerprint}`));
      card.append(el('div', 'candidate-meta', `Automation ID 哈希 ${String(projection.automation_id_sha256 || '').slice(0, 12)} · 名称哈希 ${String(projection.name_sha256 || '').slice(0, 12)}`));
      card.append(el('div', 'candidate-meta', `值长度 ${projection.value_chars} · 值哈希 ${String(projection.value_sha256 || '').slice(0, 12)}`));
    }
    card.append(el('div', 'candidate-meta', `参数哈希 ${item.arguments_sha256.slice(0, 12)} · 提议时间 ${fmtTime(item.proposed_at)}`));
    card.append(el('p', 'form-note', '内容原文不展示。批准只记录决定，后续由调度器执行核心绑定检查。'));
    const controls = el('div', 'action-approval-controls');
    const unresolved = unresolvedActionDecisions.has(item.action_id);
    const inFlight = actionDecisionsInFlight.has(item.action_id);
    if (unresolved) card.append(el('p', 'candidate-meta', '上一请求结果未知；请使用操作回执中的相同 request ID 重试。'));
    else if (inFlight) card.append(el('p', 'candidate-meta', '动作决定正在提交。'));
    for (const [decision, label] of [['approve', '批准'], ['deny', '拒绝']]) {
      const button = el('button', decision === 'deny' ? 'danger' : 'primary', label);
      button.type = 'button';
      button.disabled = unresolved || inFlight;
      button.addEventListener('click', () => beginActionApprovalDecision(item, decision, button));
      controls.append(button);
    }
    card.append(controls);
    container.append(card);
  });
  if (!container.childElementCount) container.append(el('article', 'panel empty', '没有可安全展示的待确认操作'));
}

function renderActionOutcomes(items) {
  const container = $('recent-action-outcomes');
  container.replaceChildren();
  const labels = {
    awaiting_confirmation: '等待审批 · 尚未执行',
    waiting_for_target: '等待获批目标窗口回到前台',
    prepared: '执行准备中 · 结果尚未确认',
    executing: '执行已开始 · 结果尚未确认',
    verified: '动作已执行并通过验证',
    verified_recovered: '恢复后已验证',
    uncertain: '结果不确定 · 需要人工复核',
    approval_unexecutable: '未执行 · 需要重新提议并审批',
    manually_reviewed_applied: '人工复核：确认已应用',
    manually_reviewed_not_applied: '人工复核：确认未应用'
  };
  const explanations = {
    awaiting_confirmation: '审批决定与动作结果分开记录；此状态不表示动作成功。',
    waiting_for_target: '请在 20 秒内切回获批目标窗口。系统不会自动聚焦；等待期间不写入，执行前仍会再次核对前台窗口。',
    prepared: '动作尚未有验证结果；审批回执不代表执行成功。',
    executing: '执行已经开始但尚未提交验证结果；若最终状态不确定，需要人工复核，不能重试。',
    verified: '运行时已记录成功结果摘要并通过独立验证。',
    verified_recovered: '恢复流程确认此动作已验证；不会再次执行。',
    uncertain: '执行结果不确定。请检查桌面并进行人工复核；不要重试此动作。',
    approval_unexecutable: '动作未进入执行；如仍需操作，必须重新提出并获得新审批。',
    manually_reviewed_applied: '人工检查后记录为已应用；系统不会重放此动作。',
    manually_reviewed_not_applied: '人工检查后记录为未应用；系统不会自动重放此动作。'
  };
  const errorLabels = {
    foreground_wait_failed: '前台等待未能完成；动作未执行。',
    foreground_wait_unavailable: '无法安全确认前台目标；动作未执行。',
    foreground_wait_timeout: '等待期限已到；动作未执行。',
    foreground_wait_cancelled: '前台等待已取消；动作未执行。',
    lifecycle_stopped: '生命周期已停止；动作未执行。',
    lease_lost: '运行租约失效；动作未执行。',
    foreground_mismatch: '执行前前台窗口不匹配；请人工复核结果。',
    target_not_found_or_ambiguous: '目标控件缺失或不唯一；请人工复核结果。',
    target_disabled: '目标控件不可用；请人工复核结果。',
    value_pattern_unavailable: '目标控件不支持安全写入；请人工复核结果。',
    target_read_only: '目标控件为只读；请人工复核结果。',
    readback_mismatch: '独立回读未匹配；请人工复核结果。',
    helper_timeout: '操作助手超时；结果需要人工复核。',
    helper_cancelled: '操作助手已取消；结果需要人工复核。',
    helper_start_failed: '操作助手启动失败；请人工复核结果。',
    helper_protocol_invalid: '操作结果格式无效；请人工复核。',
    helper_failed_unknown: '操作执行发生未知错误；请人工复核且不要重试。'
  };
  const rows = Array.isArray(items) ? items.slice(0, 50) : [];
  if (!rows.length) {
    container.append(el('p', 'empty', '暂无动作执行记录'));
    return;
  }
  rows.forEach(item => {
    if (!item || !Object.hasOwn(labels, item.status)
        || !['pending', 'accepted', 'denied', 'claimed', 'executing', 'verified', 'uncertain', 'unexecutable'].includes(item.decision_status)
        || typeof item.action_id !== 'string'
        || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(item.action_id)
        || !['desktop_set_value', 'workspace_create_note'].includes(item.tool)
        || typeof item.arguments_sha256 !== 'string'
        || !/^[0-9a-f]{64}$/.test(item.arguments_sha256)) return;
    const tone = item.status === 'uncertain' ? ' uncertain'
      : item.status === 'waiting_for_target' ? ' waiting' : '';
    const card = el('article', `action-outcome-card${tone}`);
    let statusLabelText = labels[item.status];
    let explanation = explanations[item.status];
    if (item.status === 'awaiting_confirmation' && item.decision_status === 'accepted') {
      statusLabelText = '审批已记录 · 等待后续执行';
      explanation = '审批回执只代表决定已记录，动作尚未验证成功。';
    } else if (item.status === 'awaiting_confirmation' && item.decision_status === 'denied') {
      statusLabelText = '已拒绝 · 未执行';
      explanation = '拒绝决定已记录；本动作不会执行。';
    }
    card.append(el('strong', '', statusLabelText),
      el('span', '', `目标 ${item.goal_id} · 动作 ${item.action_id} · 工具 ${item.tool}`),
      el('span', '', item.tool === 'workspace_create_note'
        ? `笔记 ${item.safe_projection?.filename || '未知'} · 固定目录 project_notes · 参数哈希 ${item.arguments_sha256.slice(0, 12)}`
        : `获批窗口指纹 ${item.window_fingerprint || '未知'} · 参数哈希 ${item.arguments_sha256.slice(0, 12)}`));
    if (item.tool === 'workspace_create_note' && ['verified', 'verified_recovered'].includes(item.status)) {
      explanation = '笔记已写入并经独立回读验证；目录读取时仍会重新核对文件。';
    } else if (item.tool === 'workspace_create_note' && item.status === 'uncertain') {
      explanation = '文件结果不确定，请人工检查；系统不会自动重放此写入。';
    }
    if (item.result_sha256) card.append(el('span', '', `结果哈希 ${item.result_sha256.slice(0, 12)}`));
    if (Object.hasOwn(errorLabels, item.error_code)) {
      card.append(el('span', '', `固定错误码 ${item.error_code} · ${errorLabels[item.error_code]}`));
    }
    if (item.wait_started_at) card.append(el('span', '', `等待开始 ${fmtDateTime(item.wait_started_at)}`));
    if (item.wait_deadline_at) card.append(el('span', '', `等待期限 ${fmtDateTime(item.wait_deadline_at)}`));
    if (item.occurred_at) card.append(el('span', '', `状态时间 ${fmtDateTime(item.occurred_at)}`));
    card.append(el('small', '', explanation));
    container.append(card);
  });
  if (!container.childElementCount) container.append(el('p', 'empty', '没有可安全展示的动作状态'));
}

function beginActionApprovalDecision(item, decision) {
  if (pendingActionDecision?.submitting) return;
  if (actionDecisionsInFlight.has(item.action_id) || unresolvedActionDecisions.has(item.action_id)) return;
  const phrase = `${decision.toUpperCase()} action ${item.action_id}`;
  pendingActionDecision = { item: { ...item }, decision, phrase, submitting: false };
  text('action-decision-title', decision === 'approve' ? '确认批准操作' : '确认拒绝操作');
  text('action-decision-phrase', phrase);
  text('action-decision-feedback', `目标 ${item.goal_id} · 工具 ${item.tool}`);
  $('action-decision-input').value = '';
  $('action-decision-submit').disabled = true;
  $('action-decision-form').hidden = false;
  $('action-decision-input').focus();
}

function cancelActionApprovalDecision() {
  if (pendingActionDecision?.submitting) return;
  pendingActionDecision = null;
  $('action-decision-input').value = '';
  $('action-decision-form').hidden = true;
}

async function confirmActionApprovalDecision(event) {
  event.preventDefault();
  const draft = pendingActionDecision;
  if (!draft || draft.submitting) return;
  const { item, decision, phrase } = draft;
  if ($('action-decision-input').value !== phrase) {
    text('action-decision-feedback', '确认文本不匹配，尚未提交。');
    return;
  }
  if (actionDecisionsInFlight.has(item.action_id) || unresolvedActionDecisions.has(item.action_id)) return;
  draft.submitting = true;
  actionDecisionsInFlight.add(item.action_id);
  $('action-decision-submit').disabled = true;
  $('action-decision-cancel').disabled = true;
  text('action-decision-feedback', '正在提交决定…');
  try {
  if (!globalThis.crypto?.randomUUID) {
    text('action-decision-feedback', '无法生成安全 request ID；未提交动作决定。');
    return;
  }
  const payload = {
    decision, request_id: globalThis.crypto.randomUUID().toLowerCase(),
    action_id: item.action_id, goal_id: item.goal_id,
    goal_version: item.goal_version, goal_status: item.goal_status,
    tool: item.tool, arguments_sha256: item.arguments_sha256,
    confirmation: phrase
  };
  const accepted = await submitActionApprovalDecision(payload);
  text('action-decision-feedback', accepted ? '决定已记录，请查看本页控制结果。' : '提交未确认成功，请查看本页控制结果；结果未知时使用原 request ID 重试。');
  pendingActionDecision = null;
  $('action-decision-input').value = '';
  } finally {
    draft.submitting = false;
    $('action-decision-cancel').disabled = false;
    actionDecisionsInFlight.delete(item.action_id);
    refreshActionApprovalControls();
  }
}

$('action-decision-form').addEventListener('submit', confirmActionApprovalDecision);
$('action-decision-cancel').addEventListener('click', cancelActionApprovalDecision);
$('action-decision-input').addEventListener('input', () => {
  $('action-decision-submit').disabled = !pendingActionDecision || pendingActionDecision.submitting
    || $('action-decision-input').value !== pendingActionDecision.phrase;
});

async function submitActionApprovalDecision(payload) {
  try {
    const response = await fetch('/api/actions/decision', {
      method: 'POST', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify(payload)
    });
    const body = await response.json();
    const result = body?.result;
    if (!response.ok || !body?.ok) {
      if (response.status >= 500) throw new Error('server_outcome_unknown');
      unresolvedActionDecisions.delete(payload.action_id);
      clearActionRetry(payload.request_id);
      const allowedErrors = new Set(['invalid_request', 'not_found', 'state_conflict',
        'idempotency_conflict', 'control_request_rejected', 'request_too_large', 'internal_error']);
      const code = allowedErrors.has(body?.error) ? body.error : 'internal_error';
      recordOperation({ action: `action_approval_${payload.decision}`, target_id: payload.goal_id,
        action_id: payload.action_id, request_id: payload.request_id, decision: payload.decision,
        status: 'failed', error: code });
      await loadSnapshot(true);
      return false;
    }
    if (!result || result.request_id !== payload.request_id || result.action_id !== payload.action_id
        || result.decision !== payload.decision
        || !['accepted', 'denied'].includes(result.status)
        || typeof result.receipt_id !== 'string' || typeof result.event_id !== 'string') {
      throw new Error('invalid_receipt');
    }
    unresolvedActionDecisions.delete(payload.action_id);
    clearActionRetry(payload.request_id);
    recordOperation({ action: `action_approval_${payload.decision}`, target_id: result.goal_id,
      action_id: result.action_id, request_id: result.request_id, decision: result.decision,
      status: result.status, result: result.status, event_id: result.event_id,
      receipt_id: result.receipt_id });
    showToast(payload.decision === 'approve' ? '批准决定已持久记录；等待调度器执行检查。' : '拒绝决定已持久记录。');
    await loadSnapshot(true);
    return true;
  } catch {
    unresolvedActionDecisions.set(payload.action_id, payload);
    recordOperation({ action: `action_approval_${payload.decision}`, target_id: payload.goal_id,
      action_id: payload.action_id, request_id: payload.request_id, decision: payload.decision,
      status: 'outcome_unknown', error: 'outcome_unknown', retryPayload: payload });
    showToast('决定结果未知；可使用同一 request ID 重试。', true);
    await loadSnapshot(true);
    return false;
  }
}

function lifecycleSummary(data) {
  const life = data?.lifecycle || {};
  const run = life.run || {};
  const control = life.control || {};
  const lease = life.lease || {};
  return {
    run: { run_id: run.run_id ?? null, status: run.status ?? null,
      workers: run.workers || {} },
    control: { command: control.command ?? null, run_id: control.run_id ?? null,
      request_id: control.request_id ?? null, requested_at: control.requested_at ?? null },
    lease: { active: Boolean(lease.active), owner_present: Boolean(lease.owner),
      run_id: lease.run_id ?? null, expires_at: lease.expires_at ?? null }
  };
}

function supervisorSummary(data) {
  const supervisor = data?.lifecycle?.supervisor || {};
  const run = supervisor.run || {};
  const control = supervisor.control || {};
  const lease = supervisor.lease || {};
  return {
    run: { run_id: run.run_id ?? null, status: run.status ?? null },
    control: { command: control.command ?? null, run_id: control.run_id ?? null,
      request_id: control.request_id ?? null, requested_at: control.requested_at ?? null },
    lease: { active: Boolean(lease.active), owner_present: Boolean(lease.owner),
      run_id: lease.run_id ?? null, expires_at: lease.expires_at ?? null }
  };
}

function stopCompletionEvidence(lifecycle, expectedRunId) {
  const run = lifecycle?.run || {};
  const lease = lifecycle?.lease || {};
  if (run.run_id !== expectedRunId) return null;
  if (run.status === 'stopped') return '快照已记录 run=stopped';
  const ownerPresent = lease.owner_present !== undefined ? lease.owner_present : Boolean(lease.owner);
  if (!ownerPresent && (!lease.run_id || lease.run_id === expectedRunId)) return '快照确认 lifecycle lease 已释放';
  const workers = Object.values(run.workers || {});
  if (workers.length && workers.every(worker => worker === 'stopped' || worker === 'faulted'
      || (worker && (['stopped','faulted'].includes(worker.status)
        || ['returned','failed'].includes(worker.outcome))))) {
    return '快照确认所有 worker 均已终止';
  }
  return null;
}

function confirmPendingStopFromSnapshot(data) {
  if (!pendingStop) return;
  const detail = stopCompletionEvidence(lifecycleSummary(data), pendingStop.runId);
  if (!detail) return;
  const operation = operationResults.find(item => item.request_id === pendingStop.requestId);
  if (operation) {
    operation.stop_verified = true;
    operation.stop_detail = detail;
    operation.current_lifecycle = lifecycleSummary(data);
  }
  pendingStop = null;
}

function renderLifecycleControls(data) {
  const life = data.lifecycle || {};
  const run = life.run || {};
  const lease = life.lease || {};
  const runId = typeof run.run_id === 'string' ? run.run_id : '';
  const status = typeof run.status === 'string' ? run.status : '';
  const activeLeaseMatches = Boolean(lease.active && lease.run_id === runId && runId);
  $('lifecycle-expected-run-id').value = runId || '—';
  $('lifecycle-expected-status').value = status || '—';
  $('lifecycle-expected-lease').value = !runId ? '无运行' :
    `${activeLeaseMatches ? 'active / matching' : 'missing or mismatched'} · ${lease.run_id || 'null'} · ${lease.expires_at ?? 'null'}`;
  const actionable = ['running','paused'].includes(status) && activeLeaseMatches;
  let note = '';
  if (!runId) note = '没有可控制的生命周期 run；写控制已禁用。';
  else if (!['running','paused'].includes(status)) note = `当前 run 状态 ${status || 'unknown'} 不支持这些控制；写控制已禁用。`;
  else if (!activeLeaseMatches) note = '缺少与当前 run 匹配的活动 lease；写控制已禁用。';
  else note = '预期 run/status 来自本次快照；服务端会通过 checked seam 重新核对活动 lease 和状态。';
  $('lifecycle-control-note').textContent = note;
  const command = life.control?.command;
  const controlRun = life.control?.run_id;
  const commandLabels = { pause: '暂停', run: '继续', stop: '停止' };
  const commandPending = Boolean(command && controlRun === runId && activeLeaseMatches
    && ['running','paused'].includes(status));
  $('lifecycle-pending-command').textContent = commandPending
    ? `当前 pending command：${commandLabels[command] || command} · run ${controlRun || '未知'} · request ${life.control?.request_id || '无'}。${command === 'stop' ? '停止请求优先级最高，暂停/继续请求将由服务端拒绝且不会覆盖。' : ''}`
    : command ? `最近 control command：${commandLabels[command] || command} · run ${controlRun || '未知'} · request ${life.control?.request_id || '无'}。`
      : '当前没有待处理控制命令。';
  document.querySelectorAll('[data-lifecycle-action]').forEach(button => {
    const action = button.dataset.lifecycleAction;
    const pendingStopForRun = command === 'stop' && controlRun === runId;
    button.disabled = !actionable
      || (action === 'autonomy_pause' && status !== 'running')
      || (action === 'autonomy_resume' && status !== 'paused')
      || (action === 'autonomy_stop' && pendingStopForRun);
    button.textContent = action === 'autonomy_stop' && pendingStopForRun ? '停止请求待处理' :
      ({ autonomy_pause: '暂停', autonomy_resume: '继续', autonomy_stop: '停止' }[action] || action);
  });
}

function renderSupervisorControls(data) {
  const supervisor = data.lifecycle?.supervisor || {};
  const run = supervisor.run || {};
  const lease = supervisor.lease || {};
  const runId = typeof run.run_id === 'string' ? run.run_id : '';
  const status = typeof run.status === 'string' ? run.status : '';
  const activeLeaseMatches = Boolean(lease.active && lease.run_id === runId && runId);
  $('supervisor-expected-run-id').value = runId || '—';
  $('supervisor-expected-status').value = status || '—';
  $('supervisor-expected-lease').value = !runId ? '无观察器运行' :
    `${activeLeaseMatches ? 'active / matching' : 'missing or mismatched'} · ${lease.run_id || 'null'} · ${lease.expires_at ?? 'null'}`;
  const actionable = ['monitoring','paused'].includes(status) && activeLeaseMatches;
  $('supervisor-control-note').textContent = !runId
    ? '没有活动的前台观察器；控制已禁用。'
    : !['monitoring','paused'].includes(status)
      ? `观察器状态 ${status || 'unknown'} 不支持静默/恢复；控制已禁用。`
      : !activeLeaseMatches
        ? '缺少与观察器 run 匹配的活动 lease；控制已禁用。'
        : status === 'paused'
          ? '前台观察已静默；不会产生新的 UIA 采样或对应模型分析。'
          : '前台观察正在运行；静默不会暂停目标调度、提醒或对话。';
  const command = supervisor.control?.command;
  const controlRun = supervisor.control?.run_id;
  const commandTargetStatus = command === 'pause' ? 'paused' : command === 'run' ? 'monitoring' : null;
  const commandPending = Boolean(command && controlRun === runId && activeLeaseMatches
    && ['monitoring','paused'].includes(status)
    && (command === 'stop' || commandTargetStatus !== status));
  const labels = {pause: '静默观察', run: '恢复观察', stop: '停止观察器'};
  $('supervisor-pending-command').textContent = commandPending
    ? `当前 pending command：${labels[command] || command} · run ${controlRun} · request ${supervisor.control?.request_id || '无'}。`
    : command ? `最近观察命令：${labels[command] || command} · run ${controlRun || '未知'} · request ${supervisor.control?.request_id || '无'}。`
      : '当前没有待处理观察控制命令。';
  document.querySelectorAll('[data-supervisor-action]').forEach(button => {
    const action = button.dataset.supervisorAction;
    const sameCommandPending = commandPending
      && ((action === 'supervisor_pause' && command === 'pause')
        || (action === 'supervisor_resume' && command === 'run'));
    button.disabled = !actionable
      || (action === 'supervisor_pause' && status !== 'monitoring')
      || (action === 'supervisor_resume' && status !== 'paused')
      || sameCommandPending
      || (command === 'stop' && (!controlRun || controlRun === runId));
  });
}

function createObservationScopeRule(rule = null) {
  const row = document.createElement('div');
  row.className = 'scope-rule';
  row.dataset.ruleId = rule?.rule_id || crypto.randomUUID().toLowerCase();
  const effectLabel = document.createElement('label');
  effectLabel.textContent = '效果';
  const effect = document.createElement('select');
  effect.className = 'scope-rule-effect';
  [['deny','拒绝'], ['allow','允许']].forEach(([value, label]) => {
    const option = document.createElement('option'); option.value = value; option.textContent = label;
    effect.append(option);
  });
  effect.value = rule?.effect || 'deny';
  effectLabel.append(effect);
  const targetLabel = document.createElement('label');
  targetLabel.textContent = '对象';
  const target = document.createElement('select');
  target.className = 'scope-rule-target';
  [['application','应用文件名'], ['window_title','窗口标题包含']].forEach(([value, label]) => {
    const option = document.createElement('option'); option.value = value; option.textContent = label;
    target.append(option);
  });
  target.value = rule?.target || 'application';
  targetLabel.append(target);
  const valueLabel = document.createElement('label');
  valueLabel.textContent = '匹配值';
  const value = document.createElement('input');
  value.className = 'scope-rule-value'; value.maxLength = 128; value.required = true;
  value.placeholder = target.value === 'application' ? 'notepad.exe' : 'Private';
  value.value = rule?.value || '';
  valueLabel.append(value);
  const remove = document.createElement('button');
  remove.type = 'button'; remove.className = 'secondary scope-rule-remove'; remove.textContent = '删除';
  target.addEventListener('change', () => {
    value.placeholder = target.value === 'application' ? 'notepad.exe' : 'Private';
  });
  row.append(effectLabel, targetLabel, valueLabel, remove);
  return row;
}

function renderObservationScope(data) {
  const scope = data?.lifecycle?.supervisor?.observation_scope || {};
  const version = Number.isInteger(scope.version) ? scope.version : null;
  $('observation-scope-version').textContent = version === null ? 'INVALID' : `v${version}`;
  $('observation-scope-save').disabled = version === null;
  if (!observationScopeDirty) {
    $('observation-scope-default').value = scope.default_action === 'deny' ? 'deny' : 'allow';
    const container = $('observation-scope-rules');
    container.replaceChildren();
    (Array.isArray(scope.rules) ? scope.rules : []).forEach(rule => container.append(createObservationScopeRule(rule)));
    observationScopeLoadedVersion = version;
  }
  const allowCount = (scope.rules || []).filter(rule => rule.effect === 'allow').length;
  const denyCount = (scope.rules || []).filter(rule => rule.effect === 'deny').length;
  const changedElsewhere = observationScopeDirty && version !== observationScopeLoadedVersion;
  $('observation-scope-summary').textContent = scope.error
    ? '持久范围策略无效；采集器将拒绝继续处理，需修复状态。'
    : `生效版本 v${version} · 默认${scope.default_action === 'deny' ? '拒绝' : '允许'} · 允许规则 ${allowCount} · 拒绝规则 ${denyCount}${changedElsewhere ? ' · 服务端版本已变化，本地编辑需刷新后重做' : ''}`;
  const activity = scope.last_activity;
  const reasons = { matched_deny_rule: '命中拒绝规则', matched_allow_rule: '命中允许规则',
    default_allow: '按默认规则允许', default_deny: '按默认规则拒绝',
    application_identity_unavailable: '应用身份不可用，安全拒绝' };
  $('observation-scope-activity').textContent = activity
    ? `最近判定：${activity.decision === 'allowed' ? '允许采集' : '阻断采集'} · ${reasons[activity.reason] || activity.reason} · policy v${activity.policy_version ?? '未知'} · 规则 ${(activity.matched_rule_ids || []).join(', ') || '无'} · ${fmtDateTime(activity.evaluated_at)}`
    : '尚无范围判定记录；不会显示实际应用名或窗口标题。';
}

function collectObservationScopeRules() {
  const rows = [...document.querySelectorAll('#observation-scope-rules .scope-rule')];
  if (rows.length > 40) throw new Error('规则最多 40 条');
  return rows.map(row => {
    const effect = row.querySelector('.scope-rule-effect').value;
    const target = row.querySelector('.scope-rule-target').value;
    const value = row.querySelector('.scope-rule-value').value.trim();
    if (!value || value.length > 128 || [...value].some(character => character.charCodeAt(0) < 32)) {
      throw new Error('每条匹配值必须是 1–128 个可打印字符');
    }
    if (target === 'application' && (/[\\/:\s]/.test(value))) {
      throw new Error('应用规则只填写可执行文件名，例如 notepad.exe');
    }
    return {rule_id: row.dataset.ruleId, effect, target, value};
  });
}

function renderConversationProfileSummary(data) {
  const profile = data?.conversation_profile || {};
  $('conversation-profile-version').textContent = Number.isInteger(profile.version)
    ? `v${profile.version}` : 'INVALID';
  const styles = {concise: '简洁', balanced: '平衡', detailed: '详细'};
  const tones = {neutral: '中性', warm: '温和', direct: '直接'};
  const languages = {auto: '跟随消息', 'zh-CN': '中文', en: 'English'};
  $('conversation-profile-summary').textContent = profile.error
    ? '持久对话配置无效；本机对话只会使用固定内建身份。'
    : `配置 ${profile.customized ? '已启用自定义内容' : profile.configured ? '已保存，当前为默认值' : '尚未保存'} · ${styles[profile.style] || '未知'} · ${tones[profile.tone] || '未知'} · ${languages[profile.language] || '未知'} · 称呼 ${profile.assistant_name_present || profile.user_name_present ? '已设置' : '未设置'} · 上下文 ${profile.context_entry_count ?? 0} 条。正文仅在点击“加载并编辑”后返回。`;
  $('conversation-profile-load').disabled = !Number.isInteger(profile.version);
}

function createConversationContextEntry(entry = null) {
  const row = document.createElement('div');
  row.className = 'profile-context-entry';
  row.dataset.entryId = entry?.entry_id || crypto.randomUUID().toLowerCase();
  const kindLabel = document.createElement('label');
  kindLabel.textContent = '类型';
  const kind = document.createElement('select');
  kind.className = 'profile-context-kind';
  [['preference','偏好'], ['user_fact','用户自述'], ['project_context','项目背景']]
    .forEach(([value, label]) => {
      const option = document.createElement('option'); option.value = value; option.textContent = label;
      kind.append(option);
    });
  kind.value = entry?.kind || 'preference';
  kindLabel.append(kind);
  const textLabel = document.createElement('label');
  textLabel.textContent = '明确上下文';
  const input = document.createElement('input');
  input.className = 'profile-context-text'; input.maxLength = 240; input.required = true;
  input.placeholder = '只填写你希望助手在对话中参考的内容'; input.value = entry?.text || '';
  textLabel.append(input);
  const remove = document.createElement('button');
  remove.type = 'button'; remove.className = 'secondary profile-context-remove'; remove.textContent = '移除';
  row.append(kindLabel, textLabel, remove);
  return row;
}

function populateConversationProfileEditor(profile) {
  conversationProfileLoaded = profile;
  conversationProfileDirty = false;
  $('conversation-profile-assistant-name').value = profile.assistant_name || '';
  $('conversation-profile-user-name').value = profile.user_name || '';
  $('conversation-profile-style').value = profile.response_style || 'balanced';
  $('conversation-profile-tone').value = profile.tone || 'neutral';
  $('conversation-profile-language').value = profile.language || 'auto';
  const container = $('conversation-profile-contexts');
  container.replaceChildren();
  (profile.context_entries || []).forEach(entry => container.append(createConversationContextEntry(entry)));
  $('conversation-profile-editor').hidden = false;
}

function collectConversationProfile() {
  const entries = [...document.querySelectorAll('#conversation-profile-contexts .profile-context-entry')];
  if (entries.length > 12) throw new Error('上下文最多 12 条');
  let total = 0;
  const contextEntries = entries.map(row => {
    const textValue = row.querySelector('.profile-context-text').value.trim();
    if (!textValue || textValue.length > 240
        || [...textValue].some(character => character.charCodeAt(0) < 32 && character !== '\t')) {
      throw new Error('每条上下文必须是 1–240 个可打印字符');
    }
    total += textValue.length;
    return {entry_id: row.dataset.entryId,
      kind: row.querySelector('.profile-context-kind').value, text: textValue};
  });
  if (total > 1200) throw new Error('上下文正文合计最多 1200 字符');
  const optionalName = id => {
    const value = $(id).value.trim();
    if (value.length > 40 || [...value].some(character => character.charCodeAt(0) < 32)) {
      throw new Error('称呼最多 40 个可打印字符');
    }
    return value || null;
  };
  return {assistant_name: optionalName('conversation-profile-assistant-name'),
    user_name: optionalName('conversation-profile-user-name'),
    response_style: $('conversation-profile-style').value,
    tone: $('conversation-profile-tone').value,
    language: $('conversation-profile-language').value,
    context_entries: contextEntries};
}

async function loadSnapshot(silent = false) {
  if ($('refresh').disabled) return;
  $('refresh').disabled = true;
  text('request-error', '请求状态：正在刷新…');
  try {
    const response = await fetch('/api/snapshot', { cache: 'no-store', headers: { 'X-Control-Token': token } });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    render(await response.json());
    $('connection-chip').className = 'status-chip online';
    $('connection-chip').querySelector('span').textContent = '本地已连接';
  } catch (error) {
    $('connection-chip').className = 'status-chip error';
    $('connection-chip').querySelector('span').textContent = '连接中断';
    text('request-error', `最近请求失败：${error.message}`);
    $('request-error').className = 'request-error';
    if (!silent) showToast(`刷新失败：${error.message}`, true);
  } finally {
    $('refresh').disabled = false;
  }
}

async function sendGoalAction(payload) {
  let requestId;
  try {
    requestId = payload.request_id;
    if (!requestId) {
      if (!globalThis.crypto?.randomUUID) throw new Error('secure_request_id_unavailable');
      requestId = globalThis.crypto.randomUUID().toLowerCase();
    }
  } catch (error) {
    recordOperation({ action: payload.action, target_id: payload.goal_id,
      status: 'not_submitted', error: error.message });
    return false;
  }
  const request = { ...payload, request_id: requestId };
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify(request)
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      const code = body.error || 'internal_error';
      recordOperation({ request_id: requestId, action: payload.action,
        target_id: payload.goal_id, status: 'failed', error: code });
      showToast(code, true);
      if (payload.action === 'goal_create' && code === 'invalid_request'
          && pendingCreate?.requestId === requestId) {
        pendingCreate.expired = true;
        pendingCreate.needsPreview = true;
        $('create-confirm-submit').disabled = true;
        $('confirmation-expiry').hidden = false;
        $('confirmation-expiry').textContent = '服务器拒绝了确认令牌；请重新预览后再提交。';
      }
      await loadSnapshot(true);
      return false;
    }
    const result = body.result || {};
    recordOperation({ request_id: result.request_id || requestId, action: result.action || payload.action,
      target_id: result.target_id || payload.goal_id, status: result.status || 'recorded',
      result: result.result ?? result.status, original_status: result.original_status,
      event_id: result.event_id, receipt_id: result.receipt_id,
      state: result.state, current_goal: result.state ? {
        status: result.state.goal_status, version: result.state.version
      } : null });
    showToast(`目标请求已记录：${result.status || 'recorded'}`);
    await loadSnapshot(true);
    return true;
  } catch {
    recordOperation({ request_id: requestId, action: payload.action, target_id: payload.goal_id,
      status: 'outcome_unknown', error: 'outcome_unknown' });
    showToast('请求结果未知；已刷新状态，请勿重复提交同一操作。', true);
    await loadSnapshot(true);
    return false;
  }
}

async function requestGoalCreatePreview(payload, requestedId) {
  const requestId = requestedId || (pendingCreate && sameGoalCreatePayload(pendingCreate.payload, payload)
    ? pendingCreate.requestId : globalThis.crypto?.randomUUID?.().toLowerCase());
  if (!requestId) {
    showToast('无法生成安全 request ID；未提交创建预览。', true);
    return null;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify({ action: 'goal_create_preview', request_id: requestId, ...payload })
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      showToast(body.error || 'invalid_request', true);
      return null;
    }
    const result = body.result || {};
    if (result.request_id !== requestId || typeof result.confirmation_token !== 'string'
        || !result.summary || !result.expires_at || !result.issued_at) {
      showToast('预览响应无效；未提交目标。', true);
      return null;
    }
    return result;
  } catch {
    showToast('预览结果未知；预览不会写入目标，请重新预览。', true);
    return null;
  }
}

function sameGoalCreatePayload(left, right) {
  return left && right && ['goal_id','title','kind','priority','max_cycles',
    'max_tool_calls','deadline_at'].every(key => left[key] === right[key]);
}

async function sendLifecycleAction(payload) {
  let requestId;
  try {
    if (!globalThis.crypto?.randomUUID) throw new Error('secure_request_id_unavailable');
    requestId = globalThis.crypto.randomUUID().toLowerCase();
  } catch (error) {
    recordOperation({ action: payload.action, target_id: payload.expected_run_id,
      status: 'not_submitted', error: error.message, receiptNamespace: 'lifecycle' });
    return;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify({ ...payload, request_id: requestId })
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      await loadSnapshot(true);
      const code = body.error || 'internal_error';
      const control = snapshot?.lifecycle?.control;
      const errorDetail = code === 'invalid_transition'
          && ['autonomy_pause','autonomy_resume'].includes(payload.action)
          && control?.command === 'stop' && control.run_id === payload.expected_run_id
        ? '已有停止请求；pause/resume 被拒绝，停止命令未被覆盖。'
        : null;
      recordOperation({ request_id: requestId, action: payload.action,
        target_id: payload.expected_run_id, status: 'failed', error: code,
        error_detail: errorDetail, receiptNamespace: 'lifecycle',
        current_lifecycle: lifecycleSummary(snapshot) });
      showToast(errorDetail || code, true);
      return;
    }
    const result = body.result || {};
    const isStop = payload.action === 'autonomy_stop';
    if (isStop && result.state === 'stop_requested') {
      pendingStop = { requestId, runId: payload.expected_run_id };
    }
    recordOperation({ request_id: result.request_id || requestId,
      action: result.action || payload.action, target_id: result.target_id || payload.expected_run_id,
      status: result.status || 'recorded', result: result.state, state: result.state,
      receipt_status: result.receipt_status || result.status,
      event_id: result.event_id, receipt_id: result.receipt_id,
      receiptNamespace: 'lifecycle', current_lifecycle: lifecycleSummary(snapshot) });
    if (isStop) showToast('停止已请求，receipt 已持久化；等待快照确认。');
    else showToast(`生命周期控制已记录：${result.status || 'recorded'}`);
    await loadSnapshot(true);
  } catch {
    if (payload.action === 'autonomy_stop') {
      pendingStop = { requestId, runId: payload.expected_run_id };
    }
    recordOperation({ request_id: requestId, action: payload.action,
      target_id: payload.expected_run_id, status: 'outcome_unknown',
      result: 'outcome_unknown', error: 'outcome_unknown',
      receiptNamespace: 'lifecycle' });
    showToast('生命周期请求结果未知；未自动重试，可按 request ID 核对回执。', true);
    await loadSnapshot(true);
  }
}

async function lookupLifecycleReceipt(requestId) {
  const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!canonicalUuid.test(requestId)) {
    recordOperation({ action: 'autonomy_receipt_lookup', receiptNamespace: 'lifecycle',
      request_id: requestId, found: false, target_id: null, status: null,
      result: null, event_id: null, receipt_id: null, current_lifecycle: null,
      error: 'invalid_request' });
    return;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify({ action: 'autonomy_receipt_lookup', request_id: requestId })
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      recordOperation({ action: 'autonomy_receipt_lookup', receiptNamespace: 'lifecycle',
        request_id: requestId, found: false, target_id: null, status: null,
        result: null, event_id: null, receipt_id: null, current_lifecycle: null,
        error: body.error || 'internal_error' });
      return;
    }
    const result = body.result || {};
    const detail = result.action === 'autonomy_stop' && result.current_lifecycle
      ? stopCompletionEvidence(result.current_lifecycle, result.target_id) : null;
    recordOperation({ action: result.action || 'autonomy_receipt_lookup',
      receiptNamespace: 'lifecycle', request_id: result.request_id || requestId,
      found: result.found, target_id: result.target_id, status: result.status,
      receipt_status: result.status, result: result.state, state: result.state,
      event_id: result.event_id, receipt_id: result.receipt_id,
      current_lifecycle: result.current_lifecycle,
      stop_verified: Boolean(detail), stop_detail: detail });
    if (result.found && result.action === 'autonomy_stop' && result.state === 'stop_requested' && !detail) {
      pendingStop = { requestId, runId: result.target_id };
    } else if (result.found === false && pendingStop?.requestId === requestId) {
      pendingStop = null;
    }
    await loadSnapshot(true);
  } catch {
    recordOperation({ action: 'autonomy_receipt_lookup', receiptNamespace: 'lifecycle',
      request_id: requestId, found: false, target_id: null, status: null,
      result: null, event_id: null, receipt_id: null, current_lifecycle: null,
      error: 'lookup_unavailable' });
  }
}

async function sendSupervisorAction(payload) {
  let requestId;
  try {
    if (!globalThis.crypto?.randomUUID) throw new Error('secure_request_id_unavailable');
    requestId = globalThis.crypto.randomUUID().toLowerCase();
  } catch (error) {
    recordOperation({ action: payload.action, target_id: payload.expected_run_id,
      status: 'not_submitted', error: error.message, receiptNamespace: 'supervisor' });
    return;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify({...payload, request_id: requestId})
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      await loadSnapshot(true);
      const code = body.error || 'internal_error';
      const current = supervisorSummary(snapshot);
      const stopped = current.control?.command === 'stop';
      const detail = code === 'invalid_transition' && stopped
        ? '观察器已有停止命令；静默/恢复请求被拒绝且未覆盖停止。' : null;
      recordOperation({request_id: requestId, action: payload.action,
        target_id: payload.expected_run_id, status: 'failed', error: code,
        error_detail: detail, receiptNamespace: 'supervisor', current_supervisor: current});
      showToast(detail || code, true);
      return;
    }
    const result = body.result || {};
    recordOperation({request_id: result.request_id || requestId,
      action: result.action || payload.action,
      target_id: result.target_id || payload.expected_run_id,
      status: result.status || 'recorded', result: result.state, state: result.state,
      receipt_status: result.receipt_status || result.status,
      event_id: result.event_id, receipt_id: result.receipt_id,
      receiptNamespace: 'supervisor', current_supervisor: supervisorSummary(snapshot)});
    showToast(payload.action === 'supervisor_pause'
      ? '观察静默请求已持久记录。' : '恢复观察请求已持久记录。');
    await loadSnapshot(true);
  } catch {
    recordOperation({request_id: requestId, action: payload.action,
      target_id: payload.expected_run_id, status: 'outcome_unknown',
      result: 'outcome_unknown', error: 'outcome_unknown', receiptNamespace: 'supervisor'});
    showToast('观察控制结果未知；未自动重试，可按 request ID 核对回执。', true);
    await loadSnapshot(true);
  }
}

async function lookupSupervisorReceipt(requestId) {
  const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!canonicalUuid.test(requestId)) {
    recordOperation({action: 'supervisor_receipt_lookup', receiptNamespace: 'supervisor',
      request_id: requestId, found: false, target_id: null, status: null,
      result: null, event_id: null, receipt_id: null, current_supervisor: null,
      error: 'invalid_request'});
    return;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({action: 'supervisor_receipt_lookup', request_id: requestId})
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      recordOperation({action: 'supervisor_receipt_lookup', receiptNamespace: 'supervisor',
        request_id: requestId, found: false, target_id: null, status: null,
        result: null, event_id: null, receipt_id: null, current_supervisor: null,
        error: body.error || 'internal_error'});
      return;
    }
    const result = body.result || {};
    recordOperation({action: result.action || 'supervisor_receipt_lookup',
      receiptNamespace: 'supervisor', request_id: result.request_id || requestId,
      found: result.found, target_id: result.target_id, status: result.status,
      receipt_status: result.status, result: result.state, state: result.state,
      event_id: result.event_id, receipt_id: result.receipt_id,
      current_supervisor: result.current_supervisor});
    await loadSnapshot(true);
  } catch {
    recordOperation({action: 'supervisor_receipt_lookup', receiptNamespace: 'supervisor',
      request_id: requestId, found: false, target_id: null, status: null,
      result: null, event_id: null, receipt_id: null, current_supervisor: null,
      error: 'lookup_unavailable'});
  }
}

async function submitObservationScope() {
  if (!Number.isInteger(observationScopeLoadedVersion)) return;
  let rules;
  try { rules = collectObservationScopeRules(); }
  catch (error) { showToast(error.message, true); return; }
  if (!window.confirm('保存后，新规则会在下一次前台采样前生效。确认保存观察范围？')) return;
  const requestId = crypto.randomUUID().toLowerCase();
  const payload = {action: 'observation_scope_update', request_id: requestId,
    expected_version: observationScopeLoadedVersion,
    default_action: $('observation-scope-default').value, rules, confirmed: true};
  $('observation-scope-save').disabled = true;
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify(payload)});
    const body = await response.json();
    if (!response.ok || !body.ok) {
      recordOperation({action: payload.action, receiptNamespace: 'observation_scope',
        request_id: requestId, target_id: 'foreground_scope', status: 'failed',
        error: body.error || 'internal_error', current_scope: snapshot?.lifecycle?.supervisor?.observation_scope});
      showToast(body.error || '范围保存失败', true);
      await loadSnapshot(true);
      return;
    }
    const result = body.result || {};
    observationScopeDirty = false;
    recordOperation({action: result.action || payload.action, receiptNamespace: 'observation_scope',
      request_id: result.request_id || requestId, target_id: 'foreground_scope',
      status: result.status || 'accepted', receipt_status: result.receipt_status,
      result: `v${result.new_version ?? 'unknown'}`, event_id: result.event_id,
      receipt_id: result.receipt_id, current_scope: snapshot?.lifecycle?.supervisor?.observation_scope});
    showToast('观察范围已持久保存，将在下一次采样前生效。');
    await loadSnapshot(true);
  } catch {
    recordOperation({action: payload.action, receiptNamespace: 'observation_scope',
      request_id: requestId, target_id: 'foreground_scope', status: 'outcome_unknown',
      error: 'outcome_unknown', current_scope: snapshot?.lifecycle?.supervisor?.observation_scope});
    showToast('范围保存结果未知；未自动重试，请按 request ID 核对。', true);
  } finally {
    $('observation-scope-save').disabled = !Number.isInteger(snapshot?.lifecycle?.supervisor?.observation_scope?.version);
  }
}

async function lookupObservationScopeReceipt(requestId) {
  const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!canonicalUuid.test(requestId)) {
    recordOperation({action: 'observation_scope_receipt_lookup', receiptNamespace: 'observation_scope',
      request_id: requestId, found: false, target_id: 'foreground_scope', status: null,
      error: 'invalid_request'});
    return;
  }
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({action: 'observation_scope_receipt_lookup', request_id: requestId})});
    const body = await response.json();
    if (!response.ok || !body.ok) throw new Error(body.error || 'internal_error');
    const result = body.result || {};
    recordOperation({action: result.action || 'observation_scope_receipt_lookup',
      receiptNamespace: 'observation_scope', request_id: result.request_id || requestId,
      found: result.found, target_id: 'foreground_scope', status: result.status,
      receipt_status: result.status, result: result.found ? `v${result.new_version}` : null,
      event_id: result.event_id, receipt_id: result.receipt_id,
      current_scope: result.current_scope});
    await loadSnapshot(true);
  } catch (error) {
    recordOperation({action: 'observation_scope_receipt_lookup', receiptNamespace: 'observation_scope',
      request_id: requestId, found: false, target_id: 'foreground_scope', status: null,
      error: error.message || 'lookup_unavailable'});
  }
}

async function loadConversationProfile(force = false) {
  if (conversationProfileDirty && !force
      && !window.confirm('当前有未保存的对话配置，确认重新加载并放弃这些编辑？')) return;
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({action: 'conversation_profile_read'})});
    const body = await response.json();
    if (!response.ok || !body.ok) throw new Error(body.error || 'internal_error');
    populateConversationProfileEditor(body.result);
  } catch (error) {
    showToast(`无法读取对话配置：${error.message}`, true);
  }
}

async function submitConversationProfile() {
  if (!conversationProfileLoaded || !Number.isInteger(conversationProfileLoaded.version)) return;
  let profile;
  try { profile = collectConversationProfile(); }
  catch (error) { showToast(error.message, true); return; }
  if (!window.confirm('确认把当前称呼、风格与上下文保存为用户批准的持久对话配置？')) return;
  const requestId = crypto.randomUUID().toLowerCase();
  const payload = {action: 'conversation_profile_update', request_id: requestId,
    expected_version: conversationProfileLoaded.version, profile, confirmed: true};
  $('conversation-profile-save').disabled = true;
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify(payload)});
    const body = await response.json();
    if (!response.ok || !body.ok) {
      recordOperation({action: payload.action, receiptNamespace: 'conversation_profile',
        request_id: requestId, target_id: 'conversation_profile', status: 'failed',
        error: body.error || 'internal_error', current_profile: snapshot?.conversation_profile});
      showToast(body.error || '对话配置保存失败', true);
      await loadSnapshot(true);
      return;
    }
    const result = body.result || {};
    conversationProfileDirty = false;
    recordOperation({action: result.action || payload.action,
      receiptNamespace: 'conversation_profile', request_id: result.request_id || requestId,
      target_id: 'conversation_profile', status: result.status || 'accepted',
      receipt_status: result.receipt_status, result: `v${result.new_version ?? 'unknown'}`,
      event_id: result.event_id, receipt_id: result.receipt_id,
      current_profile: snapshot?.conversation_profile});
    showToast('用户批准的对话配置已保存，下一条消息起生效。');
    await loadSnapshot(true);
    await loadConversationProfile(true);
  } catch {
    recordOperation({action: payload.action, receiptNamespace: 'conversation_profile',
      request_id: requestId, target_id: 'conversation_profile', status: 'outcome_unknown',
      error: 'outcome_unknown', current_profile: snapshot?.conversation_profile});
    showToast('配置保存结果未知；未自动重试，请按 request ID 核对。', true);
  } finally {
    $('conversation-profile-save').disabled = false;
  }
}

async function lookupConversationProfileReceipt(requestId) {
  const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!canonicalUuid.test(requestId)) {
    recordOperation({action: 'conversation_profile_receipt_lookup',
      receiptNamespace: 'conversation_profile', request_id: requestId,
      found: false, target_id: 'conversation_profile', status: null,
      error: 'invalid_request'});
    return;
  }
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({action: 'conversation_profile_receipt_lookup', request_id: requestId})});
    const body = await response.json();
    if (!response.ok || !body.ok) throw new Error(body.error || 'internal_error');
    const result = body.result || {};
    recordOperation({action: result.action || 'conversation_profile_receipt_lookup',
      receiptNamespace: 'conversation_profile', request_id: result.request_id || requestId,
      found: result.found, target_id: 'conversation_profile', status: result.status,
      receipt_status: result.status, result: result.found ? `v${result.new_version}` : null,
      event_id: result.event_id, receipt_id: result.receipt_id,
      current_profile: result.current_profile});
    await loadSnapshot(true);
  } catch (error) {
    recordOperation({action: 'conversation_profile_receipt_lookup',
      receiptNamespace: 'conversation_profile', request_id: requestId,
      found: false, target_id: 'conversation_profile', status: null,
      error: error.message || 'lookup_unavailable'});
  }
}

function suggestionQueueSummary(data = snapshot) {
  const queue = data?.suggestion_queue || {};
  return {quiet_active: Boolean(queue.quiet_active), quiet_until: queue.quiet_until ?? null,
    settings_version: queue.settings_version ?? null,
    presented_count: queue.presented_count ?? 0,
    queued_count: queue.queued_count ?? 0,
    hidden_backlog_count: queue.hidden_backlog_count ?? 0,
    snoozed_count: queue.snoozed_count ?? 0,
    rejected_count: queue.rejected_count ?? 0,
    feedback_summary: queue.feedback_summary || {useful_count: 0,
      not_useful_count: 0, rated_count: 0}};
}

async function sendSuggestionAction(payload) {
  const requestId = crypto.randomUUID().toLowerCase();
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({...payload, request_id: requestId})});
    const body = await response.json();
    if (!response.ok || !body.ok) {
      recordOperation({action: payload.action, receiptNamespace: 'suggestion',
        request_id: requestId, target_id: payload.candidate_id || 'suggestion_settings',
        status: 'failed', error: body.error || 'internal_error',
        current_suggestion_queue: suggestionQueueSummary()});
      showToast(body.error || '建议控制失败', true);
      await loadSnapshot(true);
      return;
    }
    const result = body.result || {};
    recordOperation({action: result.action || payload.action, receiptNamespace: 'suggestion',
      request_id: result.request_id || requestId,
      target_id: result.candidate_id || 'suggestion_settings',
      status: result.status || 'accepted', receipt_status: result.receipt_status,
      result: result.state, event_id: result.event_id, receipt_id: result.receipt_id,
      current_suggestion_queue: suggestionQueueSummary()});
    const labels = {suggestion_snooze: '建议已暂缓。', suggestion_reject: '此版本建议已拒绝。',
      suggestion_feedback: '你的建议评价已记录。',
      suggestion_quiet: '建议呈现已进入静默。', suggestion_quiet_clear: '建议静默已解除。'};
    showToast(labels[payload.action] || '建议控制已记录。');
    await loadSnapshot(true);
  } catch {
    recordOperation({action: payload.action, receiptNamespace: 'suggestion',
      request_id: requestId, target_id: payload.candidate_id || 'suggestion_settings',
      status: 'outcome_unknown', error: 'outcome_unknown',
      current_suggestion_queue: suggestionQueueSummary()});
    showToast('建议控制结果未知；未自动重试，请按 request ID 核对。', true);
  }
}

async function lookupSuggestionReceipt(requestId) {
  const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!canonicalUuid.test(requestId)) {
    recordOperation({action: 'suggestion_receipt_lookup', receiptNamespace: 'suggestion',
      request_id: requestId, found: false, target_id: 'suggestion_settings',
      status: null, error: 'invalid_request'});
    return;
  }
  try {
    const response = await fetch('/api/action', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Control-Token': token},
      body: JSON.stringify({action: 'suggestion_receipt_lookup', request_id: requestId})});
    const body = await response.json();
    if (!response.ok || !body.ok) throw new Error(body.error || 'internal_error');
    const result = body.result || {};
    recordOperation({action: result.action || 'suggestion_receipt_lookup',
      receiptNamespace: 'suggestion', request_id: result.request_id || requestId,
      found: result.found, target_id: result.candidate_id || 'suggestion_settings',
      status: result.status, receipt_status: result.status, result: result.state,
      event_id: result.event_id, receipt_id: result.receipt_id,
      current_suggestion_queue: suggestionQueueSummary()});
    await loadSnapshot(true);
  } catch (error) {
    recordOperation({action: 'suggestion_receipt_lookup', receiptNamespace: 'suggestion',
      request_id: requestId, found: false, target_id: 'suggestion_settings',
      status: null, error: error.message || 'lookup_unavailable'});
  }
}

async function lookupGoalReceipt(requestId) {
  const canonicalUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!canonicalUuid.test(requestId)) {
    recordOperation({ action: 'goal_receipt_lookup', request_id: requestId,
      found: false, target_id: null, result: null, status: null, event_id: null,
      current_goal: null, error: 'invalid_request' });
    return;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Control-Token': token },
      body: JSON.stringify({ action: 'goal_receipt_lookup', request_id: requestId })
    });
    const body = await response.json();
    if (!response.ok || !body.ok) {
      recordOperation({ action: 'goal_receipt_lookup', request_id: requestId,
        found: false, target_id: null, result: null, status: null, event_id: null,
        current_goal: null, error: body.error || 'internal_error' });
      return;
    }
    const result = body.result || {};
    recordOperation({ action: result.action || 'goal_receipt_lookup',
      request_id: result.request_id || requestId, found: result.found,
      target_id: result.target_id, result: result.result, status: result.status,
      receipt_status: result.status, event_id: result.event_id,
      current_goal: result.current_goal });
    await loadSnapshot(true);
  } catch {
    recordOperation({ action: 'goal_receipt_lookup', request_id: requestId,
      found: false, target_id: null, result: null, status: null, event_id: null,
      current_goal: null, error: 'lookup_unavailable' });
  }
}

function clearCreatePreview() {
  $('create-preview').hidden = true;
  $('create-confirm').checked = false;
  $('create-confirm-submit').disabled = true;
  $('confirmation-expiry').hidden = true;
  $('confirmation-expiry').textContent = '';
  $('create-summary').replaceChildren();
  pendingCreate = null;
}

function refreshCreateConfirmationExpiry() {
  if (!pendingCreate) return;
  const expiresAt = Date.parse(pendingCreate.expiresAt);
  const seconds = Number.isFinite(expiresAt) ? Math.max(0, Math.ceil((expiresAt - Date.now()) / 1000)) : 0;
  const expiry = $('confirmation-expiry');
  expiry.hidden = false;
  if (pendingCreate.needsPreview) {
    expiry.textContent = '请重新预览以获取新的服务器确认令牌。';
    $('create-confirm-submit').disabled = true;
    return;
  }
  if (seconds <= 0) {
    expiry.textContent = '服务器确认令牌已过期；请重新预览以签发新令牌。';
    $('create-confirm-submit').disabled = true;
    pendingCreate.expired = true;
    return;
  }
  expiry.textContent = `服务器签发，有效期 60 秒；截止 ${new Date(expiresAt).toLocaleString('zh-CN')}；本地显示剩余 ${seconds} 秒（服务器时间校验为准）。`;
  pendingCreate.expired = false;
  $('create-confirm-submit').disabled = !$('create-confirm').checked;
}

let pendingCreate = null;
let createFormRevision = 0;
const createForm = $('goal-form');
let createFormEdited = false;
function buildChatGoalDraft(value, kind = 'user_task') {
  if (typeof value !== 'string' || !value.trim() || value.length > 500) return null;
  if (!['user_task', 'note'].includes(kind)) return null;
  const id = `chat-${crypto.randomUUID()}`;
  if (!/^chat-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id)) return null;
  return { title: value, goal_id: id, kind, priority: '80',
    max_cycles: '5', max_tool_calls: '1', deadline_at: '' };
}
function applyChatGoalDraft(draft) {
  if (!draft) return false;
  createFormRevision += 1;
  clearCreatePreview();
  createForm.elements.namedItem('request_id').value = '';
  Object.entries(draft).forEach(([name, value]) => { createForm.elements.namedItem(name).value = value; });
  $('suggestion-draft-note').hidden = true;
  $('chat-goal-overwrite').hidden = true;
  pendingChatGoalDraft = null;
  createFormEdited = false;
  createForm.scrollIntoView({ behavior: 'smooth', block: 'start' });
  createForm.elements.namedItem('title').focus({ preventScroll: true });
  showToast('已填入可编辑草案；请预览并明确确认后创建');
  return true;
}
function requestChatGoalDraft(value, kind = 'user_task') {
  const draft = buildChatGoalDraft(value, kind);
  if (!draft) {
    showToast(typeof value === 'string' && value.length > 500
      ? '消息超过 500 个字符，未填入草案。' : '消息不能为空，未填入草案。', true);
    return false;
  }
  if (createFormEdited) {
    pendingChatGoalDraft = draft;
    $('chat-goal-overwrite').hidden = false;
    $('chat-goal-overwrite').scrollIntoView({ behavior: 'smooth', block: 'center' });
    return true;
  }
  return applyChatGoalDraft(draft);
}
function confirmChatGoalDraftOverwrite() {
  if (pendingChatGoalDraft) applyChatGoalDraft(pendingChatGoalDraft);
}
function cancelChatGoalDraftOverwrite() {
  pendingChatGoalDraft = null;
  $('chat-goal-overwrite').hidden = true;
}
function addUserMessageGoalDraftButton(row, messageText) {
  const button = el('button', 'secondary', '填入目标草案');
  button.type = 'button';
  button.addEventListener('click', () => requestChatGoalDraft(messageText));
  row.append(button);
  const noteButton = el('button', 'secondary', '保存为笔记任务草案');
  noteButton.type = 'button';
  noteButton.addEventListener('click', () => requestChatGoalDraft(messageText, 'note'));
  row.append(noteButton);
}
$('chat-goal-overwrite-yes').addEventListener('click', confirmChatGoalDraftOverwrite);
$('chat-goal-overwrite-no').addEventListener('click', cancelChatGoalDraftOverwrite);
$('conversation-goal-draft').addEventListener('click', () => requestChatGoalDraft($('conversation-input').value));
$('conversation-note-draft').addEventListener('click', () => requestChatGoalDraft($('conversation-input').value, 'note'));
function invalidateCreatePreviewForFieldChange(event) {
  if (event.target.id === 'create-confirm') return;
  createFormRevision += 1;
  createFormEdited = true;
  if (pendingCreate && event.target.id !== 'create-request-id') $('create-request-id').value = '';
  clearCreatePreview();
}
createForm.addEventListener('input', invalidateCreatePreviewForFieldChange);
createForm.addEventListener('change', invalidateCreatePreviewForFieldChange);
createForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const submittedRevision = createFormRevision;
  const values = Object.fromEntries(new FormData(event.currentTarget));
  const requestedId = values.request_id.trim();
  delete values.request_id;
  if (requestedId && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(requestedId)) {
    recordOperation({ action: 'goal_create_preview', target_id: values.goal_id,
      status: 'not_submitted', error: 'invalid_request' });
    return;
  }
  ['priority','max_cycles','max_tool_calls'].forEach(key => { values[key] = Number(values[key]); });
  if (!/^[A-Za-z0-9._-]{1,128}$/.test(values.goal_id) || !values.title.trim()
      || values.title.length > 500 || !Number.isInteger(values.priority) || values.priority < 0 || values.priority > 100
      || !Number.isInteger(values.max_cycles) || values.max_cycles < 1 || values.max_cycles > 10
      || !Number.isInteger(values.max_tool_calls) || values.max_tool_calls < 0 || values.max_tool_calls > 5) {
    recordOperation({ action: 'goal_create', target_id: values.goal_id, status: 'not_submitted', error: 'invalid_request' });
    return;
  }
  let deadlineAt = null;
  if (values.deadline_at) {
    const due = new Date(values.deadline_at);
    const delta = due.getTime() - Date.now();
    if (!Number.isFinite(delta) || delta < 5 * 60_000 || delta > 30 * 24 * 60 * 60_000) {
      recordOperation({ action: 'goal_create', target_id: values.goal_id, status: 'not_submitted', error: 'invalid_request' });
      return;
    }
    deadlineAt = due.toISOString().replace('Z', '+00:00')
      .replace(/\.(\d{3})\+00:00$/, (_match, millis) => `.${millis}000+00:00`);
  }
  const normalized = { goal_id: values.goal_id, title: values.title, kind: values.kind,
    priority: values.priority, max_cycles: values.max_cycles,
    max_tool_calls: values.max_tool_calls, deadline_at: deadlineAt };
  const preview = await requestGoalCreatePreview(normalized, requestedId);
  if (!preview) return;
  if (submittedRevision !== createFormRevision) {
    showToast('预览期间字段已变化；请重新预览当前内容。', true);
    return;
  }
  $('create-request-id').value = preview.request_id;
  pendingCreate = { payload: preview.summary, requestId: preview.request_id,
    confirmationToken: preview.confirmation_token, issuedAt: preview.issued_at,
    expiresAt: preview.expires_at, expired: false };
  const summary = $('create-summary');
  summary.replaceChildren();
  const confirmedSummary = preview.summary;
  const details = [['request ID', preview.request_id], ['目标 ID', confirmedSummary.goal_id], ['标题', confirmedSummary.title], ['类型', confirmedSummary.kind],
    ['优先级', confirmedSummary.priority], ['认知周期预算', confirmedSummary.max_cycles],
    ['工具调用预算', confirmedSummary.max_tool_calls], ['截止时间', confirmedSummary.deadline_at ?? 'null']];
  details.forEach(([label, value]) => {
    summary.append(el('dt', '', label), el('dd', '', String(value)));
  });
  $('create-confirm').checked = false;
  $('create-confirm-submit').disabled = true;
  $('create-preview').hidden = false;
  refreshCreateConfirmationExpiry();
});

$('create-confirm').addEventListener('change', (event) => {
  $('create-confirm-submit').disabled = !event.currentTarget.checked || !pendingCreate;
});
$('create-confirm-submit').addEventListener('click', async () => {
  if (!pendingCreate || pendingCreate.expired || !$('create-confirm').checked) return;
  const { payload, confirmationToken, requestId } = pendingCreate;
  const ok = await sendGoalAction({ action: 'goal_create', ...payload,
    request_id: requestId, confirmation_token: confirmationToken, confirmed: true });
  if (ok && pendingCreate?.requestId === requestId) {
    createForm.reset();
    createFormEdited = false;
    $('suggestion-draft-note').hidden = true;
    clearCreatePreview();
  }
});

$('receipt-lookup-form').addEventListener('submit', event => {
  event.preventDefault();
  lookupGoalReceipt($('receipt-request-id').value.trim());
});

$('lifecycle-receipt-lookup-form').addEventListener('submit', event => {
  event.preventDefault();
  lookupLifecycleReceipt($('lifecycle-receipt-request-id').value.trim());
});

$('supervisor-receipt-lookup-form').addEventListener('submit', event => {
  event.preventDefault();
  lookupSupervisorReceipt($('supervisor-receipt-request-id').value.trim());
});

$('observation-scope-default').addEventListener('change', () => { observationScopeDirty = true; });
$('observation-scope-rules').addEventListener('input', () => { observationScopeDirty = true; });
$('observation-scope-rules').addEventListener('change', () => { observationScopeDirty = true; });
$('observation-scope-rules').addEventListener('click', event => {
  const remove = event.target.closest('.scope-rule-remove');
  if (!remove) return;
  remove.closest('.scope-rule').remove();
  observationScopeDirty = true;
});
$('observation-scope-add').addEventListener('click', () => {
  const container = $('observation-scope-rules');
  if (container.children.length >= 40) { showToast('规则最多 40 条。', true); return; }
  container.append(createObservationScopeRule());
  observationScopeDirty = true;
});
$('observation-scope-save').addEventListener('click', submitObservationScope);
$('observation-scope-receipt-form').addEventListener('submit', event => {
  event.preventDefault();
  lookupObservationScopeReceipt($('observation-scope-receipt-id').value.trim());
});

$('conversation-profile-load').addEventListener('click', () => loadConversationProfile());
$('conversation-profile-editor').addEventListener('input', () => { conversationProfileDirty = true; });
$('conversation-profile-editor').addEventListener('change', () => { conversationProfileDirty = true; });
$('conversation-profile-contexts').addEventListener('click', event => {
  const remove = event.target.closest('.profile-context-remove');
  if (!remove) return;
  remove.closest('.profile-context-entry').remove();
  conversationProfileDirty = true;
});
$('conversation-profile-add-context').addEventListener('click', () => {
  const container = $('conversation-profile-contexts');
  if (container.children.length >= 12) { showToast('上下文最多 12 条。', true); return; }
  container.append(createConversationContextEntry());
  conversationProfileDirty = true;
});
$('conversation-profile-save').addEventListener('click', submitConversationProfile);
$('conversation-profile-close').addEventListener('click', () => {
  $('conversation-profile-editor').hidden = true;
});
$('conversation-profile-receipt-form').addEventListener('submit', event => {
  event.preventDefault();
  lookupConversationProfileReceipt($('conversation-profile-receipt-id').value.trim());
});

document.querySelectorAll('[data-suggestion-quiet-seconds]').forEach(button => {
  button.addEventListener('click', () => {
    const version = snapshot?.suggestion_queue?.settings_version;
    const duration = Number(button.dataset.suggestionQuietSeconds);
    if (!Number.isInteger(version) || ![3600, 28800, 86400].includes(duration)) return;
    sendSuggestionAction({action: 'suggestion_quiet', expected_version: version,
      duration_seconds: duration});
  });
});
$('suggestion-quiet-clear').addEventListener('click', () => {
  const version = snapshot?.suggestion_queue?.settings_version;
  if (!Number.isInteger(version)) return;
  sendSuggestionAction({action: 'suggestion_quiet_clear', expected_version: version});
});
$('suggestion-receipt-form').addEventListener('submit', event => {
  event.preventDefault();
  lookupSuggestionReceipt($('suggestion-receipt-id').value.trim());
});

document.querySelectorAll('[data-lifecycle-action]').forEach(button => {
  button.addEventListener('click', async () => {
    const run = snapshot?.lifecycle?.run || {};
    const lease = snapshot?.lifecycle?.lease || {};
    const runId = run.run_id;
    const status = run.status;
    if (!runId || !['running','paused'].includes(status)
        || !lease.active || lease.run_id !== runId) {
      showToast('当前快照缺少活动且匹配的生命周期 run/lease；未提交。', true);
      return;
    }
    const action = button.dataset.lifecycleAction;
    if ((action === 'autonomy_pause' && status !== 'running')
        || (action === 'autonomy_resume' && status !== 'paused')) return;
    if (action === 'autonomy_stop') {
      const expected = `STOP ${runId}`;
      const entered = window.prompt(`停止会异步请求 lifecycle 及 worker 退出。请输入精确文本：\n${expected}`);
      if (entered !== expected) {
        recordOperation({ action, target_id: runId, status: 'not_submitted',
          error: entered === null ? 'confirmation_cancelled' : 'confirmation_mismatch',
          receiptNamespace: 'lifecycle' });
        return;
      }
    }
    await sendLifecycleAction({ action, expected_run_id: runId,
      expected_status: status,
      ...(action === 'autonomy_stop' ? { confirmation: `STOP ${runId}` } : {}) });
  });
});

document.querySelectorAll('[data-supervisor-action]').forEach(button => {
  button.addEventListener('click', async () => {
    const supervisor = snapshot?.lifecycle?.supervisor || {};
    const run = supervisor.run || {};
    const lease = supervisor.lease || {};
    const runId = run.run_id;
    const status = run.status;
    if (!runId || !['monitoring','paused'].includes(status)
        || !lease.active || lease.run_id !== runId) {
      showToast('当前快照缺少活动且匹配的观察器 run/lease；未提交。', true);
      return;
    }
    const action = button.dataset.supervisorAction;
    if ((action === 'supervisor_pause' && status !== 'monitoring')
        || (action === 'supervisor_resume' && status !== 'paused')) return;
    await sendSupervisorAction({action, expected_run_id: runId, expected_status: status});
  });
});

$('goal-filters').addEventListener('click', (event) => {
  if (!event.target.dataset.filter) return;
  goalFilter = event.target.dataset.filter;
  document.querySelectorAll('#goal-filters button').forEach(button => button.classList.toggle('active', button === event.target));
  renderGoals(snapshot?.goals || []);
});

$('refresh').addEventListener('click', () => loadSnapshot());
setInterval(() => { if ($('auto-refresh').checked || pendingStop) loadSnapshot(true); }, 3000);
setInterval(refreshCreateConfirmationExpiry, 1000);
setInterval(() => { text('clock', new Date().toLocaleTimeString('zh-CN', { hour12: false })); }, 1000);

function conversationHeaders(post = false) {
  return { 'X-Control-Token': token, ...(post ? { 'Content-Type': 'application/json' } : {}) };
}

function renderConversationMessages(messages) {
  const transcript = $('conversation-transcript');
  transcript.replaceChildren();
  (Array.isArray(messages) ? messages : []).forEach(message => {
    if (!message || !['user', 'assistant'].includes(message.role) || typeof message.text !== 'string') return;
    const row = document.createElement('article');
    row.className = `conversation-message ${message.role}`;
    const label = document.createElement('strong');
    label.textContent = message.role === 'user' ? '你' : '本机模型';
    const body = document.createElement('p');
    body.textContent = message.text;
    row.append(label, body);
    if (message.role === 'user') addUserMessageGoalDraftButton(row, message.text);
    transcript.append(row);
  });
  transcript.scrollTop = transcript.scrollHeight;
}

function conversationCode(response, data) {
  const code = data?.error?.code;
  if (response.status === 403) return 'invalid_token';
  return typeof code === 'string' ? code : 'service_unavailable';
}

function conversationNote(code) {
  return ({ service_paused: '生命周期已暂停；会话历史暂时保留。',
    service_stopped: '生命周期已停止；会话内容已清除。',
    service_unavailable: '本地对话服务暂不可用，请检查 run、租约和服务状态。',
    lifecycle_unavailable: '无法验证生命周期状态，对话已关闭。',
    request_timeout: '模型调用超时；底层调用退出前服务保持不可用。',
    session_busy: '当前会话正在处理另一项请求。',
    rate_limited: '已达到短时生成次数上限。',
    reset_rate_limited: '清空次数已达到短时上限。',
    session_expired: '会话已过期，正在读取新的空会话。',
    model_unavailable: '批准的本机模型端点不可用。' }[code] || `状态：${code || 'ready'}`);
}

function updateConversationControls(status, lastErrorCode = null) {
  const run = snapshot?.lifecycle?.run || {};
  const lease = snapshot?.lifecycle?.lease || {};
  const lifecycleReady = run.status === 'running' && activeLease(lease) && lease.run_id === run.run_id;
  const ready = lifecycleReady && status === 'ready' && !conversationBusy;
  $('conversation-send').disabled = !ready;
  $('conversation-reset').disabled = !lifecycleReady || conversationBusy;
  $('conversation-cancel').disabled = !conversationActiveRequestId;
  $('conversation-status').textContent = status || 'unavailable';
  $('conversation-note').textContent = lifecycleReady
    ? conversationNote(lastErrorCode || status)
    : '仅在 autonomy run 与匹配租约有效时开放；内容只保留在此进程内存中。';
}

async function refreshConversation() {
  try {
    const [messagesResponse, statusResponse] = await Promise.all([
      fetch('/api/conversation', { cache: 'no-store', headers: conversationHeaders() }),
      fetch('/api/conversation/status', { cache: 'no-store', headers: conversationHeaders() })
    ]);
    const [messagesData, statusData] = await Promise.all([messagesResponse.json(), statusResponse.json()]);
    if (!messagesResponse.ok || !messagesData.ok) {
      const code = conversationCode(messagesResponse, messagesData);
      updateConversationControls(code);
      if (code === 'session_expired') conversationSessionId = null;
      return;
    }
    const result = messagesData.result;
    if (conversationSessionId && conversationSessionId !== result.session_id) $('conversation-input').value = '';
    conversationSessionId = result.session_id;
    renderConversationMessages(result.messages);
    updateConversationControls(statusResponse.ok && statusData.ok ? statusData.result.status : 'service_unavailable',
      statusResponse.ok && statusData.ok ? statusData.result.last_error_code : null);
  } catch (_error) {
    updateConversationControls('service_unavailable');
  }
}

async function postConversation(path, payload) {
  const response = await fetch(path, { method: 'POST', cache: 'no-store',
    headers: conversationHeaders(true), body: JSON.stringify(payload) });
  const data = await response.json();
  if (!response.ok || !data.ok) throw new Error(conversationCode(response, data));
  return data.result;
}

$('conversation-form').addEventListener('submit', async event => {
  event.preventDefault();
  const input = $('conversation-input');
  const value = input.value;
  if (!value || !conversationSessionId || conversationBusy) return;
  conversationBusy = true;
  conversationActiveRequestId = crypto.randomUUID();
  updateConversationControls('generating');
  try {
    await postConversation('/api/conversation/turn', { session_id: conversationSessionId,
      request_id: conversationActiveRequestId, text: value });
    input.value = '';
    await refreshConversation();
  } catch (error) {
    updateConversationControls(error.message);
  } finally {
    conversationActiveRequestId = null;
    conversationBusy = false;
    await refreshConversation();
  }
});

$('conversation-cancel').addEventListener('click', async () => {
  if (!conversationSessionId || !conversationActiveRequestId) return;
  const requestId = conversationActiveRequestId;
  try {
    const result = await postConversation('/api/conversation/cancel', {
      session_id: conversationSessionId, request_id: requestId });
    $('conversation-note').textContent = `取消状态：${result.status}`;
  } catch (error) { $('conversation-note').textContent = conversationNote(error.message); }
});

$('conversation-reset').addEventListener('click', async () => {
  if (!conversationSessionId || conversationBusy) return;
  try {
    const result = await postConversation('/api/conversation/reset', {
      session_id: conversationSessionId, request_id: crypto.randomUUID() });
    conversationSessionId = result.session_id;
    $('conversation-input').value = '';
    renderConversationMessages([]);
    await refreshConversation();
  } catch (error) { $('conversation-note').textContent = conversationNote(error.message); }
});

setInterval(() => {
  if (snapshot?.lifecycle?.run?.status === 'running') refreshConversation();
}, 5000);
loadSnapshot();
refreshConversation();
