"""M15-1b adapter for the composition-owned local conversation service."""

from __future__ import annotations

from autonomous_ai.local_conversation import LocalConversationService
from autonomous_ai.module_host import ModuleContext, ModuleHealth, ModuleManifest


class ConversationModule:
    manifest = ModuleManifest(1, "conversation", "1.0.0", "Conversation", (), ())

    def __init__(self) -> None:
        self._binding_handle = None

    def start(self, context: ModuleContext) -> None:
        handle = context.services.get_handle("conversation.service")
        if handle is None:
            raise RuntimeError("conversation service unavailable")
        service = handle.resolve(context.generation)
        if not isinstance(service, LocalConversationService):
            raise RuntimeError("conversation service unavailable")
        # Keep only the revocable handle, never the service object.
        self._binding_handle = handle

    def health(self, context: ModuleContext) -> ModuleHealth:
        handle = self._binding_handle
        if handle is None:
            return ModuleHealth.UNAVAILABLE
        service = handle.resolve(context.generation)
        if not isinstance(service, LocalConversationService):
            self._binding_handle = None
            return ModuleHealth.UNAVAILABLE
        return ModuleHealth.HEALTHY

    def stop(self, context: ModuleContext) -> None:
        self._binding_handle = None

