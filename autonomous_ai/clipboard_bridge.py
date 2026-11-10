"""Bounded host-to-scheduler mailbox for typed clipboard coordinator calls."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping, Iterator
from dataclasses import dataclass, field
from typing import Any

from .clipboard_coordinator import (
    ClipboardConfirmIn, ClipboardCoordinator, ClipboardCoordinatorError,
    ClipboardGoalIn, ClipboardGoalStatus, ClipboardPreview, ClipboardProposalIn,
    ClipboardStatus, _ERRORS,
)


class ClipboardBridgeError(RuntimeError):
    """Fixed-code bridge failure. Never includes request bodies or exception text."""
    def __init__(self, code: str):
        self.code = code if code in _ERRORS else "clipboard_unavailable"
        super().__init__(self.code)

    def __repr__(self) -> str:
        return f"ClipboardBridgeError({self.code!r})"


@dataclass
class _Generation:
    generation: int = 0
    accepting: bool = True
    gate: threading.RLock = field(default_factory=threading.RLock)


@dataclass
class _Message:
    generation: int
    method: str
    args: tuple[Any, ...] = field(repr=False)
    kwargs: dict[str, Any] = field(repr=False)
    done: threading.Event = field(default_factory=threading.Event, repr=False)
    result: Any = field(default=None, repr=False)
    error: str | None = None
    started: bool = False
    cancelled: bool = False


class ClipboardCapability(Mapping):
    """Immutable callable facade capturing one private host generation."""
    __slots__ = ("__bridge", "__generation")

    def __init__(self, bridge: "ClipboardBridge", generation: int):
        object.__setattr__(self, "_ClipboardCapability__bridge", bridge)
        object.__setattr__(self, "_ClipboardCapability__generation", generation)

    def __setattr__(self, name, value):
        raise AttributeError("clipboard capability is immutable")

    def propose(self, proposal: ClipboardProposalIn) -> ClipboardPreview:
        return self.__bridge._submit(self.__generation, "propose", proposal)

    def prepare_goal(self, request: ClipboardGoalIn) -> ClipboardGoalStatus:
        return self.__bridge._submit(self.__generation, "prepare_goal", request)

    def confirm(self, confirmation: ClipboardConfirmIn) -> ClipboardStatus:
        return self.__bridge._submit(self.__generation, "confirm", confirmation)

    def status(self, *, request_id: str | None = None,
               action_id: str | None = None) -> ClipboardStatus | None:
        return self.__bridge._submit(self.__generation, "status",
                                     request_id=request_id, action_id=action_id)

    def __getitem__(self, key: str):
        methods = {"prepare_goal": self.prepare_goal, "propose": self.propose,
                   "confirm": self.confirm, "status": self.status}
        try:
            return methods[key]
        except KeyError:
            raise KeyError(key) from None

    def __iter__(self) -> Iterator[str]:
        return iter(("prepare_goal", "propose", "confirm", "status"))

    def __len__(self) -> int:
        return 4


class ClipboardBridge:
    """Single queued slot, one active request, and fixed-timeout synchronous replies.

    Call ``drain`` only from the scheduler worker that owns the coordinator/store.
    The bridge never starts a thread and never records request data in diagnostics.
    """

    def __init__(self, *, timeout_seconds: float = 5.0):
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or timeout_seconds <= 0 or timeout_seconds > 30):
            raise ValueError("invalid clipboard bridge timeout")
        self.timeout_seconds = float(timeout_seconds)
        self._generation = _Generation()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._queued: _Message | None = None
        self._active: _Message | None = None
        self._coordinator: ClipboardCoordinator | None = None
        self._actor_thread: int | None = None

    @property
    def generation(self) -> int:
        with self._generation.gate:
            return self._generation.generation

    def current_generation(self) -> int:
        return self.generation

    def capability(self) -> ClipboardCapability:
        with self._generation.gate:
            if not self._generation.accepting:
                raise ClipboardBridgeError("clipboard_host_stopping")
            return ClipboardCapability(self, self._generation.generation)

    def bind(self, coordinator: ClipboardCoordinator) -> None:
        if threading.get_ident() != self._actor_thread and self._actor_thread is not None:
            raise ClipboardBridgeError("clipboard_host_stopping")
        if not isinstance(coordinator, ClipboardCoordinator):
            raise ClipboardBridgeError("clipboard_unavailable")
        with self._generation.gate:
            if not self._generation.accepting:
                raise ClipboardBridgeError("clipboard_host_stopping")
            with self._lock:
                if self._coordinator is not None:
                    raise ClipboardBridgeError("clipboard_busy")
                self._actor_thread = threading.get_ident()
                # Share the gate so generation revocation linearizes with the
                # coordinator's final prepared transaction.
                coordinator._generation = self._generation
                coordinator.host_epoch = self._generation.generation
                coordinator.current_host_epoch = self.current_generation
                self._coordinator = coordinator

    def unbind(self) -> None:
        self._assert_actor()
        with self._lock:
            self._coordinator = None
            self._actor_thread = None

    def revoke(self) -> None:
        with self._generation.gate:
            if self._generation.accepting:
                self._generation.accepting = False
                self._generation.generation += 1
        with self._lock:
            queued = self._queued
            self._queued = None
            if queued is not None:
                queued.error = "clipboard_host_stopping"
                queued.done.set()
            active = self._active
            if active is not None and not active.started:
                active.cancelled = True
                active.error = "clipboard_host_stopping"
                active.done.set()
        self._wake.set()

    def _assert_actor(self) -> None:
        if self._actor_thread != threading.get_ident():
            raise ClipboardBridgeError("clipboard_host_stopping")

    def _submit(self, generation: int, method: str, *args: Any, **kwargs: Any) -> Any:
        with self._generation.gate:
            if not self._generation.accepting or generation != self._generation.generation:
                raise ClipboardBridgeError("clipboard_host_stopping")
            message = _Message(generation, method, args, kwargs)
            with self._lock:
                if self._queued is not None or self._active is not None:
                    raise ClipboardBridgeError("clipboard_busy")
                self._queued = message
                self._wake.set()
        if not message.done.wait(self.timeout_seconds):
            with self._lock:
                if self._queued is message and not message.started:
                    self._queued = None
                    message.cancelled = True
                    message.error = "clipboard_timeout"
                elif self._active is message and not message.started:
                    message.cancelled = True
                    message.error = "clipboard_timeout"
            raise ClipboardBridgeError("clipboard_timeout") from None
        if message.error:
            raise ClipboardBridgeError(message.error) from None
        return message.result

    def drain(self, coordinator: ClipboardCoordinator | None = None) -> bool:
        self._assert_actor()
        if coordinator is not None and coordinator is not self._coordinator:
            raise ClipboardBridgeError("clipboard_unavailable")
        with self._lock:
            message = self._queued
            if message is None:
                self._wake.clear()
                return False
            self._queued = None
            self._active = message
            self._wake.clear()
        try:
            with self._generation.gate:
                if (not self._generation.accepting
                        or message.generation != self._generation.generation
                        or message.cancelled):
                    message.error = "clipboard_host_stopping" if not self._generation.accepting else "clipboard_timeout"
                else:
                    message.started = True
                    target = self._coordinator
                    if target is None:
                        message.error = "clipboard_unavailable"
                    elif message.method in {"prepare_goal", "propose", "status"}:
                        try:
                            message.result = getattr(target, message.method)(*message.args, **message.kwargs)
                        except ClipboardCoordinatorError as exc:
                            message.error = exc.code
                        except BaseException:
                            message.error = "clipboard_unavailable"
            if message.method == "confirm" and message.started:
                target = self._coordinator
                gate = self._generation.gate
                gate.acquire()
                gate_held = True
                original_adapter = target.adapter

                class _ReleaseBeforeAdapter:
                    def set_text(self, *args: Any, **kwargs: Any) -> Any:
                        nonlocal gate_held
                        if gate_held:
                            gate_held = False
                            gate.release()
                        return original_adapter.set_text(*args, **kwargs)

                target.adapter = _ReleaseBeforeAdapter()
                try:
                    message.result = target.confirm(*message.args, **message.kwargs)
                except ClipboardCoordinatorError as exc:
                    message.error = exc.code
                except BaseException:
                    message.error = "clipboard_unavailable"
                finally:
                    target.adapter = original_adapter
                    if gate_held:
                        gate_held = False
                        gate.release()
        finally:
            message.done.set()
            with self._lock:
                if self._active is message:
                    self._active = None
                if self._queued is not None:
                    self._wake.set()
        return True

    def scheduler_sleep(self, seconds: float) -> None:
        """Scheduler's cooperative sleep: service one mailbox message on actor."""
        self._assert_actor()
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            self.drain()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self._wake.wait(min(remaining, self.timeout_seconds))

