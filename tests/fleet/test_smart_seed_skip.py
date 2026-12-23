"""PF_SMART_SEED_SKIP: plan models a node never fetches (fork-only stopgap for #557).

uv run --frozen python -m unittest tests.fleet.test_smart_seed_skip -v
"""

import unittest
from unittest import mock

from pirateface.fleet.plan import PlanFile, PlanModel, _without_skipped


def model(repo, infohash):
    return PlanModel(repo, infohash, "", (PlanFile("w", "r", 1, 0, 0),))


class SkipList(unittest.TestCase):
    def setUp(self):
        self.models = (model("AtomicChat/Dead", "a" * 40), model("org/live", "b" * 40))

    def kept(self, skip):
        with mock.patch("builtins.print"):
            return [m.repo_id for m in _without_skipped(self.models, frozenset(skip))]

    def test_empty_keeps_everything(self):
        self.assertEqual(self.kept(()), ["AtomicChat/Dead", "org/live"])

    def test_by_repo_id_any_case(self):
        self.assertEqual(self.kept({"atomicchat/dead"}), ["org/live"])

    def test_by_infohash(self):
        self.assertEqual(self.kept({"b" * 40}), ["AtomicChat/Dead"])


if __name__ == "__main__":
    unittest.main()
