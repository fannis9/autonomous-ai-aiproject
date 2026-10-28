"""Persistent, auditable foundation for an autonomous AI system."""

from .contracts import Event, Model, ModelRequest, ModelResponse, PlanProposal, Tool
from .cognition import CognitionResult, ReadOnlyCognitionLoop, TextObservation
from .goals import DemoGoalRunner, Goal, GoalKind, GoalManager, GoalStatus
from .models import OpenAICompatibleModel, PlanProposer
from .memory import Memory, MemoryCategory, MemoryStatus, MemoryStore, RetrievedMemory
from .desktop import (DesktopActionResult, DesktopControl, DesktopObservation, ObservationError,
                      SetValueRequest, WindowsRuntimeObserver, WindowsSetValueTool,
                      WindowsUIAAdapter, WindowsUIAObserver)
from .runtime import AgentRuntime, ModelRuntimePlanner, RuntimeAction, RuntimeDecision, RuntimeResult
from .skills import SkillStore, SkillTask, SkillVersion
from .store import SQLiteStore

__all__ = ["AgentRuntime", "CognitionResult", "DemoGoalRunner", "DesktopActionResult", "DesktopControl", "DesktopObservation", "Event", "Goal", "GoalKind", "GoalManager", "GoalStatus", "Memory",
           "MemoryCategory", "MemoryStatus", "MemoryStore", "Model", "ModelRequest",
           "ModelResponse", "OpenAICompatibleModel", "PlanProposal", "PlanProposer", "ReadOnlyCognitionLoop",
           "ModelRuntimePlanner", "ObservationError", "RetrievedMemory", "RuntimeAction", "RuntimeDecision", "RuntimeResult",
           "SetValueRequest", "SkillStore", "SkillTask", "SkillVersion", "SQLiteStore", "TextObservation", "Tool", "WindowsRuntimeObserver", "WindowsSetValueTool",
           "WindowsUIAAdapter", "WindowsUIAObserver"]
