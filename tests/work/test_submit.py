"""The submit step of a finished job: what the worker says, and what it keeps, for each answer the site gives."""

import contextlib
import io
import unittest
from unittest import mock

from pirateface.work.errors import WorkUnreachable
from pirateface.work.runner import helpers, jobs

JOB = {"leaseId": "lease-1", "repoId": "org/model"}


def _submit(status, answer):
    out = io.StringIO()
    with (
        mock.patch.object(jobs.site, "complete", return_value=(status, answer)),
        mock.patch.object(jobs, "_release") as release,
        mock.patch.object(jobs.state, "clear") as clear,
        contextlib.redirect_stdout(out),
    ):
        result = jobs._submit(JOB, "key", "lane", b"torrent", {}, "ab" * 20, {})
    return result, out.getvalue(), release, clear


class SubmitTest(unittest.TestCase):
    def test_a_cooling_down_submit_says_the_job_is_held_and_gives_the_status(self):
        with self.assertRaises(WorkUnreachable) as raised:
            _submit(503, {"error": "Hugging Face is cooling down after a rate limit. Try again later"})
        self.assertEqual(
            str(raised.exception),
            "holding a finished job for org/model: could not submit the torrent (503): "
            "Hugging Face is cooling down after a rate limit. Try again later",
        )

    def test_an_empty_error_body_falls_back_to_a_message_and_keeps_the_status(self):
        for body in ({"error": None}, {"error": ""}, {"error": "  "}, None, "Bad Gateway"):
            with self.subTest(body=body), self.assertRaises(WorkUnreachable) as raised:
                _submit(502, body)
            self.assertEqual(
                str(raised.exception),
                "holding a finished job for org/model: could not submit the torrent (502): "
                "the site sent no error message",
            )

    def test_no_answer_at_all_has_no_status_to_show(self):
        with self.assertRaises(WorkUnreachable) as raised:
            _submit(0, {"error": "could not reach https://pirateface.co (timed out)"})
        self.assertEqual(
            str(raised.exception),
            "holding a finished job for org/model: could not submit the torrent: "
            "could not reach https://pirateface.co (timed out)",
        )

    def test_a_transient_failure_keeps_the_checkpoint_and_the_lease(self):
        with (
            mock.patch.object(jobs.site, "complete", return_value=(503, None)),
            mock.patch.object(jobs, "_release") as release,
            mock.patch.object(jobs.state, "clear") as clear,
            self.assertRaises(WorkUnreachable),
        ):
            jobs._submit(JOB, "key", "lane", b"torrent", {}, "ab" * 20, {})
        release.assert_not_called()
        clear.assert_not_called()

    def test_listed_shows_whether_the_site_approved_it_or_holds_it_pending(self):
        for status in ("approved", "pending"):
            with (
                self.subTest(status=status),
                mock.patch.object(jobs.site, "complete", return_value=(200, {"ok": True, "status": status})),
                mock.patch.object(jobs, "_release") as release,
                mock.patch.object(jobs.state, "clear") as clear,
                mock.patch.object(jobs.ui, "aligned") as aligned,
            ):
                self.assertIs(jobs._submit(JOB, "key", "lane", b"torrent", {}, "ab" * 20, {}), True)
                rows = dict(aligned.call_args.args[0])
                self.assertTrue(rows["listed"].endswith(f"/org/model ({status})"), rows)
                release.assert_not_called()
                clear.assert_called_once_with("lane", files=True)

    def test_a_refused_job_is_released_and_cleared(self):
        result, out, release, clear = _submit(422, {"error": "Block proof parts are missing"})
        self.assertIs(result, False)
        self.assertIn("Not listed (422): Block proof parts are missing", out)
        release.assert_called_once()
        clear.assert_called_once_with("lane", files=True)


class LeaseRefusedTest(unittest.TestCase):
    def test_a_refused_lease_says_the_worker_is_only_waiting_for_a_job(self):
        answer = {"error": "Hugging Face is cooling down after a rate limit. Try again later"}
        with (
            mock.patch.object(jobs.site, "lease", return_value=(503, answer)),
            self.assertRaises(WorkUnreachable) as raised,
        ):
            jobs._work_once("key", [], "lane")
        self.assertEqual(
            str(raised.exception),
            "waiting for a job: lease refused (503): Hugging Face is cooling down after a rate limit. Try again later",
        )


class SaidTest(unittest.TestCase):
    def test_only_a_non_blank_string_error_is_reported(self):
        self.assertEqual(helpers._said({"error": "nope"}, "default"), "nope")
        for answer in ({"error": None}, {"error": ""}, {"error": " "}, {"error": {"x": 1}}, {}, None, [1], "text"):
            with self.subTest(answer=answer):
                self.assertEqual(helpers._said(answer, "default"), "default")


if __name__ == "__main__":
    unittest.main()
