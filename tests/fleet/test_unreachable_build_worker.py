"""A build-only worker that cannot reach the site keeps saying so, and not only for its first few retries. No network."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pirateface import cli, config
from pirateface.fleet import account, builder, heartbeat, plan, runner
from pirateface.seed import command, user
from pirateface.work import checkpoint, drain, hf_file, site

DOWN = "could not reach https://pirateface.co (<urlopen error [Errno -3] Temporary failure in name resolution>)"
HOURS = 6  # plan checks of an hour each before the guard's Ctrl-C


class UnreachableBuildWorker(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.now, self.waits = 0.0, 0
        real_wait = builder.Builder.wait

        def wait(running, seconds, **kwargs):
            self.waits += 1
            if self.waits > HOURS:
                raise KeyboardInterrupt  # the test sees pf end with 130
            return real_wait(running, seconds, **kwargs)

        def advance(seconds, *_):
            self.now += seconds

        for target, name, value in (
            (config, "CACHE_DIR", str(root / "cache")),
            (runner, "POLL_SECONDS", 3600),
            (checkpoint, "STATE_FILE", root / "config" / "work-lease.json"),
            (user, "YES", True),
            (command, "run", Mock(return_value="another mode ran")),
            (site, "request", lambda path, key, body, timeout=120: (0, {"error": DOWN})),
            (hf_file, "Download", Mock()),
            (hf_file, "ensure_public_repo", Mock()),
            (heartbeat, "send", Mock()),
            (heartbeat, "start", Mock()),
            (account, "start", Mock()),
            (account, "_get_session", Mock()),
            (builder.api, "trackers", lambda key: ["https://t.invalid/a"]),
            (builder.Builder, "wait", wait),
            (builder, "time", SimpleNamespace(monotonic=lambda: self.now, sleep=advance)),
            (drain, "wait", advance),
            (plan, "fetch", Mock(return_value=plan.Plan(1 << 30, 0, (), ()))),
        ):
            self.enterContext(patch.object(target, name, value))
        self.enterContext(patch.dict(os.environ, {"PIRATEFACE_KEY": "pfct_" + "0" * 32, "PF_NO_BLOCK_PROOFS": "1"}))

    def pf(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", ["pf", "seed", "--build", "--name", "w"]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            try:
                end = cli.main()
            except SystemExit as e:
                end = e.code
        self.assertEqual(end, 130, out.getvalue() + err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_a_worker_that_stays_unreachable_says_so_again_later(self):
        _, err = self.pf()
        failures = [line for line in err.splitlines() if DOWN in line]
        at_cap = [line for line in failures if line.endswith("Checking again in about 300 s.")]
        # Six hours at the 300 s cap is about 70 retries. The line is repeated about once an hour, not each time.
        self.assertGreaterEqual(len(at_cap), HOURS - 1, failures)
        self.assertLess(len(failures), 20, failures)

    def test_an_idle_worker_still_says_nothing_is_queued_once(self):
        with patch.object(site, "request", lambda path, key, body, timeout=120: (204, None)):
            out, _ = self.pf()
        self.assertEqual(out.count("Nothing queued."), 1, out)


if __name__ == "__main__":
    unittest.main()
