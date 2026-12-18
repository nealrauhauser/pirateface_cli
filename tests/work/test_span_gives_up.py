"""A span fetch that gives up must surface WorkUnreachable, never BufferError (#480). No network.

The error a cut-short read returns carries a traceback whose frames hold the memoryview slice the read was
given; while that is alive the span's anonymous map stays exported and closing it raises BufferError.
"""

import http.client
import unittest
from unittest import mock

from pirateface.work import source
from pirateface.work.errors import WorkUnreachable


class Failing:
    """A response whose every read fails the way the socket or http.client would, holding the buffer it got."""

    def __init__(self, error):
        self.error = error

    def readinto(self, b):
        raise self.error

    def close(self):
        pass


class SpanGivesUp(unittest.TestCase):
    def read_with(self, error):
        with (
            mock.patch.object(source, "_discover", return_value=(("http://x/f", {}), 1000)),
            mock.patch.object(source.Stream, "_connect", return_value=Failing(error)),
            mock.patch.object(source, "_backoff", return_value=0.0),
        ):
            stream = source.Stream("http://x/f", {}, "f.png", lambda *a: None, lambda *a: None, connections=1)
            with stream:
                stream.read(16384)

    def test_timeouts_end_in_work_unreachable(self):
        with self.assertRaisesRegex(WorkUnreachable, r"f\.png: the connection to Hugging Face kept dropping"):
            self.read_with(TimeoutError("The read operation timed out"))

    def test_resets_end_in_work_unreachable(self):
        with self.assertRaisesRegex(WorkUnreachable, "Connection reset"):
            self.read_with(ConnectionResetError("Connection reset by peer"))

    def test_incomplete_reads_end_in_work_unreachable(self):
        with self.assertRaises(WorkUnreachable):
            self.read_with(http.client.IncompleteRead(b"", 1000))
