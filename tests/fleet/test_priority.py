"""A lower-priority fetch must not evict a completed higher-priority holding.

    uv run --frozen python -m unittest discover -s tests -t . -p "*.py" -v

Every case goes through the public entry point `pirateface.fleet.apply.decide`, a pure function over
Plan/HeldFile records: no disk state is patched or stubbed, and the plan and held entries are built by hand.

What a mistake in this file costs: evicting a completed higher-priority holding to make room for a lower-priority
fetch, and losing a seeded file that must stay.
"""

import tempfile
import unittest
from pathlib import Path

from pirateface.fleet.apply import decide
from pirateface.fleet.plan import Plan, PlanFile, PlanModel
from pirateface.fleet.store import HeldFile, file_path


class PriorityHoldings(unittest.TestCase):
    def model(self, name):
        return PlanModel(name, name, "", (PlanFile("weights", name, 10, 0, 0),))

    def held(self, root, name):
        entry = HeldFile("weights", name, name, name, name, 10)
        target = file_path(root, entry)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"x" * 10)
        return entry

    def test_lower_priority_fetch_preserves_higher_priority_holding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = self.held(root, "first")
            plan = Plan(10, 20, (self.model("first"), self.model("second")), ("first",))
            decision = decide(plan, [first], 10, root)
            self.assertEqual(decision.evictions, [])
            self.assertEqual(decision.jobs, [])
            self.assertEqual(len(decision.skipped), 1)

    def test_higher_priority_fetch_can_evict_lower_priority_holding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            second = self.held(root, "second")
            plan = Plan(10, 20, (self.model("first"), self.model("second")), ("second",))
            decision = decide(plan, [second], 10, root)
            self.assertEqual(decision.evictions, [second])
            self.assertEqual([job.model.repo_id for job in decision.jobs], ["first"])

    def test_a_model_keeps_its_other_completed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = self.held(root, "first")
            model = PlanModel("first", "first", "", (PlanFile("extra", "extra", 10, 0, 0),))
            plan = Plan(10, 10, (model,), ("first",))
            decision = decide(plan, [first], 10, root)
            self.assertEqual(decision.evictions, [])
            self.assertEqual(decision.jobs, [])

    def test_unlisted_holding_remains_evictable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = self.held(root, "old")
            plan = Plan(10, 10, (self.model("first"),), ("old",))
            decision = decide(plan, [old], 10, root)
            self.assertEqual(decision.evictions, [old])
            self.assertEqual([job.model.repo_id for job in decision.jobs], ["first"])

    def test_an_incomplete_file_is_resumed_not_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.held(root, "first")
            partial = HeldFile("weights", "first", "first", "first", "first", 5, partial=True)
            file_path(root, partial).write_bytes(b"x" * 5)
            plan = Plan(10, 10, (self.model("first"),), ("first",))
            decision = decide(plan, [partial], 10, root)
            self.assertEqual(decision.evictions, [])
            self.assertEqual([job.model.repo_id for job in decision.jobs], ["first"])

    def test_a_partial_the_plan_still_wants_is_counted_once(self):
        # The plan names nothing to evict (the usual case while it still wants the model): the partial's
        # bytes already count as occupied, so its fetch needs only the bytes it does not hold yet.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            partial = HeldFile("weights", "first", "first", "first", "first", 6, partial=True)
            file_path(root, partial).parent.mkdir(parents=True)
            file_path(root, partial).write_bytes(b"x" * 6)
            plan = Plan(10, 10, (self.model("first"),), ())
            decision = decide(plan, [partial], 10, root)
            self.assertEqual(decision.skipped, [])
            self.assertEqual([job.model.repo_id for job in decision.jobs], ["first"])

    def test_a_partial_is_credited_with_what_is_on_disk_not_what_was_recorded(self):
        # A partial recorded at its full length but holding 6 bytes: crediting the recorded 10 would let a
        # later 4-byte file in, ending 4 bytes past the budget once the first fetch completes.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            partial = HeldFile("weights", "first", "first", "first", "first", 10, partial=True)
            file_path(root, partial).parent.mkdir(parents=True)
            file_path(root, partial).write_bytes(b"x" * 6)
            small = PlanModel("second", "second", "", (PlanFile("weights", "second", 4, 0, 0),))
            plan = Plan(10, 14, (self.model("first"), small), ())
            decision = decide(plan, [partial], 10, root)
            self.assertEqual([job.model.repo_id for job in decision.jobs], ["first"])
            self.assertEqual([repo for repo, _, _ in decision.skipped], ["second"])

    def test_oversized_download_does_not_evict_anything(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = self.held(root, "old")
            plan = Plan(5, 10, (self.model("first"),), ("old",))
            decision = decide(plan, [old], 5, root)
            self.assertEqual(decision.evictions, [])
            self.assertEqual(decision.jobs, [])
