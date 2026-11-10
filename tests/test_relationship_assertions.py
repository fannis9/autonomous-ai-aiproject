from datetime import datetime, timedelta, timezone
from json import dumps, loads
import threading
import unittest

from autonomous_ai.relationship_assertions import (
    AssertionProcessor, AssertionValueError, AuthorityContext, CapabilityKind,
    ConfirmationCapability,
    Kind, ResultCode, Status, parse_value,
)


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class RelationshipAssertionsTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.direct = AuthorityContext(CapabilityKind.DIRECT_USER_AUTHOR, object())
        self.draft = AuthorityContext(CapabilityKind.USER_DRAFT, object())
        self.confirm_auth = AuthorityContext(CapabilityKind.EXACT_USER_CONFIRMATION, object())
        self.processor = AssertionProcessor(
            direct_authority=self.direct, draft_authority=self.draft,
            confirmation_authority=self.confirm_auth, clock=self.clock,
        )

    @staticmethod
    def boundary(code="no_unsolicited_desktop_action", setting="enabled"):
        return {"boundary_code": code, "setting": setting}

    @staticmethod
    def pref(code="concise_responses", setting="enabled"):
        return {"preference_code": code, "setting": setting}

    @staticmethod
    def commitment(code="provide_status_update", owner="agent"):
        return {"commitment_code": code, "owner": owner}

    def submit_draft(self, request="draft-1", value=None):
        return self.processor.submit(request_id=request, authority_context=self.draft,
                                     kind=Kind.INTERACTION_BOUNDARY,
                                     value=value or self.boundary(), evidence_refs=("ev-1",))

    def capability(self, request, value=None, **kwargs):
        authority = kwargs.pop("authority_context", self.confirm_auth)
        if "predecessor_assertion_id" in kwargs and "command_type" not in kwargs:
            kwargs["command_type"] = "replace_corrected"
        return self.processor.issue_confirmation(
            authority_context=authority, request_id=request,
            kind=Kind.INTERACTION_BOUNDARY, value=value or self.boundary(), **kwargs)

    def test_closed_value_vocabularies_and_exact_keys(self):
        for kind, value in (
            (Kind.INTERACTION_BOUNDARY, self.boundary()),
            (Kind.COMMUNICATION_PREFERENCE, self.pref()),
            (Kind.USER_AGENT_COMMITMENT, self.commitment()),
        ):
            self.assertIsInstance(parse_value(kind, value), object)
        for kind, value in (
            (Kind.INTERACTION_BOUNDARY, {**self.boundary(), "extra": "x"}),
            (Kind.INTERACTION_BOUNDARY, self.boundary("unknown")),
            (Kind.COMMUNICATION_PREFERENCE, self.pref(setting="sometimes")),
            (Kind.USER_AGENT_COMMITMENT, self.commitment(owner="system")),
        ):
            with self.assertRaises(AssertionValueError):
                parse_value(kind, value)

    def test_spoofed_authority_and_non_author_context_are_rejected(self):
        result = self.processor.submit(request_id="r1", authority_context="direct_user_author",
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        self.assertEqual(result.code, ResultCode.UNAUTHORIZED)
        self.assertIsNone(self.capability("c1", authority_context=self.direct))

    def test_draft_requires_exact_one_use_confirmation(self):
        pending = self.submit_draft()
        self.assertEqual(pending.assertion.status, Status.PENDING_CONFIRMATION)
        cap = self.capability("confirm-1")
        result = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                        expected_revision=1, capability=cap)
        self.assertEqual(result.code, ResultCode.CONFIRMED)
        self.assertEqual(result.assertion.status, Status.ACTIVE)
        replay = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                        expected_revision=1, capability=cap)
        self.assertEqual(replay.code, ResultCode.CONFIRMED)
        self.assertTrue(replay.replayed)
        another = self.submit_draft("draft-2", self.boundary("ask_before_external_side_effect"))
        self.assertEqual(self.processor.confirm(assertion_id=another.assertion.assertion_id,
                                                 expected_revision=1, capability=cap).code,
                         ResultCode.CONFIRMATION_USED)

    def test_confirmation_is_bound_to_values_and_validity(self):
        pending = self.submit_draft()
        cap = self.capability("confirm-1", self.boundary(setting="disabled"))
        self.assertEqual(self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                                expected_revision=1, capability=cap).code,
                         ResultCode.CONFIRMATION_MISMATCH)
        self.assertEqual(self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                                expected_revision=1, capability=cap).code,
                         ResultCode.CONFIRMATION_USED)

    def test_direct_author_can_create_active_assertion_and_replay(self):
        args = dict(request_id="direct-1", authority_context=self.direct,
                    kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        first = self.processor.submit(**args)
        second = self.processor.submit(**args)
        self.assertEqual(first.code, ResultCode.ACCEPTED)
        self.assertFalse(first.replayed)
        self.assertTrue(second.replayed)
        self.assertEqual(first.assertion.assertion_id, second.assertion.assertion_id)

    def test_replay_with_changed_payload_conflicts(self):
        self.processor.submit(request_id="same", authority_context=self.direct,
                              kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        result = self.processor.submit(request_id="same", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY,
                                       value=self.boundary(setting="disabled"))
        self.assertEqual(result.code, ResultCode.IDEMPOTENCY_CONFLICT)

    def test_conflict_is_same_family_code_and_overlapping_interval(self):
        first = self.processor.submit(request_id="a", authority_context=self.direct,
                                      kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                      valid_until=NOW + timedelta(hours=1))
        duplicate = self.processor.submit(request_id="b", authority_context=self.direct,
                                          kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(setting="disabled"))
        different_code = self.processor.submit(request_id="c", authority_context=self.direct,
                                               kind=Kind.INTERACTION_BOUNDARY,
                                               value=self.boundary("ask_before_external_side_effect"))
        different_family = self.processor.submit(request_id="d", authority_context=self.direct,
                                                 kind=Kind.COMMUNICATION_PREFERENCE, value=self.pref())
        self.assertEqual(first.code, ResultCode.ACCEPTED)
        self.assertEqual(duplicate.code, ResultCode.ASSERTION_CONFLICT)
        self.assertEqual(different_code.code, ResultCode.ACCEPTED)
        self.assertEqual(different_family.code, ResultCode.ACCEPTED)

    def test_half_open_expiry_and_materialization(self):
        result = self.processor.submit(request_id="short", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                       valid_until=NOW + timedelta(seconds=1))
        aid = result.assertion.assertion_id
        self.clock.now += timedelta(seconds=1)
        self.assertFalse(self.processor.effective_active(aid))
        self.assertEqual(self.processor.get(aid).status, Status.EXPIRED)

    def test_submission_at_or_past_exclusive_bound_is_immediately_expired(self):
        for request_id, bound in (("exact", NOW), ("past", NOW - timedelta(seconds=1))):
            result = self.processor.submit(request_id=request_id, authority_context=self.direct,
                                           kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                           valid_until=bound)
            self.assertEqual(result.code, ResultCode.EXPIRED)
            self.assertIsNone(result.assertion)
            matching = [record for record in self.processor.list_assertions()
                        if record.status is Status.EXPIRED]
            self.assertEqual(len(matching), 1 if request_id == "exact" else 2)

    def test_expiry_cap_at_bound_is_immediately_expired(self):
        result = self.processor.submit(request_id="expiry-bound", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                       expires_at=NOW)
        self.assertEqual(result.code, ResultCode.EXPIRED)
        self.assertEqual(self.processor.list_assertions()[0].status, Status.EXPIRED)

    def test_future_valid_from_is_active_but_not_effective(self):
        result = self.processor.submit(request_id="future-bound", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                       valid_from=NOW + timedelta(days=2))
        self.assertEqual(result.assertion.status, Status.ACTIVE)
        self.assertFalse(self.processor.effective_active(result.assertion.assertion_id))

    def test_future_active_assertion_is_not_effective_yet(self):
        result = self.processor.submit(request_id="future", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                       valid_from=NOW + timedelta(hours=1))
        self.assertEqual(result.code, ResultCode.ACCEPTED)
        self.assertFalse(self.processor.effective_active(result.assertion.assertion_id))
        self.clock.now += timedelta(hours=1)
        self.assertTrue(self.processor.effective_active(result.assertion.assertion_id))

    def test_replace_atomically_terminalizes_predecessor(self):
        old = self.processor.submit(request_id="old", authority_context=self.direct,
                                     kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        new_value = self.boundary("no_sensitive_detail_recall")
        cap = self.capability("replace-1", new_value,
                              predecessor_assertion_id=old.assertion.assertion_id,
                              command_type="replace_corrected")
        changed = self.processor.replace(assertion_id=old.assertion.assertion_id,
                                         expected_revision=1, request_id="replace-1",
                                         kind=Kind.INTERACTION_BOUNDARY, value=new_value,
                                         capability=cap, mode=Status.CORRECTED)
        self.assertEqual(changed.code, ResultCode.CONFIRMED)
        self.assertEqual(self.processor.get(old.assertion.assertion_id).status, Status.CORRECTED)
        self.assertEqual(changed.assertion.predecessor_assertion_id, old.assertion.assertion_id)

    def test_replace_expired_successor_preserves_predecessor_and_replays_fixed_result(self):
        cases = (("valid_until", NOW),
                 ("valid_until", NOW - timedelta(seconds=1)),
                 ("expires_at", NOW),
                 ("expires_at", NOW - timedelta(seconds=1)))
        for index, (bound_name, bound) in enumerate(cases):
            with self.subTest(bound_name=bound_name, bound=bound):
                self.setUp()
                old = self.processor.submit(request_id=f"expired-old-{index}",
                                           authority_context=self.direct,
                                           kind=Kind.INTERACTION_BOUNDARY,
                                           value=self.boundary())
                predecessor_before = self.processor.get(old.assertion.assertion_id)
                successor_value = self.boundary("no_sensitive_detail_recall")
                request_id = f"expired-replace-{index}"
                validity = {bound_name: bound}
                cap = self.capability(request_id, successor_value,
                                      predecessor_assertion_id=old.assertion.assertion_id,
                                      command_type="replace_corrected", **validity)
                args = dict(assertion_id=old.assertion.assertion_id, expected_revision=1,
                            request_id=request_id, kind=Kind.INTERACTION_BOUNDARY,
                            value=successor_value, capability=cap,
                            mode=Status.CORRECTED, **validity)
                result = self.processor.replace(**args)
                self.assertEqual(result.code, ResultCode.EXPIRED)
                self.assertIsNone(result.assertion)
                self.assertEqual(self.processor.get(old.assertion.assertion_id), predecessor_before)
                self.assertTrue(self.processor.effective_active(old.assertion.assertion_id))
                self.assertEqual(len(self.processor.list_assertions()), 1)
                self.assertNotIn(cap.nonce, self.processor._confirmations)
                self.assertIn(cap.nonce, self.processor._used_confirmations)
                self.assertNotIn(id(cap), self.processor._confirmation_identities)
                replay = self.processor.replace(**args)
                self.assertEqual(replay.code, ResultCode.EXPIRED)
                self.assertIsNone(replay.assertion)
                self.assertTrue(replay.replayed)
                changed = dict(args, value=self.boundary("ask_before_external_side_effect"))
                self.assertEqual(self.processor.replace(**changed).code,
                                 ResultCode.IDEMPOTENCY_CONFLICT)
                self.assertEqual(self.processor.get(old.assertion.assertion_id), predecessor_before)
                self.assertEqual(len(self.processor.list_assertions()), 1)

    def test_replace_future_validity_remains_active_but_not_effective(self):
        old = self.processor.submit(request_id="future-replace-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        successor_value = self.boundary("no_sensitive_detail_recall")
        validity = {"valid_from": NOW + timedelta(hours=1),
                    "valid_until": NOW + timedelta(hours=2)}
        cap = self.capability("future-replace", successor_value,
                              predecessor_assertion_id=old.assertion.assertion_id,
                              command_type="replace_corrected", **validity)
        result = self.processor.replace(
            assertion_id=old.assertion.assertion_id, expected_revision=1,
            request_id="future-replace", kind=Kind.INTERACTION_BOUNDARY,
            value=successor_value, capability=cap, mode=Status.CORRECTED, **validity)
        self.assertEqual(result.code, ResultCode.CONFIRMED)
        self.assertEqual(result.assertion.status, Status.ACTIVE)
        self.assertFalse(self.processor.effective_active(result.assertion.assertion_id))
        self.assertEqual(self.processor.get(old.assertion.assertion_id).status, Status.CORRECTED)

    def test_replace_superseded_mode_remains_atomic(self):
        old = self.processor.submit(request_id="supersede-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        successor_value = self.boundary("no_sensitive_detail_recall")
        cap = self.capability("supersede", successor_value,
                              predecessor_assertion_id=old.assertion.assertion_id,
                              command_type="replace_superseded")
        result = self.processor.replace(
            assertion_id=old.assertion.assertion_id, expected_revision=1,
            request_id="supersede", kind=Kind.INTERACTION_BOUNDARY,
            value=successor_value, capability=cap, mode=Status.SUPERSEDED)
        self.assertEqual(result.code, ResultCode.CONFIRMED)
        self.assertEqual(self.processor.get(old.assertion.assertion_id).status, Status.SUPERSEDED)
        self.assertEqual(result.assertion.status, Status.ACTIVE)

    def test_confirm_state_mismatch_burns_nonce(self):
        pending = self.submit_draft()
        cap = self.capability("confirm-burn")
        mismatch = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                          expected_revision=2, capability=cap)
        self.assertEqual(mismatch.code, ResultCode.STATE_CONFLICT)
        retry = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                       expected_revision=1, capability=cap)
        self.assertEqual(retry.code, ResultCode.CONFIRMATION_USED)

    def test_replace_binding_mismatch_burns_nonce(self):
        old = self.processor.submit(request_id="replace-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        intended = self.boundary("no_sensitive_detail_recall")
        cap = self.capability("replace-burn", intended,
                              predecessor_assertion_id=old.assertion.assertion_id,
                              command_type="replace_corrected")
        wrong = self.boundary("ask_before_external_side_effect")
        mismatch = self.processor.replace(assertion_id=old.assertion.assertion_id,
                                          expected_revision=1, request_id="replace-burn",
                                          kind=Kind.INTERACTION_BOUNDARY, value=wrong,
                                          capability=cap, mode=Status.CORRECTED)
        self.assertEqual(mismatch.code, ResultCode.CONFIRMATION_MISMATCH)
        retry = self.processor.replace(assertion_id=old.assertion.assertion_id,
                                       expected_revision=1, request_id="replace-burn",
                                       kind=Kind.INTERACTION_BOUNDARY, value=intended,
                                       capability=cap, mode=Status.CORRECTED)
        self.assertEqual(retry.code, ResultCode.CONFIRMATION_USED)

    def test_replace_replay_works_after_active_indexes_are_consumed(self):
        old = self.processor.submit(request_id="replace-replay-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        new_value = self.boundary("no_sensitive_detail_recall")
        cap = self.capability("replace-replay", new_value,
                              predecessor_assertion_id=old.assertion.assertion_id,
                              command_type="replace_corrected")
        kwargs = dict(assertion_id=old.assertion.assertion_id, expected_revision=1,
                      request_id="replace-replay", kind=Kind.INTERACTION_BOUNDARY,
                      value=new_value, capability=cap, mode=Status.CORRECTED)
        first = self.processor.replace(**kwargs)
        replay = self.processor.replace(**kwargs)
        self.assertEqual(first.code, ResultCode.CONFIRMED)
        self.assertEqual(replay.code, ResultCode.CONFIRMED)
        self.assertTrue(replay.replayed)
        self.assertNotIn(cap.nonce, self.processor._confirmations)
        self.assertNotIn(id(cap), self.processor._confirmation_identities)
        self.assertIs(self.processor._consumed_confirmation_identities[id(cap)].capability, cap)

    def test_confirmation_identity_rejects_subclass_and_same_field_forgery(self):
        pending = self.submit_draft()
        cap = self.capability("identity-check")
        old = self.processor.submit(request_id="identity-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY,
                                    value=self.boundary("no_sensitive_detail_recall"))
        replace_value = self.boundary("ask_before_external_side_effect")
        replace_cap = self.capability("identity-replace", replace_value,
                                      predecessor_assertion_id=old.assertion.assertion_id,
                                      command_type="replace_corrected")

        class HostileSubclass(ConfirmationCapability):
            @property
            def nonce(self):
                raise AssertionError("subclass nonce accessed")

            def __repr__(self):
                raise AssertionError("subclass repr accessed")

        subclass = object.__new__(HostileSubclass)
        result = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                        expected_revision=1, capability=subclass)
        self.assertEqual(result.code, ResultCode.CONFIRMATION_MISMATCH)
        replace_result = self.processor.replace(
            assertion_id=old.assertion.assertion_id, expected_revision=1,
            request_id="identity-replace", kind=Kind.INTERACTION_BOUNDARY,
            value=replace_value, capability=subclass, mode=Status.CORRECTED)
        self.assertEqual(replace_result.code, ResultCode.CONFIRMATION_MISMATCH)

        forged = ConfirmationCapability(
            cap.nonce, cap.scope, cap.kind, cap.value, cap.valid_from,
            cap.valid_until, cap.expires_at, cap.request_id,
            cap.predecessor_assertion_id, cap.command_type)
        forged_result = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                               expected_revision=1, capability=forged)
        self.assertEqual(forged_result.code, ResultCode.CONFIRMATION_MISMATCH)
        forged_replace = ConfirmationCapability(
            replace_cap.nonce, replace_cap.scope, replace_cap.kind, replace_cap.value,
            replace_cap.valid_from, replace_cap.valid_until, replace_cap.expires_at,
            replace_cap.request_id, replace_cap.predecessor_assertion_id,
            replace_cap.command_type)
        forged_replace_result = self.processor.replace(
            assertion_id=old.assertion.assertion_id, expected_revision=1,
            request_id="identity-replace", kind=Kind.INTERACTION_BOUNDARY,
            value=replace_value, capability=forged_replace, mode=Status.CORRECTED)
        self.assertEqual(forged_replace_result.code, ResultCode.CONFIRMATION_MISMATCH)
        self.assertEqual(self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                                expected_revision=1, capability=cap).code,
                         ResultCode.CONFIRMED)
        self.assertEqual(self.processor.replace(
            assertion_id=old.assertion.assertion_id, expected_revision=1,
            request_id="identity-replace", kind=Kind.INTERACTION_BOUNDARY,
            value=replace_value, capability=replace_cap, mode=Status.CORRECTED).code,
            ResultCode.CONFIRMED)

    def test_replace_rejects_registered_scope_tampering_and_unregistered_forgery(self):
        old = self.processor.submit(request_id="scope-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        intended = self.boundary("no_sensitive_detail_recall")
        cap = self.capability("scope-replace", intended,
                              predecessor_assertion_id=old.assertion.assertion_id,
                              command_type="replace_corrected")
        forged = ConfirmationCapability(
            cap.nonce, "foreign_scope", cap.kind, cap.value, cap.valid_from,
            cap.valid_until, cap.expires_at, cap.request_id,
            cap.predecessor_assertion_id, cap.command_type)
        args = dict(assertion_id=old.assertion.assertion_id, expected_revision=1,
                    request_id="scope-replace", kind=Kind.INTERACTION_BOUNDARY,
                    value=intended, mode=Status.CORRECTED)
        self.assertEqual(self.processor.replace(**args, capability=forged).code,
                         ResultCode.CONFIRMATION_MISMATCH)
        object.__setattr__(cap, "scope", "foreign_scope")
        self.assertEqual(self.processor.replace(**args, capability=cap).code,
                         ResultCode.CONFIRMATION_MISMATCH)
        self.assertNotIn(cap.nonce, self.processor._confirmations)
        self.assertNotIn(id(cap), self.processor._confirmation_identities)

    def test_revoke_and_delete_remove_effective_assertion(self):
        active = self.processor.submit(request_id="a", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        revoked = self.processor.revoke(assertion_id=active.assertion.assertion_id,
                                        expected_revision=1, request_id="rev",
                                        authority_context=self.direct)
        self.assertEqual(revoked.code, ResultCode.REVOKED)
        self.assertFalse(self.processor.effective_active(active.assertion.assertion_id))
        deleted = self.processor.delete(assertion_id=active.assertion.assertion_id,
                                        expected_revision=2, request_id="del",
                                        authority_context=self.direct)
        self.assertEqual(deleted.code, ResultCode.DELETED)
        self.assertIsNone(self.processor.get(active.assertion.assertion_id))

    def test_stale_revision_cannot_revoke(self):
        active = self.processor.submit(request_id="a", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        result = self.processor.revoke(assertion_id=active.assertion.assertion_id,
                                       expected_revision=2, request_id="rev",
                                       authority_context=self.direct)
        self.assertEqual(result.code, ResultCode.STATE_CONFLICT)

    def test_evidence_refs_are_opaque_and_never_dereferenced(self):
        result = self.processor.submit(request_id="a", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                       evidence_refs=("opaque-1", "opaque-2"))
        self.assertEqual(result.assertion.evidence_refs, ("opaque-1", "opaque-2"))

    def test_content_free_errors_and_closed_repr(self):
        secret = "private detail 123"
        result = self.processor.submit(request_id=secret, authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        self.assertEqual(result.code, ResultCode.INVALID_REQUEST)
        self.assertNotIn(secret, repr(result))

    def test_delete_tombstone_is_volatile_and_content_free(self):
        active = self.processor.submit(request_id="a", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
        self.processor.delete(assertion_id=active.assertion.assertion_id, expected_revision=1,
                              request_id="del", authority_context=self.direct)
        self.assertNotIn(active.assertion.assertion_id, self.processor._records)
        tombstone = self.processor._tombstones[active.assertion.assertion_id]
        self.assertNotIn(active.assertion.value.code, repr(tombstone))

    def test_delete_then_replay_purges_assertion_content(self):
        secret_ref = "private-evidence-77"
        active = self.processor.submit(request_id="pre-delete-submit", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY,
                                       value=self.boundary("no_sensitive_detail_recall"),
                                       evidence_refs=(secret_ref,))
        self.capability("delete-cap")
        deleted = self.processor.delete(assertion_id=active.assertion.assertion_id,
                                        expected_revision=1, request_id="delete-request",
                                        authority_context=self.direct)
        self.assertEqual(deleted.code, ResultCode.DELETED)
        for request_id in ("pre-delete-submit", "delete-request"):
            replay = self.processor.submit(request_id=request_id, authority_context=self.direct,
                                           kind=Kind.INTERACTION_BOUNDARY, value=self.boundary())
            self.assertEqual(replay.code, ResultCode.DELETED)
            self.assertIsNone(replay.assertion)
            self.assertNotIn(secret_ref, repr(replay))
        invalid_payload_replay = self.processor.submit(
            request_id="pre-delete-submit", authority_context=self.direct,
            kind="unknown", value={"sensitive": secret_ref})
        self.assertEqual(invalid_payload_replay.code, ResultCode.DELETED)
        visible = repr((self.processor._records, self.processor._tombstones,
                        self.processor._confirmations, self.processor._used_confirmations,
                        self.processor._replays))
        self.assertNotIn(secret_ref, visible)
        self.assertNotIn("no_sensitive_detail_recall", visible)
        self.assertEqual(self.processor._confirmations, {})
        self.assertEqual(self.processor._confirmation_identities, {})
        self.assertEqual(self.processor._consumed_confirmation_identities, {})
        self.assertEqual(self.processor._used_confirmations, set())

    def test_hostile_capability_objects_are_rejected_before_attribute_or_repr(self):
        class HostileCapability:
            @property
            def nonce(self):
                raise AssertionError("nonce accessed")

            def __repr__(self):
                raise AssertionError("repr accessed")

        pending = self.submit_draft()
        old = self.processor.submit(request_id="hostile-old", authority_context=self.direct,
                                    kind=Kind.INTERACTION_BOUNDARY,
                                    value=self.boundary("no_sensitive_detail_recall"))
        hostile = HostileCapability()
        confirm_result = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                                expected_revision=1, capability=hostile)
        replace_result = self.processor.replace(assertion_id=old.assertion.assertion_id,
                                                 expected_revision=1, request_id="hostile-replace",
                                                 kind=Kind.INTERACTION_BOUNDARY,
                                                 value=self.boundary("ask_before_external_side_effect"),
                                                 capability=hostile, mode=Status.CORRECTED)
        self.assertEqual(confirm_result.code, ResultCode.CONFIRMATION_MISMATCH)
        self.assertEqual(replace_result.code, ResultCode.CONFIRMATION_MISMATCH)
        self.assertNotIn("nonce accessed", repr(confirm_result))
        self.assertNotIn("repr accessed", repr(replace_result))

    def test_malicious_nonce_in_exact_capability_is_rejected_safely(self):
        class HostileNonce:
            def __hash__(self):
                raise AssertionError("hash called")

            def __repr__(self):
                raise AssertionError("repr called")

        forged = object.__new__(ConfirmationCapability)
        object.__setattr__(forged, "nonce", HostileNonce())
        result = self.processor.confirm(assertion_id="unknown", expected_revision=1,
                                        capability=forged)
        self.assertEqual(result.code, ResultCode.CONFIRMATION_MISMATCH)

        pending = self.submit_draft("nonce-mutated-draft")
        registered = self.capability("nonce-mutated")
        original_nonce = registered.nonce
        object.__setattr__(registered, "nonce", HostileNonce())
        mutated_result = self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                                expected_revision=1, capability=registered)
        self.assertEqual(mutated_result.code, ResultCode.CONFIRMATION_MISMATCH)
        self.assertNotIn(original_nonce, self.processor._confirmations)
        self.assertNotIn(id(registered), self.processor._confirmation_identities)

    def test_malicious_timezone_returns_fixed_invalid_result(self):
        from datetime import tzinfo

        class BadZone(tzinfo):
            def utcoffset(self, dt):
                raise RuntimeError("private tz failure")

        result = self.processor.submit(request_id="bad-time", authority_context=self.direct,
                                       kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                                       valid_until=datetime(2026, 1, 2, tzinfo=BadZone()))
        self.assertEqual(result.code, ResultCode.INVALID_REQUEST)
        self.assertNotIn("private tz failure", repr(result))

    def test_fingerprint_contains_only_frozen_canonical_fields(self):
        self.processor.submit(request_id="canonical", authority_context=self.direct,
                              kind=Kind.INTERACTION_BOUNDARY, value=self.boundary(),
                              evidence_refs=("ev-b", "ev-a"))
        fingerprint = self.processor._replays["canonical"][0]
        self.assertEqual(set(loads(fingerprint)), {
            "request_id", "command_type", "lineage_id", "target_assertion_id",
            "expected_revision", "predecessor_assertion_id", "scope", "kind",
            "value", "valid_from", "valid_until", "expires_at",
            "authority_capability_nonce", "evidence_refs",
        })
        self.assertEqual(loads(fingerprint)["evidence_refs"], ["ev-a", "ev-b"])
        self.assertNotIn("successor_status", fingerprint)
        self.assertEqual(fingerprint, dumps(loads(fingerprint), ensure_ascii=True,
                                            sort_keys=True, separators=(",", ":")))

    def test_racing_same_confirmation_has_one_transition(self):
        pending = self.submit_draft()
        cap = self.capability("confirm-1")
        results = []
        barrier = threading.Barrier(3)

        def run():
            barrier.wait()
            results.append(self.processor.confirm(assertion_id=pending.assertion.assertion_id,
                                                  expected_revision=1, capability=cap))

        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(result.code is ResultCode.CONFIRMED for result in results), 2)
        self.assertEqual(sum(result.replayed for result in results), 1)
        self.assertEqual(self.processor.get(pending.assertion.assertion_id).revision, 2)


if __name__ == "__main__":
    unittest.main()
