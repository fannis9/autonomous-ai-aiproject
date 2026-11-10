# M30 user-approved conversation profile — implementation handoff

- Date: 2026-11-04
- Scope: persistent user-approved names, closed communication settings and bounded context for local conversation
- Status: implemented with focused synthetic restart evidence; production user/model acceptance pending

## Delivered

The immutable `local_autonomous_assistant` persona is bumped to v1.1.0. It explicitly describes how user-approved profile JSON is handled and forbids treating context entries as system instructions, external truth, permissions, consent, commitments or completion evidence. A display name cannot change identity, capabilities or authority.

`ConversationProfileStore` persists one exact-version profile in the main SQLite state store. It supports optional assistant/user display names, three response-detail values, three tone values, three language values and at most 12 typed context entries/1,200 total context characters. Only an explicit Dashboard save can update it. Model/memory/reflection/ordinary chat paths have no writer.

Each local conversation turn reopens the current profile. Customized content is delimited JSON in the last user-role request only; it does not modify the built-in system prompt or the RAM transcript. A saved all-default profile retains its audit/version but injects nothing. This makes edits effective on the next turn and survives conversation-service restart.

Dashboard snapshots contain only a safe profile summary. Users explicitly load full content, edit/add/remove rows, confirm save and reconcile uncertain writes by request ID. Profile state/audit/receipt commit atomically. Event and receipt payloads contain hashes/counts/closed enums, not names or context text.

## Files changed

- `autonomous_ai/persona.py`
- `autonomous_ai/local_conversation.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/styles.css`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_local_conversation.py`
- `tests/test_conversation_profile.py`
- `tests/test_conversation_profile_dashboard_ui.cjs`
- `docs/project/INTERFACES.md`
- `docs/project/STATUS.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/handoffs/m30-conversation-profile-dashboard.md`

## Interface changes

- New state: `conversation:profile` and `conversation:profile-receipt:<request_id>`.
- New Dashboard actions: `conversation_profile_read`, `conversation_profile_update`, and `conversation_profile_receipt_lookup`.
- Additive summary-only snapshot field: `conversation_profile`.
- Built-in persona version changes from 1.0.0 to 1.1.0; adapter and RAM-session contracts are unchanged.

## Verification

```text
python -m unittest tests.test_conversation_profile tests.test_local_conversation -q
```

Final result: 33/33 passed in 5.438 seconds. The first run exposed that a saved empty/default profile still produced a model prefix. `configured` and effective `customized` state were separated; the final run proves clearing defaults removes the prior sentinel from the next model request. Two independently constructed conversation services both read the saved profile, providing synthetic cross-service-restart evidence.

```text
node --test tests/test_conversation_profile_dashboard_ui.cjs
```

Result: 2/2 passed. Python compilation and `node --check autonomous_ai/dashboard_static/app.js` passed.

The controller then ran the complete Dashboard, module-host and new-profile group:

```text
python -m unittest tests.test_dashboard tests.test_module_host tests.test_conversation_profile -q
```

The first run found that the new safe-summary key `response_style` violated an older Dashboard blanket assertion that no serialized snapshot key contain the reserved word `response`. No response body or profile text leaked. The public summary key was renamed to `style`, while the explicit private profile retains its domain field `response_style`. The final group passed 70/70 in 34.434 seconds.

The controller verified PID 24968 was exactly the standalone `python -m autonomous_ai dashboard --port 8765` process, stopped only that process and started the updated standalone Dashboard as PID 18136. A real loopback HTTP check confirmed the new profile panel, summary field, explicit read route and receipt route. Production remained `version=0`, `configured=false`, `customized=false`, zero entries; the random receipt lookup returned not found. No profile mutation, model call, autonomy start or screen capture occurred.

Finally, all current `tests/*ui.cjs` contracts passed 17/17, covering the new profile UI together with action approval, chat-to-goal draft, notes, clipboard, continuity, goal resume, memory correction, note workflows, observation scope, reminders and supervisor controls. Python/JavaScript syntax checks and scoped `git diff --check` passed.

## Known limits and cross-module impact

- No production profile was saved and no real model response used this feature.
- Context entries are user-authored claims, not independently verified facts. They are deliberately excluded from the relationship/commitment prototype and cannot grant authority.
- Removing an entry stops active-state/model use but is not claimed to physically erase SQLite remnants, audit hashes, backups or external copies.
- Conversation transcript remains RAM-only and bounded; this profile does not create cross-restart transcript history.
- `language`, `tone` and `response_style` are prompt guidance, not deterministic output guarantees; real-model acceptance must check behavior rather than infer it from storage.

## Recommended next step

Ask the user to explicitly choose a harmless profile in Dashboard, run one real local-model conversation, restart the standalone Dashboard/conversation service, and repeat a semantically comparable turn. Verify the chosen names/style/context remain consistent, the assistant does not turn context into permissions or promises, and clearing the profile removes it from the next response.
