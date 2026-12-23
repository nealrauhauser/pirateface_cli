"""Saved done-entry SHA-256 validation in the work file checkpoint (brief 2026-12-20, revision 3).

Only public boundaries: save_files, load_progress, files_path, blocks_path and a patched STATE_FILE.
Every discard fixture creates both the progress file and a real block sidecar and asserts both existed
before load_progress and are gone after it.
"""

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pirateface.seed.hybrid import BLOCK, ceil_blocks
from pirateface.work import checkpoint

_DEFAULT = object()


class CheckpointDoneSha(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(checkpoint, "STATE_FILE", root / "work-lease.json"))
        self.data = {"a.bin": b"a" * 600001, "b.bin": b"b" * 32768, "c.bin": b"c" * 400001}
        self.digests = {path: hashlib.sha256(data).hexdigest() for path, data in self.data.items()}
        self.assertNotEqual(self.digests["a.bin"], self.digests["b.bin"], "done files need distinct digests")
        for path in ("a.bin", "b.bin"):
            self.assertNotEqual(self.digests[path], self.digests[path].upper(), "digest must contain hex letters")
        self.plen = 1 << 18
        self.assertGreater(len(self.data["c.bin"]), self.plen)
        self.assertEqual(self.plen % BLOCK, 0)
        self.done = [self.entry("a.bin"), self.entry("b.bin")]
        self.partial = {
            "path": "c.bin",
            "offset": self.plen,
            "v1": "11" * 20,
            "roots": "22" * 32,
            "sha256": "33" * 40,
        }
        self.job = {
            "repoId": "org/model",
            "revision": "abc123",
            "leaseId": "job",
            "files": [
                {"path": path, "size": len(data), "sha256": self.digests[path]} for path, data in self.data.items()
            ],
        }

    def entry(self, path):
        return {"path": path, "size": len(self.data[path]), "sha256": self.digests[path]}

    def need(self, done, partial):
        blocks = sum(ceil_blocks(f["size"]) for f in done)
        return 32 * (blocks + (partial["offset"] // BLOCK if partial else 0))

    def job_without_sha(self, mode):
        files = []
        for f in self.job["files"]:
            item = {"path": f["path"], "size": f["size"]}
            if mode == "none":
                item["sha256"] = None
            files.append(item)
        return {**self.job, "files": files}

    def write_state(self, lane, job=None, done=None, partial=_DEFAULT, files=None, mutate=None):
        job = self.job if job is None else job
        done = self.done if done is None else done
        if partial is _DEFAULT:
            partial = self.partial
        checkpoint.save_files(job, self.plen, True, done, lane, partial=partial)
        state = json.loads(checkpoint.files_path(lane).read_text())
        if files is not None:
            state["files"] = files
        if mutate is not None:
            mutate(state)
        checkpoint.files_path(lane).write_text(json.dumps(state))
        checkpoint.blocks_path(lane).write_bytes(b"\x5a" * self.need(self.done, self.partial))
        return lane

    def load(self, lane, job=None):
        job = self.job if job is None else job
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = checkpoint.load_progress(job, self.plen, True, lane)
        return result, out.getvalue()

    def assert_discarded(self, lane, job=None):
        progress = checkpoint.files_path(lane)
        blocks = checkpoint.blocks_path(lane)
        self.assertTrue(progress.exists(), "the discard fixture did not create the progress file")
        self.assertTrue(blocks.exists(), "the discard fixture did not create the block sidecar")
        result, output = self.load(lane, job)
        self.assertEqual(result, ([], None))
        self.assertIn("Discarded unusable file checkpoint", output)
        self.assertFalse(progress.exists(), "the progress file was kept")
        self.assertFalse(blocks.exists(), "the block sidecar was kept")

    def assert_loaded_unchanged(self, lane, job=None):
        result, output = self.load(lane, job)
        done, partial = result
        self.assertEqual(done, self.done)
        self.assertEqual(partial["path"], "c.bin")
        for key, value in self.partial.items():
            self.assertEqual(partial[key], value)
        self.assertNotIn("Discarded", output)

    def test_valid_done_and_partial_load_unchanged(self):
        self.write_state("valid")
        self.assert_loaded_unchanged("valid")

    def test_valid_shuffled_job_order_loads_unchanged(self):
        shuffled = {**self.job, "files": list(reversed(self.job["files"]))}
        self.assertNotEqual([f["path"] for f in shuffled["files"]], [f["path"] for f in self.job["files"]])
        cases = (
            ("save shuffled load sorted", shuffled, self.job),
            ("save sorted load shuffled", self.job, shuffled),
        )
        for name, save_job, load_job in cases:
            with self.subTest(case=name):
                lane = "shuffle-" + name.replace(" ", "-")
                self.write_state(lane, job=save_job)
                self.assert_loaded_unchanged(lane, job=load_job)

    def test_valid_loads_with_job_sha_absent_or_none(self):
        for mode in ("absent", "none"):
            with self.subTest(job_sha=mode):
                job = self.job_without_sha(mode)
                lane = "valid-" + mode
                self.write_state(lane, job=job)
                self.assert_loaded_unchanged(lane, job=job)

    def check_tampered(self, index, label):
        tampered = hashlib.sha256(b"tampered saved value").hexdigest()
        self.assertNotEqual(tampered, self.digests["a.bin"])
        self.assertNotEqual(tampered, self.digests["b.bin"])
        for partial_on in (False, True):
            with self.subTest(entry=label, partial=partial_on):
                lane = f"tamper-{label}-{partial_on}"

                def mutate(state, index=index, tampered=tampered):
                    state["files"][index]["sha256"] = tampered

                self.write_state(lane, partial=self.partial if partial_on else None, mutate=mutate)
                self.assert_discarded(lane)

    def test_tampered_saved_sha_first_discards(self):
        self.check_tampered(0, "first")

    def test_tampered_saved_sha_last_discards(self):
        self.check_tampered(1, "last")

    def saved_sha_mutators(self, index):
        expected = self.digests["a.bin" if index == 0 else "b.bin"]

        def setter(value, index=index):
            def mutate(state):
                state["files"][index]["sha256"] = value

            return mutate

        return {
            "missing key": lambda state, index=index: state["files"][index].pop("sha256"),
            "none": setter(None),
            "int": setter(42),
            "list": setter([expected]),
            "63 chars": setter(expected[:63]),
            "65 chars": setter(expected + "0"),
            "non-hex 64": setter("g" * 64),
            "uppercase": setter(expected.upper()),
        }

    def test_malformed_saved_sha_with_job_sha_present_discards(self):
        for index, label in ((0, "first"), (1, "last")):
            for name, mutate in self.saved_sha_mutators(index).items():
                with self.subTest(entry=label, variant=name):
                    lane = f"c3p-{label}-{name.replace(' ', '-')}"
                    self.write_state(lane, mutate=mutate)
                    self.assert_discarded(lane)

    def test_malformed_saved_sha_with_job_sha_absent_discards(self):
        for mode in ("absent", "none"):
            job = self.job_without_sha(mode)
            for index, label in ((0, "first"), (1, "last")):
                for name, mutate in self.saved_sha_mutators(index).items():
                    with self.subTest(job_sha=mode, entry=label, variant=name):
                        lane = f"c3a-{mode}-{label}-{name.replace(' ', '-')}"
                        self.write_state(lane, job=job, mutate=mutate)
                        self.assert_discarded(lane, job=job)

    def test_malformed_done_entry_shape_discards(self):
        a_size = len(self.data["a.bin"])
        a_sha = self.digests["a.bin"]
        shapes = {
            "non-dict string": ["a.bin"],
            "none": [None],
            "list": [["a.bin", a_size, a_sha]],
            "missing path": [{"size": a_size, "sha256": a_sha}],
            "missing size": [{"path": "a.bin", "sha256": a_sha}],
            "missing sha256": [{"path": "a.bin", "size": a_size}],
        }
        for name, files in shapes.items():
            with self.subTest(shape=name):
                lane = "c4-" + name.replace(" ", "-")
                self.write_state(lane, files=files, partial=None)
                self.assert_discarded(lane)

    def test_malformed_job_expected_sha_discards(self):
        expected = self.digests["a.bin"]
        variants = {
            "int": 1,
            "list": [expected],
            "dict": {"sha256": expected},
            "bool": True,
            "empty string": "",
            "uppercase": expected.upper(),
        }
        for name, value in variants.items():
            with self.subTest(job_sha=name):
                files = [{**f} for f in self.job["files"]]
                files[0]["sha256"] = value
                job = {**self.job, "files": files}
                lane = "c5-" + name.replace(" ", "-")
                self.write_state(lane, job=job)
                self.assert_discarded(lane, job=job)


if __name__ == "__main__":
    unittest.main()
