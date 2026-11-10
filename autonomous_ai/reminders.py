"""Explicit one-shot reminders and undated todos; no model or external delivery."""

from __future__ import annotations

import hashlib
import json
import math
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import UUID, uuid4

from .store import IdempotencyConflict, StateSnapshotConflict, StateVersionConflict

REMINDER_ERROR_CODES = frozenset({
    "reminder_invalid_request", "reminder_confirmation_required", "reminder_invalid_due",
    "reminder_not_found", "reminder_version_conflict", "reminder_invalid_transition",
    "reminder_request_conflict", "reminder_invalid_record",
})
_STATUSES = {"scheduled", "fired", "acknowledged", "cancelled"}
_RECORD_FIELDS = {"schema_version", "reminder_id", "title", "due_at", "status", "created_at",
                  "fired_at", "acknowledged_at", "cancelled_at"}
_PARENT_KEYS = ("autonomy:run", "autonomy:control", "autonomy:lease")


class ReminderError(ValueError):
    def __init__(self, code: str):
        if code not in REMINDER_ERROR_CODES:
            raise ValueError("unknown reminder error code")
        self.code = code
        super().__init__(code)


def _uuid(value: Any) -> str:
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError):
        raise ReminderError("reminder_invalid_request") from None
    return value


def _utc(value: Any, *, code: str = "reminder_invalid_due") -> datetime:
    try:
        if isinstance(value, str):
            if not 1 <= len(value) <= 40 or not value.isascii():
                raise ValueError
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except (ValueError, OverflowError, TypeError):
        raise ReminderError(code) from None


def _creation(reminder_id: Any, title: Any, due_at: Any) -> dict[str, Any]:
    _uuid(reminder_id)
    if not isinstance(title, str) or not 1 <= len(title) <= 300 or not title.strip() or "\0" in title:
        raise ReminderError("reminder_invalid_request")
    try:
        title.encode("utf-8")
    except UnicodeError:
        raise ReminderError("reminder_invalid_request") from None
    return {"reminder_id": reminder_id, "title": title,
            "due_at": _utc(due_at).isoformat() if due_at is not None else None}


def validate_reminder_creation(reminder_id: str, title: str, due_at: Any, *,
                               now: datetime | None = None) -> dict[str, Any]:
    """Pure preview validation/normalization; no connection, file or state changes."""
    result = _creation(reminder_id, title, due_at)
    if result["due_at"] is not None:
        current = _utc(now if now is not None else datetime.now(timezone.utc))
        due = _utc(result["due_at"])
        if not current < due <= current + timedelta(days=365):
            raise ReminderError("reminder_invalid_due")
    return result


class ReminderRepository:
    def __init__(self, store: object, clock: Callable[[], datetime] | None = None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _now(self) -> datetime:
        return _utc(self.clock(), code="reminder_invalid_request")

    @staticmethod
    def _validate_record(value: Any, reminder_id: str) -> dict[str, Any]:
        try:
            if (not isinstance(value, dict) or set(value) != _RECORD_FIELDS
                    or type(value["schema_version"]) is not int or value["schema_version"] != 1
                    or value["reminder_id"] != reminder_id or value["status"] not in _STATUSES):
                raise ValueError
            normalized = _creation(reminder_id, value["title"], value["due_at"])
            if normalized["due_at"] != value["due_at"]:
                raise ValueError
            for key in ("created_at", "fired_at", "acknowledged_at", "cancelled_at"):
                if value[key] is not None:
                    if not isinstance(value[key], str) or _utc(value[key]).isoformat() != value[key]:
                        raise ValueError
            if not isinstance(value["created_at"], str):
                raise ValueError
            status = value["status"]
            if ((value["due_at"] is None and value["fired_at"] is not None)
                    or (status == "scheduled" and any(value[k] is not None for k in
                                                       ("fired_at", "acknowledged_at", "cancelled_at")))
                    or (status == "fired" and (value["fired_at"] is None
                                               or value["acknowledged_at"] is not None
                                               or value["cancelled_at"] is not None))
                    or (status == "acknowledged" and (value["acknowledged_at"] is None
                        or value["cancelled_at"] is not None
                        or (value["due_at"] is not None and value["fired_at"] is None)))
                    or (status == "cancelled" and (value["cancelled_at"] is None
                                                   or value["acknowledged_at"] is not None))):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise ReminderError("reminder_invalid_record") from None
        return value

    def _get(self, reminder_id: str) -> tuple[dict[str, Any], int]:
        found = self.store.get_state(f"reminder:{_uuid(reminder_id)}")
        if not found:
            raise ReminderError("reminder_not_found")
        return self._validate_record(found[0], reminder_id), found[1]

    def list_reminders(self, limit: int = 50) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ReminderError("reminder_invalid_request")
        result = []
        for key, value, version in self.store.list_states(prefix="reminder:"):
            try:
                reminder_id = _uuid(key.removeprefix("reminder:"))
                self._validate_record(value, reminder_id)
            except ReminderError:
                continue
            result.append({**value, "version": version})
        # Unacknowledged inbox entries first, then upcoming/todo, then history.
        result.sort(key=lambda item: ({"fired": 0, "scheduled": 1}.get(item["status"], 2),
                                     item["due_at"] or "9999", item["created_at"], item["reminder_id"]))
        return result[:limit]

    @staticmethod
    def _binding(operation: str, payload: dict[str, Any]) -> dict[str, str]:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {"operation": operation, "payload_sha256": hashlib.sha256(encoded.encode()).hexdigest()}

    def _replay(self, request_id: str, binding: dict[str, str]) -> dict[str, Any] | None:
        try:
            found = self.store.get_idempotent_event_receipt(
                event_id=f"reminder-control:{request_id}", idempotency_payload=binding,
                correlation_id=request_id, receipt_state_key=f"reminder-control:receipt:{request_id}")
        except IdempotencyConflict:
            raise ReminderError("reminder_request_conflict") from None
        return found[1] if found else None

    def _commit(self, operation: str, request_id: str, binding: dict[str, str],
                previous: tuple[dict[str, Any] | None, int], updated: dict[str, Any]) -> dict[str, Any]:
        value, version = previous
        reminder_id = updated["reminder_id"]
        receipt_key = f"reminder-control:receipt:{request_id}"
        receipt = {"operation": operation, "request_id": request_id,
                   "reminder": {**updated, "version": version + 1}}
        try:
            _, _, result = self.store.update_states_with_idempotent_event(
                event_id=f"reminder-control:{request_id}", event_type=f"reminder.{operation}",
                event_payload={"reminder_id": reminder_id, "request_id": request_id,
                               "operation": operation, "status": updated["status"]},
                idempotency_payload=binding, correlation_id=request_id,
                expected_states={f"reminder:{reminder_id}": (value, version), receipt_key: (None, 0)},
                state_updates={f"reminder:{reminder_id}": updated, receipt_key: receipt},
                receipt_state_key=receipt_key)
            return result
        except IdempotencyConflict:
            raise ReminderError("reminder_request_conflict") from None
        except (StateVersionConflict, StateSnapshotConflict):
            raise ReminderError("reminder_version_conflict") from None

    def create_checked(self, reminder_id: str, title: str, due_at: Any, *,
                       request_id: str, confirmed: bool) -> dict[str, Any]:
        if confirmed is not True:
            raise ReminderError("reminder_confirmation_required")
        _uuid(request_id)
        normalized = _creation(reminder_id, title, due_at)
        binding = self._binding("create", {**normalized, "confirmed": True})
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay  # A successful exact retry remains valid after the due time passes.
        now = self._now()
        validate_reminder_creation(reminder_id, title, due_at, now=now)
        if self.store.get_state(f"reminder:{reminder_id}"):
            raise ReminderError("reminder_version_conflict")
        updated = {"schema_version": 1, **normalized, "status": "scheduled",
                   "created_at": now.isoformat(), "fired_at": None,
                   "acknowledged_at": None, "cancelled_at": None}
        return self._commit("create", request_id, binding, (None, 0), updated)

    def _change(self, operation: str, reminder_id: str, *, request_id: str,
                expected_version: int, expected_status: str) -> dict[str, Any]:
        _uuid(reminder_id)
        _uuid(request_id)
        if (type(expected_version) is not int or expected_version < 1
                or not isinstance(expected_status, str) or expected_status not in _STATUSES):
            raise ReminderError("reminder_invalid_request")
        binding = self._binding(operation, {"reminder_id": reminder_id,
            "expected_version": expected_version, "expected_status": expected_status})
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._get(reminder_id)
        if (version, value["status"]) != (expected_version, expected_status):
            raise ReminderError("reminder_version_conflict")
        eligible = (value["status"] in {"scheduled", "fired"} if operation == "cancel"
                    else value["status"] == "fired"
                    or (value["status"] == "scheduled" and value["due_at"] is None))
        if not eligible:
            raise ReminderError("reminder_invalid_transition")
        status = "cancelled" if operation == "cancel" else "acknowledged"
        updated = {**value, "status": status, f"{status}_at": self._now().isoformat()}
        return self._commit(operation, request_id, binding, (value, version), updated)

    def cancel_checked(self, reminder_id: str, *, request_id: str,
                       expected_version: int, expected_status: str) -> dict[str, Any]:
        return self._change("cancel", reminder_id, request_id=request_id,
                            expected_version=expected_version, expected_status=expected_status)

    def acknowledge_checked(self, reminder_id: str, *, request_id: str,
                            expected_version: int, expected_status: str) -> dict[str, Any]:
        return self._change("acknowledge", reminder_id, request_id=request_id,
                            expected_version=expected_version, expected_status=expected_status)

    def _parent(self, parent_run_id: str, now: datetime) -> tuple[str, dict[str, Any]]:
        snapshots = {key: self.store.get_state(key) for key in _PARENT_KEYS}
        if any(not found or not isinstance(found[0], dict) for found in snapshots.values()):
            return "offline", snapshots
        run, control, lease = (snapshots[key][0] for key in _PARENT_KEYS)
        try:
            expires_at = float(lease.get("expires_at", 0))
            if (run.get("run_id") != parent_run_id or lease.get("run_id") != parent_run_id
                    or not lease.get("owner") or run.get("owner") != lease.get("owner")
                    or not math.isfinite(expires_at) or expires_at <= now.timestamp()):
                return "offline", snapshots
        except (ValueError, TypeError, OverflowError):
            return "offline", snapshots
        if control.get("command") == "pause" or run.get("status") == "paused":
            return "paused", snapshots
        if control.get("command") == "stop" or run.get("status") in {"stopped", "faulted"}:
            return "stopped", snapshots
        if control.get("command") != "run" or run.get("status") != "running":
            return "offline", snapshots
        return "running", snapshots

    def fire_due(self, *, parent_run_id: str, now: datetime | None = None) -> dict[str, Any]:
        _uuid(parent_run_id)
        current = _utc(now, code="reminder_invalid_request") if now is not None else self._now()
        state, _ = self._parent(parent_run_id, current)
        due = []
        for key, value, version in self.store.list_states(prefix="reminder:"):
            try:
                reminder_id = _uuid(key.removeprefix("reminder:"))
                self._validate_record(value, reminder_id)
            except ReminderError:
                continue
            if (value["status"] == "scheduled" and value["due_at"] is not None
                    and _utc(value["due_at"]) <= current):
                due.append((key, value, version))
        due.sort(key=lambda row: (row[1]["due_at"], row[0]))
        fired = 0
        if state == "running":
            for key, value, version in due[:50]:
                state, snapshots = self._parent(parent_run_id, current)
                if state != "running":
                    break
                updated = {**value, "status": "fired", "fired_at": current.isoformat()}
                try:
                    # The record itself is the fire receipt: no separate inbox delivery side effect.
                    _, created, _ = self.store.update_states_with_idempotent_event(
                        event_id=f"reminder-fired:{value['reminder_id']}", event_type="reminder.fired",
                        event_payload={"reminder_id": value["reminder_id"], "fired_at": current.isoformat()},
                        idempotency_payload={"reminder_id": value["reminder_id"]},
                        correlation_id=value["reminder_id"],
                        expected_states={**snapshots, key: (value, version)},
                        state_updates={key: updated}, receipt_state_key=key,
                        fresh_lease=("autonomy:lease", parent_run_id))
                    fired += int(created)
                except (StateVersionConflict, StateSnapshotConflict, IdempotencyConflict):
                    continue  # CAS/control races leave the next tick to inspect the durable state.
        state, _ = self._parent(parent_run_id, current)
        return {"state": state, "checked_at": current.isoformat(), "fired_count": fired,
                "pending_due_count": len(due) - fired}


class ReminderWorker:
    def __init__(self, store: object, parent_run_id: str, poll_interval: float = 1.0):
        _uuid(parent_run_id)
        if (isinstance(poll_interval, bool) or not isinstance(poll_interval, (int, float))
                or not math.isfinite(poll_interval) or not 0 < poll_interval <= 60):
            raise ReminderError("reminder_invalid_request")
        self.store = store
        self.parent_run_id = parent_run_id
        self.poll_interval = poll_interval
        self.repository = ReminderRepository(store)

    def _parent_is_starting(self) -> bool:
        now = self.repository._now()
        _, snapshots = self.repository._parent(self.parent_run_id, now)
        if any(not found or not isinstance(found[0], dict) for found in snapshots.values()):
            return False
        run, control, lease = (snapshots[key][0] for key in _PARENT_KEYS)
        try:
            expires_at = float(lease.get("expires_at", 0))
            return (run.get("status") == "starting" and control.get("command") == "run"
                    and run.get("run_id") == self.parent_run_id
                    and lease.get("run_id") == self.parent_run_id
                    and bool(lease.get("owner")) and run.get("owner") == lease.get("owner")
                    and math.isfinite(expires_at) and expires_at > now.timestamp())
        except (ValueError, TypeError, OverflowError):
            return False

    def _status(self, state: str, checked_at: str, total: int, last: int) -> dict[str, Any]:
        value = {"schema_version": 1, "parent_run_id": self.parent_run_id,
                 "state": state, "last_checked_at": checked_at,
                 "fired_count": total, "last_fired_count": last}
        found = self.store.get_state("reminders:worker")
        parent = self.store.get_state("autonomy:run")
        if not parent or parent[0].get("run_id") != self.parent_run_id:
            return value  # A retired worker cannot overwrite a replacement parent's status.
        try:
            self.store.update_states_with_idempotent_event(
                event_id=f"reminders-worker:{uuid4()}", event_type="reminders.worker_checked",
                event_payload=value, idempotency_payload=value, correlation_id=self.parent_run_id,
                expected_states={"autonomy:run": parent,
                                 "reminders:worker": found if found else (None, 0)},
                state_updates={"reminders:worker": value}, receipt_state_key="reminders:worker")
        except (StateSnapshotConflict, StateVersionConflict):
            pass  # Parent/status races will be inspected on the next cooperative tick.
        return value

    def run(self, stop_event: threading.Event) -> dict[str, Any]:
        total = 0
        checked_at = datetime.now(timezone.utc).isoformat()
        while not stop_event.is_set():
            tick = self.repository.fire_due(parent_run_id=self.parent_run_id)
            checked_at = tick["checked_at"]
            total += tick["fired_count"]
            self._status(tick["state"], checked_at, total, tick["fired_count"])
            if tick["state"] == "stopped" or (tick["state"] == "offline" and not self._parent_is_starting()):
                return self._status(tick["state"], checked_at, total, 0)
            stop_event.wait(self.poll_interval)
        return self._status("stopped", checked_at, total, 0)
