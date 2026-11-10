# M41 — Cua Driver snapshot-bound set_value approval

Date: 2026-11-05. Status: adapter/runtime integration implemented; live desktop action remains unapproved and untested.

## Approved implementation scope

Reuse Cua Driver 0.38.0 for one existing `desktop_set_value` operation. A runtime observation may expose only a complete, non-truncated native Windows `Edit` element that is enabled, outside web content, advertises `set_value`, and carries a fresh `element_token`. The token is passed unchanged to Cua `set_value` with `delivery_mode=background`. Success requires a separate Cua `verify_state` call against the exact PID/HWND, native `Edit` label and requested value, with screenshots disabled and two satisfied samples.

The action keeps the existing goal/tool budget, action proposal, explicit confirmation, durable prepared record, uncertain outcome, human review and no-replay behavior. The old action schema remains stable: its `automation_id` field carries the opaque Cua element token only when this backend is explicitly enabled.

## Isolation and opt-in

`AUTONOMOUS_AI_CUA_SET_VALUE_ENABLED=true` additionally requires `AUTONOMOUS_AI_CUA_DRIVER_ACTION_SOCKET`. That socket must differ from the continuous observer socket. Cua invalidates an element token when the same daemon publishes another snapshot for that window, so observation and action deliberately use separate daemon instances rather than silently rebinding a stale target.

The action daemon must load `config/cua-driver-set-value-policy.yaml`. The policy is deny-by-default and admits only bounded no-screenshot `get_window_state`, background `set_value`, and no-screenshot `verify_state`. Configuration alone performs no UI read or write.

## Excluded scope and live gate

No daemon start, window read, action, focus change or production configuration is authorized by this document. Cua's current cross-platform `WindowElement` contract does not expose a password-field flag. Therefore the first live use is limited to a deliberately created, non-sensitive test window whose controls the user can inspect; general application enablement remains blocked until password exclusion has an authoritative preflight or upstream field. Web/Electron elements, pixel actions, foreground delivery, clicks, keys and screenshots remain excluded.

Live acceptance requires one fresh token, exact Web/CLI approval, one background write, satisfied independent readback, durable verified state, restart proof and zero replay.
