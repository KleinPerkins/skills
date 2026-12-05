"""Run with the sibling catalog.py and store.py on PYTHONPATH."""
from contextlib import closing
import copy
import json
import sqlite3
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))

from store import Store


def catalog_fixture():
    empty = {k: {} for k in ("role", "deployment", "harness", "environment")}
    supports = {k: [] for k in empty}
    role = dict(outcome="Deliver code", invoke="For coding", inputs=["requirement"],
                decisions="Choose implementation", actions=["write"], evidence=["tests"],
                completion="Tests pass", escalation="Escalate scope", handoff="Send to reviewer",
                examples=dict(success="Tested patch", handoff="Reviewer receives diff", boundary="Ask before changing scope"),
                settings={})
    deployment = dict(provider="fixture", model="fixture-model", capabilities=["code"], settings={})
    harness = dict(adapter="fixture", capabilities=["code"], permissions=["write"], settings={})
    environment = dict(resource="local-device", limit=1, permissions=["write"], settings={})
    profile = dict(role="builder@1", deployment="model@1", harness="fixture@1", environment="local@1",
                   target="primary", capabilities=["code"], permissions=["write"], supports=supports, settings=empty)
    second = copy.deepcopy(profile)
    second["target"] = "secondary"
    third = copy.deepcopy(profile)
    third["target"] = "third"
    return dict(schema="product-routing/v1", roles={"builder@1": role}, deployments={"model@1": deployment},
                harnesses={"fixture@1": harness}, environments={"local@1": environment},
                profiles={"primary@1": profile, "secondary@1": second, "third@1": third},
                fleets={"local@1": dict(limit=1, slots={"build": dict(role="builder@1", members=["primary@1", "secondary@1"])}),
                        "alternate@1": dict(limit=2, slots={"build": dict(role="builder@1", members=["third@1"])})},
                routers={"simple@1": dict(rules=[dict(intent="code", complexity="any", slot="build")]),
                         "specific@1": dict(rules=[dict(intent="code", complexity="routine", slot="build")])})


def task_fixture():
    return dict(intent="code", complexity="routine", capabilities=["code"], permissions=["write"])


def concurrent_begin(path, catalog, task, index, barrier, output):
    try:
        store = Store(path)
        barrier.wait(timeout=10)
        record = store.begin("work", catalog, task, assignment=f"concurrent-{index}")
        output.put((record["status"], record["assignment"]))
    except BaseException as exc:
        output.put(("error", repr(exc)))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "state.sqlite"
        self.store = Store(self.path)
        self.catalog = catalog_fixture()
        self.task = task_fixture()
        self.store.select("work", self.catalog, fleet="local@1", router="simple@1", expected_revision=0)

    def begin(self, **kwargs):
        return self.store.begin("work", self.catalog, self.task, **kwargs)

    def test_persistence_private_file_and_isolated_catalog_copies(self):
        first = self.begin()
        reopened = Store(self.path)
        self.assertEqual(reopened.inspect(first["assignment"]), first)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        returned = reopened.active_catalog("work")
        returned["profiles"].clear()
        self.assertEqual(reopened.active_catalog("work"), self.catalog)
        pinned = reopened.assignment_catalog(first["assignment"])
        pinned["roles"].clear()
        self.assertEqual(reopened.assignment_catalog(first["assignment"]), self.catalog)

    def test_selection_independent_switch_and_cas(self):
        old = self.begin()
        switched = self.store.select("work", self.catalog, fleet="alternate@1", expected_revision=1)
        self.assertEqual((switched["fleet"], switched["router"], switched["revision"]), ("alternate@1", "simple@1", 2))
        with self.assertRaises(ValueError):
            self.store.select("work", self.catalog, router="specific@1", expected_revision=1)
        final = self.store.select("work", self.catalog, router="specific@1", expected_revision=2)
        self.assertEqual((final["fleet"], final["router"]), ("alternate@1", "specific@1"))
        self.assertEqual(self.store.inspect(old["assignment"])["selection"]["revision"], 1)

    def test_existing_database_rejects_shared_file_and_hard_link(self):
        self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "private"):
            Store(self.path)
        self.path.chmod(0o600)
        os.link(self.path, self.path.with_suffix(".link"))
        with self.assertRaisesRegex(ValueError, "singly linked"):
            Store(self.path)

    def test_invalid_pair_rolls_back_selection(self):
        before = self.store.selection("work")
        with self.assertRaises(ValueError):
            self.store.select("work", self.catalog, fleet="absent@1")
        self.assertEqual(self.store.selection("work"), before)

    def test_shared_and_symlinked_parent_rejected_before_creation(self):
        parent = self.path.parent / "shared"
        parent.mkdir()
        parent.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "private directory"):
            Store(parent / "state")
        self.assertFalse((parent / "state").exists())
        parent.chmod(0o700)
        alias = self.path.parent / "alias"
        alias.symlink_to(parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "private directory"):
            Store(alias / "state")
        self.assertFalse((parent / "state").exists())

    def test_active_drift_rejected_and_explicit_pair_required(self):
        changed = copy.deepcopy(self.catalog)
        changed["deployments"]["model@1"]["model"] = "new-model"
        with self.assertRaises(ValueError):
            self.store.begin("work", changed, self.task)
        with self.assertRaises(ValueError):
            self.store.select("work", changed, fleet="alternate@1")
        self.store.select("work", changed, fleet="alternate@1", router="simple@1")
        self.assertEqual(self.store.begin("work", changed, self.task)["selected"]["model"], "new-model")

    def test_idempotency_conflict_and_same_request_after_switch(self):
        first = self.begin(assignment="stable")
        self.assertEqual(self.begin(assignment="stable"), first)
        self.store.select("work", self.catalog, fleet="alternate@1")
        self.assertEqual(self.begin(assignment="stable"), first)
        changed = dict(self.task, intent="different")
        with self.assertRaises(ValueError):
            self.store.begin("work", self.catalog, changed, assignment="stable")

    def test_queued_primary_does_not_consume_fallback(self):
        first = self.begin()
        queued = self.begin()
        self.assertEqual(queued["status"], "queued")
        self.assertIsNone(queued["selected"])
        polled = self.store.retry(queued["assignment"], 1)
        self.assertEqual((polled["status"], polled["candidate_index"], polled["attempt"]), ("queued", 0, 2))
        self.store.finish(first["assignment"], 1)
        claimed = self.store.retry(queued["assignment"], 2)
        self.assertEqual(claimed["selected"]["profile"], "primary@1")

    def test_retry_pinned_order_exhaustion_and_fleet_isolation(self):
        old = self.begin()
        self.store.select("work", self.catalog, fleet="alternate@1")
        self.catalog["profiles"]["secondary@1"]["target"] = "changed-after-begin"
        second = self.store.retry(old["assignment"], 1)
        self.assertEqual(second["selected"]["profile"], "secondary@1")
        self.assertEqual(second["selected"]["target"], "secondary")
        exhausted = self.store.retry(old["assignment"], 2)
        self.assertEqual((exhausted["status"], exhausted["reason"]), ("blocked", "fallbacks-exhausted"))
        self.assertEqual(len(exhausted["history"]), 2)
        with self.assertRaises(ValueError):
            self.store.retry(old["assignment"], 3)

    def test_no_route_and_permissions_are_explicit_blocked(self):
        for task in (dict(self.task, intent="unknown"), dict(self.task, permissions=[])):
            record = self.store.begin("work", self.catalog, task)
            self.assertEqual(record["status"], "blocked")
            self.assertEqual(record["reason"], "no-eligible-candidate")
        invalid = dict(self.task, complexity="invalid")
        with self.assertRaises(ValueError):
            self.store.begin("work", self.catalog, invalid)

    def test_shared_resource_across_scopes_and_different_fleets(self):
        self.store.select("other", self.catalog, fleet="alternate@1", router="simple@1")
        first = self.begin()
        other = self.store.begin("other", self.catalog, self.task)
        self.assertEqual(other["status"], "queued")
        self.store.finish(first["assignment"], 1)
        self.assertEqual(self.store.retry(other["assignment"], 1)["status"], "running")

    def test_fleet_limit_across_distinct_resources(self):
        catalog = copy.deepcopy(self.catalog)
        catalog["environments"]["other@1"] = dict(resource="other-device", limit=1, permissions=["write"], settings={})
        catalog["profiles"]["secondary@1"]["environment"] = "other@1"
        catalog["fleets"]["local@1"]["slots"]["other"] = dict(role="builder@1", members=["secondary@1"])
        catalog["routers"]["simple@1"]["rules"].append(dict(intent="other", complexity="any", slot="other"))
        self.store.select("work", catalog, fleet="local@1", router="simple@1")
        first = self.store.begin("work", catalog, self.task)
        other = self.store.begin("work", catalog, dict(self.task, intent="other"))
        self.assertEqual(other["status"], "queued")
        self.store.finish(first["assignment"], 1)
        self.assertEqual(self.store.retry(other["assignment"], 1)["status"], "running")

    def test_finish_abandon_idempotent_and_stale_cas_cannot_release(self):
        first = self.begin()
        second_attempt = self.store.retry(first["assignment"], 1)
        with self.assertRaises(ValueError):
            self.store.finish(first["assignment"], 1)
        self.assertEqual(self.store.inspect(first["assignment"]), second_attempt)
        blocked = self.begin()
        self.assertEqual(blocked["status"], "queued")
        done = self.store.abandon(first["assignment"], 2)
        self.assertEqual(self.store.abandon(first["assignment"], 2), done)
        with self.assertRaises(ValueError):
            self.store.finish(first["assignment"], 2)
        claimed = self.store.retry(blocked["assignment"], 1)
        done = self.store.finish(claimed["assignment"], 2)
        self.assertEqual(self.store.finish(claimed["assignment"], 2), done)

    def test_stop_reports_cannot_release_queued_or_stale_assignments(self):
        started = self.begin()
        queued = self.begin()
        renewed = self.store.retry(started["assignment"], 1)
        with self.assertRaisesRegex(ValueError, "stale attempt"):
            self.store.report_stop(started["assignment"], 1, source="fixture-hook", succeeded=True)
        with self.assertRaisesRegex(ValueError, "running assignment"):
            self.store.report_stop(queued["assignment"], 1, source="fixture-hook", succeeded=False)
        self.assertEqual(self.store.inspect(queued["assignment"]), queued)
        self.assertEqual(self.store.inspect(started["assignment"]), renewed)
        done = self.store.finish(started["assignment"], 2)
        self.assertNotIn("progress", done)
        self.assertEqual(self.store.report_stop(started["assignment"], 2, source="fixture-hook",
                                                succeeded=True), done)

    def test_handoff_atomic_release_new_selection_and_idempotency(self):
        old = self.begin()
        self.store.select("work", self.catalog, fleet="alternate@1")
        new = self.store.handoff(old["assignment"], 1, self.catalog, self.task)
        self.assertEqual(new["selected"]["profile"], "third@1")
        self.assertEqual(new["predecessor"], old["assignment"])
        prior = self.store.inspect(old["assignment"])
        self.assertEqual((prior["status"], prior["successor"]), ("handed-off", new["assignment"]))
        self.assertEqual(prior["selected"], old["selected"])
        self.assertEqual(self.store.handoff(old["assignment"], 1, self.catalog, self.task), new)
        with self.assertRaises(ValueError):
            self.store.handoff(old["assignment"], 1, self.catalog, dict(self.task, intent="other"))

    def test_handoff_failure_rolls_back_old_reservation(self):
        old = self.begin()
        with self.assertRaises(ValueError):
            self.store.handoff(old["assignment"], 1, self.catalog, dict(self.task, complexity="bad"))
        self.assertEqual(self.store.inspect(old["assignment"]), old)
        self.assertEqual(self.begin()["status"], "queued")

    def test_no_work_cannot_finish_and_no_eligible_handoff_rolls_back(self):
        old = self.begin()
        queued = self.begin()
        blocked = self.store.begin("work", self.catalog, dict(self.task, intent="unknown"))
        for record in (queued, blocked):
            with self.assertRaises(ValueError):
                self.store.finish(record["assignment"], 1)
            self.assertEqual(self.store.inspect(record["assignment"]), record)
        with self.assertRaises(ValueError):
            self.store.handoff(old["assignment"], 1, self.catalog, dict(self.task, permissions=[]))
        self.assertEqual(self.store.inspect(old["assignment"]), old)
        self.assertEqual(self.store.abandon(blocked["assignment"], 1)["status"], "abandoned")
        self.assertEqual(self.store.abandon(queued["assignment"], 1)["status"], "abandoned")

    def test_catalogs_normalized_and_only_active_reservations_remain(self):
        for _ in range(15):
            record = self.begin()
            self.store.finish(record["assignment"], 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM catalogs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 15)
            for raw, in db.execute("SELECT value FROM assignments"):
                record = json.loads(raw)
                self.assertNotIn("definitions", record["selection"])
                self.assertEqual(record["history"][0]["selected"], "primary@1")
            for column in ("resource", "fleet"):
                plan = db.execute(f"EXPLAIN QUERY PLAN SELECT COUNT(*) FROM reservations WHERE {column} = ?", ("x",)).fetchall()
                self.assertTrue(any(f"reservations_{column}" in row[3] for row in plan), plan)

    def test_really_concurrent_processes_reserve_exactly_one(self):
        context = multiprocessing.get_context("spawn")
        count = 5
        barrier = context.Barrier(count)
        output = context.Queue()
        children = [context.Process(target=concurrent_begin, args=(str(self.path), self.catalog, self.task, i, barrier, output))
                    for i in range(count)]
        try:
            for child in children:
                child.start()
            results = [output.get(timeout=20) for _ in children]
            for child in children:
                child.join(timeout=10)
                self.assertFalse(child.is_alive())
                self.assertEqual(child.exitcode, 0)
            self.assertEqual(sum(status == "running" for status, _ in results), 1, results)
            self.assertEqual(sum(status == "queued" for status, _ in results), count - 1, results)
        finally:
            for child in children:
                if child.is_alive():
                    child.terminate()
                if child.pid:
                    child.join(timeout=10)
            output.close()
            output.join_thread()


if __name__ == "__main__":
    unittest.main()
