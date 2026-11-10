"""Synthetic-only tests for the isolated Phase 2B repository prototype."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from types import MappingProxyType
from types import SimpleNamespace
from unittest.mock import patch

MODULE_PATH=Path(__file__).resolve().parents[1]/"autonomous_ai"/"relationship_assertion_store.py"
SPEC=importlib.util.spec_from_file_location("synthetic_relationship_assertion_store",MODULE_PATH)
STORE_MODULE=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STORE_MODULE)
CAP_KEYS=STORE_MODULE.CAP_KEYS
ContractError=STORE_MODULE.ContractError
RelationshipAssertionStore=STORE_MODULE.RelationshipAssertionStore
canonical_capability=STORE_MODULE.canonical_capability

KEY = b"synthetic-only-test-key"

class SyntheticGuard:
    def __init__(self, coordinator):
        self.coordinator=coordinator; self.snapshot=MappingProxyType(dict(coordinator.snapshot))
    def assert_valid(self, token):
        if not self.coordinator.valid or token != self.snapshot["fence_token"] or token != self.coordinator.snapshot["fence_token"]: raise RuntimeError("fence")

class SyntheticCoordinator:
    """Test-only lock/condition/fence provider."""
    def __init__(self):
        self.condition=threading.Condition(); self.valid=True; self.active_operations=0; self.restoring=False
        self.snapshot={"mode":"ACTIVE","db_instance_id":"pending","restore_epoch":0,"issuer_id":"synthetic_test_issuer","key_version":"synthetic_v1","fence_token":1}
    def set_db(self,path):
        db=sqlite3.connect(path); self.snapshot["db_instance_id"]=db.execute("select db_instance_id from meta").fetchone()[0]; db.close()
    @contextmanager
    def operation_guard(self,timeout=None):
        deadline=None if timeout is None else time.monotonic()+timeout
        with self.condition:
            while self.snapshot["mode"]!="ACTIVE" or self.restoring:
                remaining=None if deadline is None else deadline-time.monotonic()
                if remaining is not None and remaining<=0: raise RuntimeError("timeout")
                self.condition.wait(remaining)
            self.active_operations+=1
        try:
            if self.snapshot["mode"] != "ACTIVE": raise RuntimeError("pending")
            yield SyntheticGuard(self)
        finally:
            with self.condition:
                self.active_operations-=1; self.condition.notify_all()
    @contextmanager
    def restore_guard(self,timeout=None):
        deadline=None if timeout is None else time.monotonic()+timeout
        with self.condition:
            while self.restoring:
                remaining=None if deadline is None else deadline-time.monotonic()
                if remaining is not None and remaining<=0: raise RuntimeError("timeout")
                self.condition.wait(remaining)
            prior=dict(self.snapshot)
            self.restoring=True
            self.snapshot["previous_restore_epoch"]=prior["restore_epoch"]
            self.snapshot["previous_db_instance_id"]=prior["db_instance_id"]
            self.snapshot["mode"]="RESTORE_PENDING"
            self.snapshot["restore_epoch"]=prior["restore_epoch"]+1
            self.snapshot["fence_token"]=prior["fence_token"]+1
            while self.active_operations:
                remaining=None if deadline is None else deadline-time.monotonic()
                if remaining is not None and remaining<=0:
                    self.restoring=False; self.snapshot.clear(); self.snapshot.update(prior); self.condition.notify_all(); raise RuntimeError("timeout")
                self.condition.wait(remaining)
        try: yield SyntheticGuard(self)
        finally:
            with self.condition:
                self.restoring=False; self.condition.notify_all()
    def complete_restore(self,guard,db_instance_id,restore_epoch):
        guard.assert_valid(guard.snapshot["fence_token"])
        if restore_epoch!=guard.snapshot["restore_epoch"] or db_instance_id==guard.snapshot["previous_db_instance_id"]: raise RuntimeError("invalid reconciliation")
        with self.condition:
            self.snapshot.update({"db_instance_id":db_instance_id,"restore_epoch":restore_epoch,"mode":"ACTIVE"}); self.condition.notify_all()

class SyntheticVerifier:
    def verify(self,capability,signature,snapshot):
        expected=hmac.new(KEY,canonical_capability(capability),hashlib.sha256).digest()
        return hmac.compare_digest(expected,signature) and capability["issuer_id"]==snapshot["issuer_id"] and capability["key_version"]==snapshot["key_version"] and capability["db_instance_id"]==snapshot["db_instance_id"] and capability["restore_epoch"]==snapshot["restore_epoch"] and capability["issued_at"]<=timestamp() and capability["capability_expires_at"]>timestamp()

class BlockingVerifier(SyntheticVerifier):
    def __init__(self): self.entered=threading.Event(); self.release=threading.Event(); self.immutable=True
    def verify(self,capability,signature,snapshot):
        try:
            capability["value"]["boundary_code"]="mutated"
            self.immutable=False
        except TypeError: pass
        try:
            capability["evidence_refs"].append("mutated")
            self.immutable=False
        except AttributeError: pass
        self.entered.set(); self.release.wait(2)
        return self.immutable and super().verify(capability,signature,snapshot)

def signed(cap): return hmac.new(KEY,canonical_capability(cap),hashlib.sha256).digest()
def timestamp(dt=None): return (dt or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

def timed_cap(command="create_direct", *, now, **kw):
    kw.setdefault("issued_at",timestamp(now-timedelta(seconds=2)))
    kw.setdefault("capability_expires_at",timestamp(now+timedelta(days=2)))
    return cap(command,**kw)

def cap(command="create_direct", **kw):
    c={"capability_version":1,"command_type":command,"request_id":"req-"+str(os.urandom(4).hex()),"scope":"user_agent_pair","kind":"interaction_boundary","value":{"boundary_code":"ask_before_external_side_effect","setting":"enabled"},"evidence_refs":[],"valid_from":None,"valid_until":None,"expires_at":None,"target_assertion_id":None,"expected_revision":None,"lineage_id":None,"predecessor_assertion_id":None,"expected_predecessor_revision":None,"nonce":"nonce-"+os.urandom(4).hex(),"issuer_id":"synthetic_test_issuer","key_version":"synthetic_v1","restore_epoch":0,"db_instance_id":"pending","issued_at":timestamp(),"capability_expires_at":timestamp(datetime.now(timezone.utc)+timedelta(minutes=5))}
    c.update(kw); return c

class RelationshipAssertionStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=os.path.join(self.tmp.name,"isolated.sqlite3"); self.coordinator=SyntheticCoordinator()
        self.store=RelationshipAssertionStore(self.path,synthetic_only=True,verifier=SyntheticVerifier(),coordinator=self.coordinator)
        self.coordinator.set_db(self.path)
    def run_cap(self,c,*,bind_instance=True):
        if bind_instance: c["db_instance_id"]=self.coordinator.snapshot["db_instance_id"]
        sig=signed(c); return self.store.execute(c,sig)
    def db(self): return sqlite3.connect(self.path)
    def raw_assertion(self,assertion_id):
        db=self.db()
        try:
            r=db.execute("select assertion_id,lineage_id,revision,scope,kind,code,setting,owner,authority,source_class,status,created_at,confirmed_at,valid_from,valid_until,expires_at,revoked_at from assertion_revisions where assertion_id=?",(assertion_id,)).fetchone()
            if r is None: return None
            evidence=[x[0] for x in db.execute("select evidence_ref from assertion_evidence where assertion_id=? order by evidence_ref",(assertion_id,))]
            return dict(zip(("assertion_id","lineage_id","revision","scope","kind","code","setting","owner","authority","source_class","status","created_at","confirmed_at","valid_from","valid_until","expires_at","revoked_at"),r),evidence_refs=evidence)
        finally: db.close()

    def test_exact_objects_user_version_foreign_keys_and_nonce_shape(self):
        db=self.db(); self.assertEqual(db.execute("pragma user_version").fetchone()[0],1)
        names={r[0] for r in db.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")}
        self.assertEqual(names,{"meta","lineages","assertion_revisions","assertion_evidence","request_receipts","nonce_consumptions","lineage_tombstones"})
        self.assertEqual([r[1] for r in db.execute("pragma table_info(nonce_consumptions)")],["nonce","issuer_id","key_version","restore_epoch","consumed_at"])
        self.assertEqual(db.execute("pragma foreign_key_list(nonce_consumptions)").fetchall(),[])
        self.assertEqual(db.execute("pragma foreign_keys").fetchone(),(0,)); db.close()
        c=self.store._connect(); self.assertEqual(c.execute("pragma foreign_keys").fetchone(),(1,)); c.close()

    def test_rejects_null_identity_and_invalid_receipt_combinations(self):
        db=self._conn();
        with self.assertRaises(sqlite3.IntegrityError): db.execute("insert into lineages values(NULL,?)",(timestamp(),))
        with self.assertRaises(sqlite3.IntegrityError): db.execute("insert into nonce_consumptions values(NULL,'synthetic_test_issuer','synthetic_v1',0,?)",(timestamp(),))
        with self.assertRaises(sqlite3.IntegrityError): db.execute("insert into request_receipts values('r','confirm','accepted','bad','active',1,?,'processed')",(timestamp(),))
        db.execute("insert into request_receipts values('direct-nonce-used','create_direct','nonce_used',NULL,NULL,NULL,?,'processed')",(timestamp(),))
        db.execute("insert into request_receipts values('draft-nonce-used','create_draft','nonce_used',NULL,NULL,NULL,?,'processed')",(timestamp(),))
        with self.assertRaises(sqlite3.IntegrityError): db.execute("insert into request_receipts values('confirm-invalid-body','confirm','confirmed',NULL,NULL,NULL,?,'processed')",(timestamp(),))
        db.rollback(); db.close()

    def _conn(self):
        db=self.db(); db.execute("pragma foreign_keys=on"); return db

    def test_canonical_capability_requires_exact_key_set(self):
        c=cap(); self.assertEqual(set(c),CAP_KEYS); canonical_capability(c)
        for altered in ({**c,"extra":1},{k:v for k,v in c.items() if k!="nonce"}):
            with self.assertRaises(ContractError): canonical_capability(altered)

    def test_capability_is_deeply_frozen_before_blocking_verification(self):
        verifier=BlockingVerifier(); self.store.verifier=verifier
        c=cap(evidence_refs=["ev-a"]); outcomes=[]
        thread=threading.Thread(target=lambda: outcomes.append(self.run_cap(c)))
        thread.start(); self.assertTrue(verifier.entered.wait(1))
        c["value"]["boundary_code"]="no_sensitive_detail_recall"; c["evidence_refs"][0]="ev-b"; c["evidence_refs"].append("ev-c")
        verifier.release.set(); thread.join(3)
        self.assertFalse(thread.is_alive()); self.assertTrue(verifier.immutable); self.assertEqual(outcomes[0]["outcome"],"accepted")
        row=self.store.read_assertion(outcomes[0]["result_id"])
        self.assertEqual(row["code"],"ask_before_external_side_effect"); self.assertEqual(row["evidence_refs"],["ev-a"])

    def test_nested_custom_mapping_list_and_objects_fail_closed_without_leak(self):
        class EvilDict(dict): pass
        class EvilList(list): pass
        class SecretObject:
            @property
            def value(self): raise RuntimeError("secret-property")
            def __repr__(self): return "secret-repr"
        variants=[]
        a=cap(); a["value"]=EvilDict(a["value"]); variants.append(a)
        b=cap(); b["evidence_refs"]=EvilList(b["evidence_refs"]); variants.append(b)
        c=cap(); c["value"]["setting"]=SecretObject(); variants.append(c)
        for bad in variants:
            with self.assertRaises(ContractError) as caught: self.store.execute(bad,signed(bad))
            self.assertNotIn("secret",str(caught.exception)); self.assertNotIn("secret",repr(caught.exception))

    def test_interval_conflict_matrix_handles_duplicates_opposites_and_future_overlap(self):
        base=datetime.now(timezone.utc); now=timestamp(base)
        def create(req,code="ask_before_external_side_effect",setting="enabled",start=0,end=3600):
            c=timed_cap(now=base,request_id=req,nonce="nonce-"+req,value={"boundary_code":code,"setting":setting},valid_from=timestamp(base+timedelta(seconds=start)),valid_until=timestamp(base+timedelta(seconds=end)))
            with patch.object(STORE_MODULE,"_now",return_value=now): return self.run_cap(c)
        self.assertEqual(create("overlap-first")["outcome"],"accepted")
        self.assertEqual(create("overlap-duplicate",setting="enabled",start=1800,end=4000)["outcome"],"assertion_conflict")
        self.assertEqual(create("overlap-opposite",setting="disabled",start=1800,end=4000)["outcome"],"assertion_conflict")
        self.assertEqual(create("nonoverlap",setting="disabled",start=3600,end=7200)["outcome"],"accepted")
        self.assertEqual(create("future-overlap",setting="enabled",start=7100,end=8000)["outcome"],"assertion_conflict")
        self.assertEqual(create("different-code","no_sensitive_detail_recall",start=0,end=3600)["outcome"],"accepted")

    def test_confirm_correct_and_supersede_conflicts_leave_rows_unchanged(self):
        base=datetime.now(timezone.utc); now=timestamp(base); upper=timestamp(base+timedelta(hours=2))
        def run_at(c):
            with patch.object(STORE_MODULE,"_now",return_value=now): return self.run_cap(c)
        incumbent=timed_cap(now=base,request_id="incumbent",nonce="incumbent-n",valid_from=now,valid_until=upper)
        self.assertEqual(run_at(incumbent)["outcome"],"accepted")
        draft=timed_cap("create_draft",now=base,request_id="draft-conflict",nonce="draft-conflict-n",valid_from=now,valid_until=upper)
        pending_result=run_at(draft); self.assertEqual(pending_result["outcome"],"pending_confirmation")
        pending=self.raw_assertion(pending_result["result_id"])
        confirmation=timed_cap("confirm",now=base,request_id="confirm-conflict",nonce="confirm-conflict-n",target_assertion_id=pending["assertion_id"],expected_revision=1,lineage_id=pending["lineage_id"],valid_from=pending["valid_from"],valid_until=pending["valid_until"],expires_at=pending["expires_at"])
        self.assertEqual(run_at(confirmation)["outcome"],"assertion_conflict")
        self.assertEqual(self.raw_assertion(pending["assertion_id"])["status"],"pending_confirmation")
        for command,preference in (("correct","concise_responses"),("supersede","ask_one_question_at_a_time")):
            seed=timed_cap(now=base,request_id=f"seed-{command}",nonce=f"seed-{command}-n",kind="communication_preference",value={"preference_code":preference,"setting":"enabled"},valid_from=now,valid_until=upper)
            made=run_at(seed); self.assertEqual(made["outcome"],"accepted")
            target=self.store.read_assertion(made["result_id"])
            replacement=timed_cap(command,now=base,request_id=f"replace-{command}",nonce=f"replace-{command}-n",target_assertion_id=target["assertion_id"],expected_revision=1,lineage_id=target["lineage_id"],predecessor_assertion_id=target["assertion_id"],expected_predecessor_revision=1,kind="interaction_boundary",value={"boundary_code":"ask_before_external_side_effect","setting":"enabled"},valid_from=now,valid_until=upper)
            self.assertEqual(run_at(replacement)["outcome"],"assertion_conflict")
            self.assertEqual(self.raw_assertion(target["assertion_id"])["status"],"active")
            db=self.db(); self.assertEqual(db.execute("select count(*) from assertion_revisions where lineage_id=?",(target["lineage_id"],)).fetchone()[0],1); db.close()

    def test_due_transitions_materialize_expired_but_delete_remains_allowed(self):
        base=datetime.now(timezone.utc); due=base+timedelta(hours=1)
        now=timestamp(base); upper=timestamp(due); later=timestamp(base+timedelta(hours=3))
        def run_at(c,when):
            with patch.object(STORE_MODULE,"_now",return_value=timestamp(when)): return self.run_cap(c)
        for command in ("revoke","correct","supersede"):
            direct=timed_cap(now=base,request_id=f"due-seed-{command}",nonce=f"due-seed-{command}-n",valid_from=now,valid_until=upper)
            made=run_at(direct,base); row=self.store.read_assertion(made["result_id"])
            if command=="revoke": fields={"kind":row["kind"],"value":{"boundary_code":row["code"],"setting":row["setting"]},"valid_from":row["valid_from"],"valid_until":row["valid_until"],"expires_at":row["expires_at"]}
            else: fields={"valid_from":timestamp(due),"valid_until":later}
            transition=timed_cap(command,now=base,request_id=f"due-{command}",nonce=f"due-{command}-n",target_assertion_id=row["assertion_id"],expected_revision=1,lineage_id=row["lineage_id"],predecessor_assertion_id=row["assertion_id"] if command!="revoke" else None,expected_predecessor_revision=1 if command!="revoke" else None,**fields)
            result=run_at(transition,due); self.assertEqual(result["outcome"],"expired")
            self.assertEqual(self.raw_assertion(row["assertion_id"])["status"],"expired")
            deletion=timed_cap("delete_lineage",now=base,request_id=f"delete-due-{command}",nonce=f"delete-due-{command}-n",kind=None,value=None,evidence_refs=None,valid_from=None,valid_until=None,expires_at=None,target_assertion_id=row["assertion_id"],expected_revision=1,lineage_id=row["lineage_id"])
            self.assertEqual(run_at(deletion,due)["outcome"],"deleted")

        pending=timed_cap("create_draft",now=base,request_id="due-pending",nonce="due-pending-n",valid_from=now,valid_until=upper)
        pending_result=run_at(pending,base); pending_row=self.raw_assertion(pending_result["result_id"])
        confirm=timed_cap("confirm",now=base,request_id="due-confirm",nonce="due-confirm-n",target_assertion_id=pending_row["assertion_id"],expected_revision=1,lineage_id=pending_row["lineage_id"],valid_from=pending_row["valid_from"],valid_until=pending_row["valid_until"],expires_at=pending_row["expires_at"])
        self.assertEqual(run_at(confirm,due)["outcome"],"expired")
        self.assertEqual(self.raw_assertion(pending_row["assertion_id"])["status"],"expired")

    def test_expired_replacement_does_not_terminalize_predecessor(self):
        base=datetime.now(timezone.utc); now=timestamp(base); upper=timestamp(base+timedelta(hours=2))
        with patch.object(STORE_MODULE,"_now",return_value=now):
            created=self.run_cap(timed_cap(now=base,request_id="replace-source",nonce="replace-source-n",valid_from=now,valid_until=upper))
        old=self.store.read_assertion(created["result_id"])
        expired=timed_cap("correct",now=base,request_id="replace-expired",nonce="replace-expired-n",target_assertion_id=old["assertion_id"],expected_revision=1,lineage_id=old["lineage_id"],predecessor_assertion_id=old["assertion_id"],expected_predecessor_revision=1,valid_from=timestamp(base-timedelta(hours=1)),valid_until=now)
        with patch.object(STORE_MODULE,"_now",return_value=now): self.assertEqual(self.run_cap(expired)["outcome"],"expired")
        self.assertEqual(self.raw_assertion(old["assertion_id"])["status"],"active")

    def test_create_expiry_bounds_are_exclusive_and_reads_hide_future_or_due_rows(self):
        base=datetime.now(timezone.utc); now=timestamp(base)
        def at(c,when):
            with patch.object(STORE_MODULE,"_now",return_value=timestamp(when)): return self.run_cap(c)
        exact=timed_cap(now=base,request_id="exact-expiry",nonce="exact-expiry",valid_until=now)
        past=timed_cap(now=base,request_id="past-expiry",nonce="past-expiry",expires_at=timestamp(base-timedelta(microseconds=1)))
        self.assertEqual(at(exact,base)["outcome"],"expired"); self.assertEqual(at(past,base)["outcome"],"expired")
        future=timed_cap(now=base,request_id="future-start",nonce="future-start",valid_from=timestamp(base+timedelta(seconds=10)),valid_until=timestamp(base+timedelta(seconds=20)))
        created=at(future,base); self.assertEqual(created["outcome"],"accepted")
        lineage=self.store.read_assertion(created["result_id"])
        self.assertIsNone(lineage)
        with patch.object(STORE_MODULE,"_now",return_value=timestamp(base+timedelta(seconds=10))):
            self.assertIsNotNone(self.store.read_assertion(created["result_id"]))
        with patch.object(STORE_MODULE,"_now",return_value=timestamp(base+timedelta(seconds=20))):
            self.assertIsNone(self.store.read_assertion(created["result_id"]))
            self.assertIsNone(self.store.get_current(self.raw_assertion(created["result_id"])["lineage_id"]))

        for command in ("create_direct","create_draft"):
            for suffix,bound in (("exact",now),("past",timestamp(base-timedelta(microseconds=1)))):
                result=at(timed_cap(command,now=base,request_id=f"{command}-{suffix}",nonce=f"{command}-{suffix}-n",expires_at=bound),base)
                self.assertEqual(result["outcome"],"expired")

    def test_direct_create_and_generic_replay_do_not_reexecute_changed_payload(self):
        c=cap(); first=self.run_cap(c); self.assertEqual(first["outcome"],"accepted"); self.assertEqual(first["result_status"],"active")
        changed=dict(c); changed["value"]={"boundary_code":"no_sensitive_detail_recall","setting":"disabled"}
        reopened=RelationshipAssertionStore(self.path,synthetic_only=True,verifier=SyntheticVerifier(),coordinator=self.coordinator)
        replay=reopened.execute(changed,signed(changed)); self.assertTrue(replay["replayed"]); self.assertEqual(replay["result_id"],first["result_id"])
        db=self.db(); self.assertEqual(db.execute("select count(*) from assertion_revisions").fetchone()[0],1); self.assertEqual(db.execute("select count(*) from nonce_consumptions").fetchone()[0],1); db.close()

    def test_draft_confirm_requires_exact_pending_fields(self):
        draft=cap("create_draft",request_id="draft",nonce="nonce-draft")
        made=self.run_cap(draft); self.assertEqual(made["outcome"],"pending_confirmation")
        db=self.db(); row=db.execute("select lineage_id,assertion_id from assertion_revisions").fetchone(); db.close()
        confirm=cap("confirm",request_id="confirm",nonce="nonce-confirm",target_assertion_id=row[1],expected_revision=1,lineage_id=row[0])
        confirm["db_instance_id"]=self.coordinator.snapshot["db_instance_id"]
        # Exact confirmation requires non-null validity/expiry fields, matching the pending row.
        confirm["valid_from"]=timestamp(); confirm["valid_until"]=timestamp(datetime.now(timezone.utc)+timedelta(hours=1)); confirm["expires_at"]=timestamp(datetime.now(timezone.utc)+timedelta(days=1))
        self.assertEqual(self.store.execute(confirm,signed(confirm))["outcome"],"assertion_conflict")
        db=self.db(); self.assertEqual(db.execute("select status from assertion_revisions").fetchone()[0],"pending_confirmation"); db.close()

    def test_exact_draft_confirmation_activates_without_changing_bound_fields(self):
        draft=cap("create_draft",request_id="draft-exact",nonce="nonce-exact",evidence_refs=["ev-a"],valid_from=timestamp(),valid_until=timestamp(datetime.now(timezone.utc)+timedelta(hours=1)),expires_at=timestamp(datetime.now(timezone.utc)+timedelta(days=1)))
        made=self.run_cap(draft); self.assertEqual(made["outcome"],"pending_confirmation")
        row=self.raw_assertion(made["result_id"])
        self.assertIsNone(self.store.read_assertion(made["result_id"]))
        confirm=cap("confirm",request_id="confirm-exact",nonce="nonce-confirm-exact",target_assertion_id=row["assertion_id"],expected_revision=1,lineage_id=row["lineage_id"],evidence_refs=["ev-a"],valid_from=row["valid_from"],valid_until=row["valid_until"],expires_at=row["expires_at"])
        self.assertEqual(self.run_cap(confirm)["outcome"],"confirmed")
        after=self.store.read_assertion(row["assertion_id"])
        self.assertEqual((after["kind"],after["code"],after["evidence_refs"],after["valid_from"],after["valid_until"],after["expires_at"]),(row["kind"],row["code"],row["evidence_refs"],row["valid_from"],row["valid_until"],row["expires_at"]))

    def test_correct_supersede_revoke_cas_and_nonce_reuse(self):
        first=self.run_cap(cap()); row=self.store.read_assertion(first["result_id"])
        correction=cap("correct",request_id="correct",nonce="nonce-correct",target_assertion_id=row["assertion_id"],expected_revision=1,lineage_id=row["lineage_id"],predecessor_assertion_id=row["assertion_id"],expected_predecessor_revision=1,value={"boundary_code":"no_sensitive_detail_recall","setting":"enabled"})
        second=self.run_cap(correction); self.assertEqual((second["outcome"],second["result_revision"]),("corrected",2))
        new=self.store.read_assertion(second["result_id"])
        revoke=cap("revoke",request_id="revoke",nonce="nonce-revoke",target_assertion_id=new["assertion_id"],expected_revision=2,lineage_id=row["lineage_id"],value={"boundary_code":"no_sensitive_detail_recall","setting":"enabled"},valid_from=new["valid_from"],valid_until=new["valid_until"],expires_at=new["expires_at"])
        self.assertEqual(self.run_cap(revoke)["outcome"],"revoked")
        dup=cap(request_id="nonce-dup",nonce="nonce-revoke")
        self.assertEqual(self.run_cap(dup)["outcome"],"nonce_used")

    def test_expiry_and_precommit_rollback_consume_nothing(self):
        expired=cap(request_id="expired",nonce="expired-nonce",expires_at=timestamp(datetime.now(timezone.utc)-timedelta(seconds=1)))
        self.assertEqual(self.run_cap(expired)["outcome"],"expired")
        self.coordinator.valid=False
        with self.assertRaises(ContractError): self.run_cap(cap(request_id="rolled",nonce="rolled-nonce"))
        self.coordinator.valid=True
        db=self.db(); self.assertEqual(db.execute("select count(*) from nonce_consumptions where nonce='rolled-nonce'").fetchone()[0],0); self.assertEqual(db.execute("select count(*) from request_receipts where request_id='rolled'").fetchone()[0],0); db.close()

    def test_restore_reconciliation_invalidates_old_epoch_capability(self):
        old=cap(request_id="old-epoch",nonce="old-epoch-nonce",db_instance_id=self.coordinator.snapshot["db_instance_id"],restore_epoch=self.coordinator.snapshot["restore_epoch"])
        old_signature=signed(old)
        with self.store.restore() as guard: self.store.reconcile_restore(guard,"restored-instance",1)
        with self.assertRaises(ContractError): self.store.execute(old,old_signature)
        self.assertEqual(self.coordinator.snapshot["mode"],"ACTIVE")

    def test_restore_pending_rejects_normal_operations_and_timeout_is_nonmutating(self):
        before=os.path.getsize(self.path)
        started=time.monotonic()
        with self.coordinator.restore_guard():
            with patch.object(self.store,"_connect",side_effect=sqlite3.OperationalError("secret db path")) as open_db:
                with self.assertRaises(ContractError): self.run_cap(cap())
                with self.assertRaises(ContractError): self.store.get_current("lineage")
                open_db.assert_not_called()
            self.assertLess(time.monotonic()-started,2)
        self.assertEqual(os.path.getsize(self.path),before)
        self.assertEqual(self.coordinator.snapshot["mode"],"RESTORE_PENDING")

    def test_restore_guard_timeout_waiting_for_operation_leaves_db_untouched(self):
        entered=threading.Event(); release=threading.Event()
        def hold_operation():
            with self.coordinator.operation_guard(): entered.set(); release.wait(2)
        thread=threading.Thread(target=hold_operation); thread.start(); self.assertTrue(entered.wait(1))
        before=os.path.getsize(self.path); prior=(self.coordinator.snapshot["restore_epoch"],self.coordinator.snapshot["fence_token"])
        with self.assertRaises(ContractError):
            with self.store.restore(timeout=0.01): pass
        self.assertEqual(os.path.getsize(self.path),before); self.assertEqual(self.coordinator.snapshot["mode"],"ACTIVE")
        self.assertEqual((self.coordinator.snapshot["restore_epoch"],self.coordinator.snapshot["fence_token"]),prior)
        release.set(); thread.join(2); self.assertFalse(thread.is_alive())

    def test_restore_rejects_unbounded_invalid_same_epoch_and_same_instance(self):
        for timeout in (None,-1,float("inf"),float("nan")):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ContractError): self.store.restore(timeout=timeout).__enter__()
        previous=self.coordinator.snapshot["db_instance_id"]; previous_epoch=self.coordinator.snapshot["restore_epoch"]
        with self.store.restore() as guard:
            for instance,epoch in (("fresh-instance",previous_epoch),(previous,guard.snapshot["restore_epoch"])):
                with self.subTest(instance=instance,epoch=epoch):
                    with self.assertRaises(ContractError): self.store.reconcile_restore(guard,instance,epoch)
            db=self.db(); self.assertEqual(db.execute("select db_instance_id,restore_epoch from meta").fetchone(),(previous,previous_epoch)); db.close()

    def test_restore_crash_keeps_pending_and_recovery_uses_new_epoch(self):
        prior_epoch=self.coordinator.snapshot["restore_epoch"]
        with self.assertRaises(ContractError):
            with self.store.restore() as guard: raise RuntimeError("synthetic interruption")
        self.assertEqual(self.coordinator.snapshot["mode"],"RESTORE_PENDING")
        self.assertGreater(self.coordinator.snapshot["restore_epoch"],prior_epoch)
        with self.store.restore() as recovery:
            self.store.reconcile_restore(recovery,"recovered-instance",recovery.snapshot["restore_epoch"])
        self.assertEqual(self.coordinator.snapshot["mode"],"ACTIVE")

    def test_unexpected_read_restore_and_reconcile_errors_are_content_free(self):
        with patch.object(self.store,"_connect",side_effect=sqlite3.OperationalError("secret database path")):
            for operation in (lambda:self.store.get_current("valid-lineage"),lambda:self.store.read_assertion("valid-assertion")):
                with self.subTest(operation=operation), self.assertRaises(ContractError) as caught: operation()
                self.assertNotIn("secret",str(caught.exception))
                self.assertNotIn("database path",repr(caught.exception))

        with patch.object(self.coordinator,"restore_guard",side_effect=RuntimeError("secret coordinator state")):
            with self.assertRaises(ContractError) as caught:
                with self.store.restore(): pass
            self.assertNotIn("secret",str(caught.exception))

        with self.store.restore() as guard:
            with patch.object(self.store,"_connect",side_effect=sqlite3.OperationalError("secret database path")):
                with self.assertRaises(ContractError) as caught: self.store.reconcile_restore(guard,"fresh-instance",guard.snapshot["restore_epoch"])
                self.assertNotIn("secret",str(caught.exception))

    def test_restore_timeout_requires_finite_explicit_bound(self):
        self.assertEqual(self.coordinator.snapshot["mode"],"ACTIVE")
        with self.assertRaises(ContractError):
            with self.store.restore(timeout=None): pass

    def test_concurrent_duplicate_nonce_has_one_mutation(self):
        shared_nonce="shared-nonce"
        caps=[cap(request_id=f"race-{i}",nonce=shared_nonce,value={"boundary_code":code,"setting":"enabled"}) for i,code in enumerate(("ask_before_external_side_effect","no_sensitive_detail_recall"))]
        results=[]; errors=[]
        def worker(item):
            try: results.append(self.run_cap(item))
            except Exception as exc: errors.append(exc)
        threads=[threading.Thread(target=worker,args=(item,)) for item in caps]
        [t.start() for t in threads]; [t.join(5) for t in threads]
        self.assertFalse(errors); self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sorted(x["outcome"] for x in results),["accepted","nonce_used"])
        db=self.db(); self.assertEqual(db.execute("select count(*) from assertion_revisions").fetchone()[0],1); self.assertEqual(db.execute("select count(*) from nonce_consumptions where nonce=?",(shared_nonce,)).fetchone()[0],1); db.close()

    def test_create_commands_write_nonce_used_receipts_without_mutation(self):
        first=cap(request_id="nonce-first",nonce="create-shared"); self.assertEqual(self.run_cap(first)["outcome"],"accepted")
        direct=cap(request_id="nonce-direct-duplicate",nonce="create-shared")
        draft=cap("create_draft",request_id="nonce-draft-duplicate",nonce="create-shared")
        self.assertEqual(self.run_cap(direct)["outcome"],"nonce_used")
        self.assertEqual(self.run_cap(draft)["outcome"],"nonce_used")
        db=self.db();
        self.assertEqual(db.execute("select command_type,outcome,result_id,result_status,result_revision,sentinel from request_receipts where request_id='nonce-direct-duplicate'").fetchone(),("create_direct","nonce_used",None,None,None,"processed"))
        self.assertEqual(db.execute("select command_type,outcome,result_id,result_status,result_revision,sentinel from request_receipts where request_id='nonce-draft-duplicate'").fetchone(),("create_draft","nonce_used",None,None,None,"processed"))
        self.assertEqual(db.execute("select count(*) from assertion_revisions").fetchone()[0],1); db.close()

    def test_nonce_insert_integrity_error_rolls_back_staged_mutation_to_fixed_receipt(self):
        inner=self.db(); inner.execute("pragma foreign_keys=on")
        class FailingNonceConnection:
            def __getattr__(self,name): return getattr(inner,name)
            def execute(self,sql,*args):
                if sql.lower().startswith("insert into nonce_consumptions"): raise sqlite3.IntegrityError("secret nonce detail")
                return inner.execute(sql,*args)
            def close(self): inner.close()
        proxy=FailingNonceConnection()
        with patch.object(self.store,"_connect",return_value=proxy):
            result=self.run_cap(cap(request_id="forced-nonce-conflict",nonce="forced-nonce-conflict"))
        self.assertEqual(result["outcome"],"nonce_used")
        db=self.db(); self.assertEqual(db.execute("select count(*) from assertion_revisions").fetchone()[0],0)
        self.assertEqual(db.execute("select outcome,result_id,result_status,result_revision from request_receipts where request_id='forced-nonce-conflict'").fetchone(),("nonce_used",None,None,None))
        self.assertEqual(db.execute("select count(*) from nonce_consumptions").fetchone()[0],0); db.close()

    def test_deterministic_uuid_collisions_return_fixed_conflict_without_overwrite(self):
        tombstone_id="fixed-lineage"
        db=self.db(); db.execute("insert into lineage_tombstones values(?,1,?,'deleted',0)",(tombstone_id,timestamp())); db.commit(); db.close()
        with patch.object(STORE_MODULE.uuid,"uuid4",return_value=SimpleNamespace(hex=tombstone_id)):
            self.assertEqual(self.run_cap(cap(request_id="lineage-collision",nonce="lineage-collision-n"))["outcome"],"assertion_conflict")
        with patch.object(STORE_MODULE.uuid,"uuid4",side_effect=[SimpleNamespace(hex="fresh-lineage"),SimpleNamespace(hex="fixed-assertion")]):
            first=self.run_cap(cap(request_id="assertion-seed",nonce="assertion-seed-n"))
        self.assertEqual(first["outcome"],"accepted")
        different=cap(request_id="assertion-collision",nonce="assertion-collision-n",kind="communication_preference",value={"preference_code":"concise_responses","setting":"enabled"})
        with patch.object(STORE_MODULE.uuid,"uuid4",side_effect=[SimpleNamespace(hex="other-lineage"),SimpleNamespace(hex="fixed-assertion")]):
            self.assertEqual(self.run_cap(different)["outcome"],"assertion_conflict")
        db=self.db(); self.assertEqual(db.execute("select count(*) from assertion_revisions where assertion_id='fixed-assertion'").fetchone()[0],1); self.assertEqual(db.execute("select count(*) from lineages where lineage_id='other-lineage'").fetchone()[0],0); db.close()

    def test_delete_scrubs_all_receipt_command_families_and_postcommit_read_is_deleted(self):
        direct=self.run_cap(cap(request_id="del-direct",nonce="del-direct-n")); row=self.store.read_assertion(direct["result_id"])
        change=cap("supersede",request_id="del-supersede",nonce="del-supersede-n",target_assertion_id=row["assertion_id"],expected_revision=1,lineage_id=row["lineage_id"],predecessor_assertion_id=row["assertion_id"],expected_predecessor_revision=1,value={"boundary_code":"no_sensitive_detail_recall","setting":"enabled"})
        successor=self.run_cap(change); current=self.store.read_assertion(successor["result_id"])
        revoke=cap("revoke",request_id="del-revoke",nonce="del-revoke-n",target_assertion_id=current["assertion_id"],expected_revision=2,lineage_id=row["lineage_id"],value={"boundary_code":current["code"],"setting":current["setting"]},valid_from=current["valid_from"],valid_until=current["valid_until"],expires_at=current["expires_at"],evidence_refs=current["evidence_refs"])
        self.assertEqual(self.run_cap(revoke)["outcome"],"revoked")
        delete=cap("delete_lineage",request_id="del-all",nonce="del-all-n",kind=None,value=None,evidence_refs=None,valid_from=None,valid_until=None,expires_at=None,target_assertion_id=current["assertion_id"],expected_revision=2,lineage_id=row["lineage_id"])
        self.assertEqual(self.run_cap(delete)["outcome"],"deleted")
        read=[]; t=threading.Thread(target=lambda:read.append(self.store.get_current(row["lineage_id"]))); t.start(); t.join(2)
        self.assertFalse(t.is_alive()); self.assertEqual(read,[{"outcome":"deleted"}])
        db=self.db(); receipts=db.execute("select request_id,sentinel,outcome,result_id,result_status,result_revision from request_receipts where request_id in ('del-direct','del-supersede','del-revoke','del-all')").fetchall(); db.close()
        self.assertEqual(len(receipts),4); self.assertTrue(all(r[1:]==("deleted","deleted",None,None,None) for r in receipts))
        draft=self.run_cap(cap("create_draft",request_id="del-draft",nonce="del-draft-n")); pending=self.raw_assertion(draft["result_id"])
        confirm=cap("confirm",request_id="del-confirm",nonce="del-confirm-n",target_assertion_id=pending["assertion_id"],expected_revision=1,lineage_id=pending["lineage_id"],kind=pending["kind"],value={"boundary_code":pending["code"],"setting":pending["setting"]},evidence_refs=pending["evidence_refs"],valid_from=pending["valid_from"],valid_until=pending["valid_until"],expires_at=pending["expires_at"])
        self.assertEqual(self.run_cap(confirm)["outcome"],"confirmed")
        del_draft=cap("delete_lineage",request_id="del-draft-lineage",nonce="del-draft-lineage-n",kind=None,value=None,evidence_refs=None,valid_from=None,valid_until=None,expires_at=None,target_assertion_id=pending["assertion_id"],expected_revision=1,lineage_id=pending["lineage_id"])
        self.assertEqual(self.run_cap(del_draft)["outcome"],"deleted")
        db=self.db(); draft_receipts=db.execute("select request_id,sentinel,outcome,result_id,result_status,result_revision from request_receipts where request_id in ('del-draft','del-confirm','del-draft-lineage')").fetchall(); db.close()
        self.assertEqual(len(draft_receipts),3); self.assertTrue(all(r[1:]==("deleted","deleted",None,None,None) for r in draft_receipts))

    def test_supersede_and_stale_revision_result(self):
        first=self.run_cap(cap()); row=self.store.read_assertion(first["result_id"])
        stale=cap("revoke",request_id="stale",nonce="stale-nonce",target_assertion_id=row["assertion_id"],expected_revision=4,lineage_id=row["lineage_id"])
        self.assertEqual(self.run_cap(stale)["outcome"],"stale_revision")
        sup=cap("supersede",request_id="sup",nonce="sup-nonce",target_assertion_id=row["assertion_id"],expected_revision=1,lineage_id=row["lineage_id"],predecessor_assertion_id=row["assertion_id"],expected_predecessor_revision=1,value={"boundary_code":"no_sensitive_detail_recall","setting":"enabled"})
        result=self.run_cap(sup); self.assertEqual((result["outcome"],result["result_revision"]),("superseded",2))
        self.assertEqual(self.store.read_assertion(row["assertion_id"]),None)

    def test_missing_partial_extra_and_corrupt_schema_fail_closed(self):
        for name,setup in (("partial",lambda d:d.execute("create table partial(x)")),("missing",lambda d:d.execute("create table meta(x)")),("corrupt",lambda d:d.execute("pragma user_version=1"))):
            p=os.path.join(self.tmp.name,name+".db"); d=sqlite3.connect(p); setup(d); d.commit(); d.close()
            with self.assertRaises(ContractError): RelationshipAssertionStore(p,synthetic_only=True,verifier=SyntheticVerifier(),coordinator=self.coordinator)

    def test_hostile_mapping_is_rejected_without_repr_leak(self):
        class Hostile(dict):
            def __repr__(self): raise RuntimeError("secret payload")
        with self.assertRaises(ContractError) as caught: self.store.execute(Hostile(),b"bad")
        self.assertNotIn("secret payload",str(caught.exception))

    def test_all_authoritative_schema_definitions_reopen_without_repair(self):
        reopened=RelationshipAssertionStore(self.path,synthetic_only=True,verifier=SyntheticVerifier(),coordinator=self.coordinator)
        self.assertEqual(reopened.path,self.path)

    def test_prototype_has_no_forbidden_module_imports_or_main_store_side_effect(self):
        source_path=os.path.join(os.path.dirname(__file__),"..","autonomous_ai","relationship_assertion_store.py")
        with open(source_path,encoding="utf-8") as source_file: source=source_file.read()
        for forbidden in ("from .store", "import autonomous_ai.store", "relationship_assertions", "MemoryStore", "GoalManager", "timeline"):
            self.assertNotIn(forbidden,source)
        self.assertTrue(self.store.path.endswith("isolated.sqlite3"))

    def test_signature_epoch_instance_expiry_and_fence_fail_closed(self):
        variants=(
            ("epoch",cap(request_id="bad-epoch",nonce="bad-epoch-nonce",restore_epoch=1)),
            ("issuer",cap(request_id="bad-issuer",nonce="bad-issuer-nonce",issuer_id="forged_issuer")),
            ("key",cap(request_id="bad-key",nonce="bad-key-nonce",key_version="forged_key")),
            ("expiry",cap(request_id="bad-expiry",nonce="bad-expiry-nonce",capability_expires_at=timestamp(datetime.now(timezone.utc)-timedelta(seconds=1)))),
        )
        for name,c in variants:
            with self.subTest(binding=name):
                before=(c["restore_epoch"],c["issuer_id"],c["key_version"],c["capability_expires_at"])
                with self.assertRaises(ContractError): self.run_cap(c)
                self.assertEqual(before,(c["restore_epoch"],c["issuer_id"],c["key_version"],c["capability_expires_at"]))
        bad_instance=cap(request_id="bad-instance",nonce="bad-instance-nonce")
        bad_instance["db_instance_id"]=self.coordinator.snapshot["db_instance_id"]
        bad_instance["db_instance_id"]="other-instance"
        with self.assertRaises(ContractError): self.store.execute(bad_instance,signed(bad_instance))
        c=cap(request_id="bad-signature",nonce="bad-signature-nonce")
        c["db_instance_id"]=self.coordinator.snapshot["db_instance_id"]
        with self.assertRaises(ContractError): self.store.execute(c,b"bad")
        db=self.db(); self.assertEqual(db.execute("select count(*) from request_receipts").fetchone()[0],0); self.assertEqual(db.execute("select count(*) from nonce_consumptions").fetchone()[0],0); db.close()
        self.coordinator.valid=False
        with self.assertRaises(ContractError): self.run_cap(cap())

    def test_corrupt_or_unknown_schema_fails_closed(self):
        p=os.path.join(self.tmp.name,"unknown.db"); db=sqlite3.connect(p); db.execute("pragma user_version=9"); db.close()
        with self.assertRaises(ContractError): RelationshipAssertionStore(p,synthetic_only=True,verifier=SyntheticVerifier(),coordinator=self.coordinator)

    def test_whole_lineage_delete_scrubs_receipt_and_retains_unlinked_nonce(self):
        c=cap(evidence_refs=["ev-delete"]); created=self.run_cap(c); first=self.store.read_assertion(created["result_id"])
        correction=cap("correct",request_id="correct-delete",nonce="nonce-correct-delete",target_assertion_id=first["assertion_id"],expected_revision=1,lineage_id=first["lineage_id"],predecessor_assertion_id=first["assertion_id"],expected_predecessor_revision=1,value={"boundary_code":"no_sensitive_detail_recall","setting":"enabled"},evidence_refs=["ev-next"])
        second=self.run_cap(correction); row=self.store.read_assertion(second["result_id"])
        db=self.db(); nonce_before=db.execute("select * from nonce_consumptions").fetchall(); db.close()
        d=cap("delete_lineage",request_id="delete",nonce="nonce-delete",kind=None,value=None,evidence_refs=None,valid_from=None,valid_until=None,expires_at=None,target_assertion_id=row["assertion_id"],expected_revision=2,lineage_id=row["lineage_id"])
        result=self.run_cap(d); self.assertEqual(result["outcome"],"deleted")
        db=self.db();
        for request in (c["request_id"],correction["request_id"]): self.assertEqual(db.execute("select sentinel,outcome,result_id,result_status,result_revision from request_receipts where request_id=?",(request,)).fetchone(),("deleted","deleted",None,None,None))
        nonce_after=db.execute("select * from nonce_consumptions").fetchall(); self.assertTrue(all(n in nonce_after for n in nonce_before)); self.assertEqual(len(nonce_after),len(nonce_before)+1)
        self.assertEqual(db.execute("select count(*) from assertion_revisions where lineage_id=?",(row["lineage_id"],)).fetchone()[0],0); self.assertEqual(db.execute("select count(*) from assertion_evidence").fetchone()[0],0); self.assertEqual(db.execute("select count(*) from lineages").fetchone()[0],0); db.close()
        self.assertEqual(self.store.get_current(row["lineage_id"]),{"outcome":"deleted"})
        self.assertEqual(self.run_cap(d)["outcome"],"deleted")

    def test_constructor_gate_and_missing_dependencies(self):
        with self.assertRaises(ContractError): RelationshipAssertionStore(self.path,synthetic_only=False,verifier=SyntheticVerifier(),coordinator=self.coordinator)
        with self.assertRaises(ContractError): RelationshipAssertionStore(self.path,synthetic_only=True,verifier=None,coordinator=self.coordinator)

if __name__=="__main__": unittest.main()
