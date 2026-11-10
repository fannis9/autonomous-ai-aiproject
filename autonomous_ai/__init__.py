"""Persistent, auditable foundation for an autonomous AI system."""

from .contracts import Event, Model, ModelRequest, ModelResponse, PlanProposal, Tool
from .autonomy import (AutonomyLeaseHeld, PersistentAutonomyService,
                       autonomy_status, request_autonomy_control)
from .cognition import CognitionResult, ReadOnlyCognitionLoop, TextObservation
from .goals import DemoGoalRunner, Goal, GoalKind, GoalManager, GoalStatus
from .models import OpenAICompatibleModel, PlanProposer, SerializedModel
from .model_health import (HTTPModelHealthProbe, LocalModelGuardian,
                           PowerShellModelLauncher, health_url_for,
                           model_health_status)
from .memory import Memory, MemoryCategory, MemoryStatus, MemoryStore, RetrievedMemory
from .desktop import (DesktopActionResult, DesktopControl, DesktopObservation,
                      ForegroundWindowIdentity, ObservationError,
                      SetValueRequest, WindowsRuntimeObserver, WindowsSetValueTool,
                      WindowsUIAAdapter, WindowsUIAObserver)
from .runtime import (AgentRuntime, GoalRunLeaseHeld, ModelRuntimePlanner,
                      RuntimeAction, RuntimeDecision, RuntimeResult)
from .reflection import (LocalReflectionPlanner, PersistentReflectionEngine,
                         ReflectionDecision, ReflectionGoalCandidate,
                         ReflectionMemoryCandidate, list_reflection_candidates,
                         reflection_status, review_reflection_candidate)
from .scheduler import (PersistentGoalScheduler, SchedulerLeaseHeld,
                        request_scheduler_control, scheduler_status)
from .skills import SkillStore, SkillTask, SkillVersion
from .supervisor import (EventAnalysis, ForegroundUIASource, LocalEventInterpreter,
                         ObservationSnapshot, PersistentSupervisor, SupervisorLeaseHeld,
                         request_supervisor_control, supervisor_status)
from .store import SQLiteStore
from .observation_scope import (ObservationScopeDecision, ObservationScopePolicy,
                                ObservationScopeRule, ObservationScopeStore,
                                evaluate_observation_scope)

__all__ = ["AgentRuntime", "CognitionResult", "DemoGoalRunner", "DesktopActionResult", "DesktopControl", "DesktopObservation", "Event", "Goal", "GoalKind", "GoalManager", "GoalStatus", "Memory",
           "MemoryCategory", "MemoryStatus", "MemoryStore", "Model", "ModelRequest",
           "ModelResponse", "OpenAICompatibleModel", "PlanProposal", "PlanProposer", "ReadOnlyCognitionLoop", "SerializedModel",
           "GoalRunLeaseHeld", "ModelRuntimePlanner", "ObservationError", "RetrievedMemory", "RuntimeAction", "RuntimeDecision", "RuntimeResult",
           "SetValueRequest", "SkillStore", "SkillTask", "SkillVersion", "SQLiteStore", "TextObservation", "Tool", "WindowsRuntimeObserver", "WindowsSetValueTool", "ForegroundWindowIdentity",
           "EventAnalysis", "ForegroundUIASource", "LocalEventInterpreter", "ObservationSnapshot",
           "PersistentSupervisor", "SupervisorLeaseHeld", "request_supervisor_control", "supervisor_status",
           "PersistentGoalScheduler", "SchedulerLeaseHeld", "request_scheduler_control", "scheduler_status",
           "LocalReflectionPlanner", "PersistentReflectionEngine", "ReflectionDecision",
           "ReflectionGoalCandidate", "ReflectionMemoryCandidate", "list_reflection_candidates",
           "reflection_status", "review_reflection_candidate",
           "AutonomyLeaseHeld", "PersistentAutonomyService", "autonomy_status", "request_autonomy_control",
           "HTTPModelHealthProbe", "LocalModelGuardian", "PowerShellModelLauncher",
           "health_url_for", "model_health_status",
           "WindowsUIAAdapter", "WindowsUIAObserver", "ObservationScopeDecision",
           "ObservationScopePolicy", "ObservationScopeRule", "ObservationScopeStore",
           "evaluate_observation_scope"]
