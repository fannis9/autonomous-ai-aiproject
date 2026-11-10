# Project Charter

## Purpose

Build a local-first, persistent, auditable autonomous AI foundation in Python and SQLite. The system should make bounded progress on explicit goals while keeping evidence, state transitions, permissions, and recovery inspectable.

## Long-term product definition

The long-term product direction is a local digital life that continuously inhabits a person's computer environment. Its environment includes the computer, time, goals, experiences, and its relationship with the user. Chat is one communication channel within that environment, not the product's defining existence. This is a product and systems-design metaphor; the project makes no claim that the system is conscious, sentient, or subjectively experiencing anything.

This direction does not change the current safety boundary: the runtime owns permissions, budgets, persistence, and stop behavior; tools remain allowlisted, bounded, explicitly confirmed, and independently verified; model output is untrusted and cannot grant authority. Internal motivation may produce a reviewable candidate only. It cannot authorize itself, alter permissions or budgets, create a binding user commitment, or bypass an existing goal-admission path. Module 10 Phase 1 now has an approved, implemented, deterministic, read-only, non-persisted event timeline projector. It uses only allowlisted event metadata and UTC journal timestamps; it does not read payload/free text or change permissions, budgets, goals, memories, or persistence. This engineering continuity does not imply consciousness. Authoritative self-state, user relationship/commitments, rhythm/attention, and internal-drive capabilities remain unimplemented; they cannot automatically change identity, preferences, relationships, principles, permissions, or goal budgets.

## Product boundaries

- The frozen `v0.1.0` release is the P9 snapshot described in [V0.1_FREEZE.md](V0.1_FREEZE.md).
- `v0.2` is active development. Current code includes bounded runtime, memory and goals, Windows UIA observation/action, event supervision, priority scheduling, idle reflection, lifecycle/model health, and a local dashboard; operational acceptance is incomplete.
- Unbounded planning, unrestricted desktop control, model-granted permissions, automatic principle changes, and multi-agent orchestration are outside the current project boundary.

## Governing principles

1. Python + SQLite remain the current single-machine foundation.
2. The runtime, not the model, owns budgets, permissions, persistence, and stop behavior.
3. Evidence and event history support audit; derived memory remains source-linked.
4. Fail closed on uncertain writes and never blindly replay desktop actions.
5. Document claims must match current repository evidence and identify the limits of that evidence.

## Governance

The project controller assigns one bounded task at a time. Module conversations own their documented areas but cannot unilaterally change shared contracts or another module's interface. Cross-module proposals require controller approval before implementation. See [MODULES.md](MODULES.md), [INTERFACES.md](INTERFACES.md), and [../handoffs/README.md](../handoffs/README.md).

## Current milestone

The original project was explicitly resumed independently on 2026-11-02 after its reference snapshot was preserved. DSH + MaiBot integration in the separate desktop-assistant repository is not a replacement objective for work in this repository.

P9 and release `v0.1.0` are frozen. Current delivery work targets the controlled proactive assistant: observe → suggest → user-reviewed goal → individually approved action → independent verification. M18 has implementation and focused integration evidence, but the live Dashboard-to-WPF action gate remains open. M19 adds explicit user-message-to-goal drafts and a repo-local service launcher. Long-duration/deployment acceptance M13d also remains open. These milestones are increments toward the full desktop assistant, not substitutes for it. See [STATUS.md](STATUS.md) and [DELIVERY_ROADMAP.md](DELIVERY_ROADMAP.md).
