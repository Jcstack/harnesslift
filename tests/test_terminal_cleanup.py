"""Check PTY ownership and cleanup ordering without a client or account."""

import os
import signal
import subprocess
import unittest
from unittest.mock import Mock, patch

from probe_parallel_stream import terminate_owned_client


@unittest.skipUnless(os.name == "posix", "Controlling terminals require POSIX")
class TerminalCleanupTests(unittest.TestCase):
    def test_owned_tty_is_closed_before_reaping(self):
        child = Mock(pid=12345)
        child.poll.return_value = None
        order = []

        def wait(timeout):
            self.assertEqual(timeout, 10)
            order.append("reap")

        child.communicate.side_effect = wait
        with patch.object(os, "getpgid", return_value=child.pid), patch.object(os, "getpgrp", return_value=1), \
                patch.object(os, "killpg", side_effect=lambda *_: order.append("signal")) as send, \
                patch.object(os, "close", side_effect=lambda _: order.append("release")) as close:
            self.assertTrue(terminate_owned_client(child, 42, close_terminal=True))
        self.assertEqual(order, ["signal", "release", "reap"])
        send.assert_called_once_with(child.pid, signal.SIGKILL)
        close.assert_called_once_with(42)

    def test_already_reaped_or_shared_group_never_receives_group_signal(self):
        for status in (None, 0):
            with self.subTest(status=status):
                child = Mock(pid=12345)
                child.poll.return_value = status
                with patch.object(os, "getpgid", return_value=99), patch.object(os, "killpg") as send, \
                        patch.object(os, "close") as close:
                    self.assertTrue(terminate_owned_client(child, 42, close_terminal=True))
                send.assert_not_called()
                self.assertEqual(child.kill.call_count, int(status is None))
                close.assert_called_once_with(42)

    def test_pipe_owner_retains_descriptor_and_timeouts_still_fail(self):
        child = Mock(pid=12345)
        child.poll.return_value = 0
        child.communicate.side_effect = subprocess.TimeoutExpired("fixture", 10)
        with patch.object(os, "close") as close:
            self.assertFalse(terminate_owned_client(child, 42))
        close.assert_not_called()
