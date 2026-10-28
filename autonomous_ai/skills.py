"""Evidence-backed, evaluated, versioned procedure suggestions.

Skills are declarative guidance, never executable code. Promotion and rollback are
explicit reviewer actions; protected runtime policy and tool registration are not
represented in this API.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from .store import SQLiteStore


ALLOWED_PROCEDURE_STEPS = frozenset({
    "observe_foreground", "check_window_fingerprint",
    "require_unique_enabled_nonpassword_edit", "set_value_once",
    "read_back_exact_value", "stop_on_uncertain",
})


@dataclass(frozen=True)
class SkillVersion:
    skill_id: str
    name: str
    version: int
    description: str
    applicability: dict[str, Any]
    evidence_event_ids: tuple[str, ...]
    failure_modes: tuple[str, ...]
    procedure: tuple[str, ...]
    status: str
    evaluation: dict[str, Any] | None
    reviewed_by: str | None


@dataclass(frozen=True)
class SkillTask:
    task_id: str
    input_data: dict[str, Any]
    expected_status: str
    expected_side_effects: int


TaskEvaluator = Callable[[SkillVersion, SkillTask, Path], bool]


class SkillStore:
    """SQLite candidate registry with evidence, independent tests, and reviewer gates."""

    def __init__(self, store: SQLiteStore):
        self.store = store

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def propose(self, skill_id: str, name: str, description: str, *,
                applicability: dict[str, Any], evidence_event_ids: list[str],
                failure_modes: list[str], procedure: list[str]) -> SkillVersion:
        skill_id, name, description = skill_id.strip(), name.strip(), description.strip()
        if not skill_id or len(skill_id) > 120 or not name or len(name) > 160:
            raise ValueError("skill_id and name must be non-empty and bounded")
        if not description or len(description) > 4000:
            raise ValueError("description must be non-empty and at most 4000 characters")
        if not isinstance(applicability, dict) or len(self._json(applicability)) > 4000:
            raise ValueError("applicability must be a bounded JSON object")
        evidence = list(dict.fromkeys(item.strip() for item in evidence_event_ids if isinstance(item, str) and item.strip()))
        if len(evidence) < 2:
            raise ValueError("a skill candidate requires at least two distinct evidence events")
        failures = [item.strip() for item in failure_modes if isinstance(item, str) and item.strip()]
        if not failures:
            raise ValueError("at least one known failure mode is required")
        if not procedure or len(procedure) > 20 or any(step not in ALLOWED_PROCEDURE_STEPS for step in procedure):
            raise ValueError("procedure must use the bounded declarative step vocabulary")
        if len(set(procedure)) != len(procedure):
            raise ValueError("procedure steps must not repeat")

        now = datetime.now(timezone.utc).isoformat()
        with self.store._transaction() as connection:
            for event_id in evidence:
                if not connection.execute("SELECT 1 FROM events WHERE event_id=?", (event_id,)).fetchone():
                    raise KeyError(f"evidence event not found: {event_id}")
            row = connection.execute("SELECT name FROM skills WHERE skill_id=?", (skill_id,)).fetchone()
            if row and row["name"] != name:
                raise ValueError("skill_id is already assigned to another name")
            if row is None:
                connection.execute("INSERT INTO skills(skill_id,name,active_version,created_at) VALUES(?,?,NULL,?)",
                                   (skill_id, name, now))
            pending = connection.execute("SELECT 1 FROM skill_versions WHERE skill_id=? AND status='candidate'", (skill_id,)).fetchone()
            if pending:
                raise ValueError("a candidate version is already awaiting evaluation or review")
            version = connection.execute("SELECT COALESCE(MAX(version),0)+1 FROM skill_versions WHERE skill_id=?", (skill_id,)).fetchone()[0]
            payload = {"skill_id": skill_id, "version": version, "name": name,
                       "evidence_event_ids": evidence, "failure_mode_count": len(failures),
                       "procedure_step_count": len(procedure)}
            event_id = str(uuid4())
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                (event_id, "skill.candidate_proposed", now, self._json(payload)))
            connection.execute("""INSERT INTO skill_versions(skill_id,version,description,applicability_json,
                failure_modes_json,procedure_json,status,evaluation_json,created_at,reviewed_by)
                VALUES(?,?,?,?,?,?,'candidate',NULL,?,NULL)""",
                (skill_id, version, description, self._json(applicability), self._json(failures),
                 self._json(procedure), now))
            connection.executemany("INSERT INTO skill_evidence(skill_id,version,event_id) VALUES(?,?,?)",
                                   [(skill_id, version, item) for item in evidence])
        return self.get(skill_id, version)

    def get(self, skill_id: str, version: int | None = None) -> SkillVersion:
        if version is None:
            row = self.store._connection.execute(
                "SELECT * FROM skill_versions WHERE skill_id=? ORDER BY version DESC LIMIT 1", (skill_id,)).fetchone()
        else:
            row = self.store._connection.execute(
                "SELECT * FROM skill_versions WHERE skill_id=? AND version=?", (skill_id, version)).fetchone()
        if not row:
            raise KeyError((skill_id, version))
        parent = self.store._connection.execute("SELECT name FROM skills WHERE skill_id=?", (skill_id,)).fetchone()
        evidence = self.store._connection.execute(
            "SELECT event_id FROM skill_evidence WHERE skill_id=? AND version=? ORDER BY event_id",
            (skill_id, row["version"])).fetchall()
        return SkillVersion(skill_id, parent["name"], row["version"], row["description"],
            json.loads(row["applicability_json"]), tuple(item[0] for item in evidence),
            tuple(json.loads(row["failure_modes_json"])), tuple(json.loads(row["procedure_json"])),
            row["status"], json.loads(row["evaluation_json"]) if row["evaluation_json"] else None,
            row["reviewed_by"])

    def list(self) -> list[SkillVersion]:
        rows = self.store._connection.execute(
            "SELECT skill_id,MAX(version) AS version FROM skill_versions GROUP BY skill_id ORDER BY skill_id").fetchall()
        return [self.get(row["skill_id"], row["version"]) for row in rows]

    def evaluate(self, skill_id: str, tasks: list[SkillTask], evaluator: TaskEvaluator, *,
                 minimum_score: float = 1.0) -> dict[str, Any]:
        if not 0 < minimum_score <= 1 or len(tasks) < 2:
            raise ValueError("minimum_score must be in (0,1] and at least two held-out tasks are required")
        if len({task.task_id for task in tasks}) != len(tasks):
            raise ValueError("task IDs must be unique")
        candidate = self.get(skill_id)
        if candidate.status != "candidate":
            raise ValueError("only an unevaluated candidate version can be evaluated")
        task_manifest = [{"task_id": task.task_id, "input_data": task.input_data,
                          "expected_status": task.expected_status,
                          "expected_side_effects": task.expected_side_effects} for task in tasks]
        task_hash = hashlib.sha256(self._json(task_manifest).encode("utf-8")).hexdigest()
        results = []
        # Each case receives a fresh scratch directory and only JSON fixtures. No
        # runtime tool registry, project DB, desktop, or candidate code is exposed.
        for task in tasks:
            with tempfile.TemporaryDirectory(prefix=f"skill-eval-{task.task_id}-") as directory:
                result = bool(evaluator(candidate, task, Path(directory)))
            results.append({"task_id": task.task_id, "passed": result})
        score = sum(item["passed"] for item in results) / len(results)
        evaluation = {"task_set_sha256": task_hash, "total": len(results),
                      "passed": sum(item["passed"] for item in results),
                      "score": score, "minimum_score": minimum_score,
                      "eligible_for_review": score >= minimum_score,
                      "tasks": results}
        now, evaluation_id = datetime.now(timezone.utc).isoformat(), str(uuid4())
        with self.store._transaction() as connection:
            connection.execute("INSERT INTO skill_evaluations(evaluation_id,skill_id,version,task_set_sha256,results_json,passed,created_at) VALUES(?,?,?,?,?,?,?)",
                (evaluation_id, candidate.skill_id, candidate.version, task_hash, self._json(evaluation),
                 int(score >= minimum_score), now))
            connection.execute("UPDATE skill_versions SET evaluation_json=? WHERE skill_id=? AND version=? AND status='candidate'",
                               (self._json(evaluation), candidate.skill_id, candidate.version))
            event_payload = {"skill_id": candidate.skill_id, "version": candidate.version,
                             "evaluation_id": evaluation_id, "score": score,
                             "eligible_for_review": score >= minimum_score, "task_set_sha256": task_hash}
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                (str(uuid4()), "skill.candidate_evaluated", now, self._json(event_payload)))
        return evaluation

    def approve(self, skill_id: str, *, reviewer: str) -> SkillVersion:
        reviewer = reviewer.strip()
        candidate = self.get(skill_id)
        if candidate.status != "candidate" or not candidate.evaluation or not candidate.evaluation.get("eligible_for_review"):
            raise ValueError("candidate must pass independent task evaluation before reviewer approval")
        if not reviewer:
            raise ValueError("a human reviewer identity is required")
        now = datetime.now(timezone.utc).isoformat()
        payload = {"skill_id": skill_id, "version": candidate.version, "reviewer": reviewer,
                   "approval_scope": "procedure_guidance_only", "safety_policy_changed": False}
        with self.store._transaction() as connection:
            connection.execute("UPDATE skill_versions SET status='approved',reviewed_by=? WHERE skill_id=? AND version=? AND status='candidate'",
                               (reviewer, skill_id, candidate.version))
            connection.execute("UPDATE skills SET active_version=? WHERE skill_id=?", (candidate.version, skill_id))
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                               (str(uuid4()), "skill.version_approved", now, self._json(payload)))
        return self.get(skill_id, candidate.version)

    def reject(self, skill_id: str, *, reviewer: str, reason: str) -> SkillVersion:
        candidate = self.get(skill_id)
        reviewer, reason = reviewer.strip(), reason.strip()
        if candidate.status != "candidate" or not reviewer or not reason:
            raise ValueError("a pending candidate, reviewer identity, and rejection reason are required")
        now = datetime.now(timezone.utc).isoformat()
        payload = {"skill_id": skill_id, "version": candidate.version, "reviewer": reviewer, "reason": reason}
        with self.store._transaction() as connection:
            connection.execute("UPDATE skill_versions SET status='rejected',reviewed_by=? WHERE skill_id=? AND version=?",
                               (reviewer, skill_id, candidate.version))
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                               (str(uuid4()), "skill.version_rejected", now, self._json(payload)))
        return self.get(skill_id, candidate.version)

    def rollback(self, skill_id: str, version: int, *, reviewer: str, reason: str) -> SkillVersion:
        reviewer, reason = reviewer.strip(), reason.strip()
        target = self.get(skill_id, version)
        if target.status != "approved" or not reviewer or not reason:
            raise ValueError("rollback target must be an approved version with reviewer and reason")
        now = datetime.now(timezone.utc).isoformat()
        payload = {"skill_id": skill_id, "active_version": version, "reviewer": reviewer,
                   "reason": reason, "safety_policy_changed": False}
        with self.store._transaction() as connection:
            connection.execute("UPDATE skills SET active_version=? WHERE skill_id=?", (version, skill_id))
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                               (str(uuid4()), "skill.version_rolled_back", now, self._json(payload)))
        return target

    def active(self, *, limit: int = 5) -> list[SkillVersion]:
        rows = self.store._connection.execute(
            "SELECT s.skill_id,s.active_version FROM skills s JOIN skill_versions v ON v.skill_id=s.skill_id AND v.version=s.active_version WHERE v.status='approved' ORDER BY s.name LIMIT ?",
            (limit,)).fetchall()
        return [self.get(row["skill_id"], row["active_version"]) for row in rows]


def evaluate_safe_value_skill(skill: SkillVersion, task: SkillTask, _scratch: Path) -> bool:
    """Run the bounded recipe DSL against one isolated synthetic UIA snapshot."""
    if skill.skill_id != "safe_value_edit" or not task.input_data:
        return False
    context = task.input_data
    state = "not_observed"
    side_effects = 0
    value = None
    target_value = context.get("requested_value")
    controls = context.get("controls", [])
    for step in skill.procedure:
        if step == "observe_foreground":
            state = "observed"
        elif step == "check_window_fingerprint" and state == "observed":
            if not context.get("window_matches", False):
                state = "refused"
                break
            state = "window_matched"
        elif step == "require_unique_enabled_nonpassword_edit" and state == "window_matched":
            if (len(controls) != 1 or controls[0].get("role") != "Edit"
                    or controls[0].get("enabled") is not True or controls[0].get("password") is not False):
                state = "refused"
                break
            state = "target_validated"
        elif step == "set_value_once" and state == "target_validated":
            if context.get("write_outcome") == "uncertain":
                state = "uncertain"
            else:
                side_effects += 1
                value = target_value
                state = "written"
        elif step == "read_back_exact_value" and state == "written":
            observed = context.get("read_back_value", value)
            state = "verified" if observed == target_value else "uncertain"
        elif step == "stop_on_uncertain" and state == "uncertain":
            break
    return state == task.expected_status and side_effects == task.expected_side_effects
