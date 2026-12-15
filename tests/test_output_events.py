"""Exercise the optional pactl subscriber without GTK or an audio server."""
import subprocess
import threading
import unittest
from unittest import mock

from app_loader import load_app


class OutputEventTests(unittest.TestCase):
    def setUp(self):
        self.app = load_app("radio_output_events")
        self.cancelled = threading.Event()
        self.refresh = mock.Mock()
        self.popen = mock.Mock()
        self.process = self.popen.return_value
        self.process.poll.return_value = None
        self.app.diagnostic = mock.Mock()

    def watch(self, *steps):
        # Bytes simulate a readable pipe, None a timeout and "stop" cancellation.
        steps = iter(steps)
        now = 0.0
        read = mock.Mock()

        def wait(readers, writers, errors, timeout):
            nonlocal now
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 0.25)
            step = next(steps)
            if step is None:
                now += timeout
            elif step == "stop":
                self.cancelled.set()
            else:
                read.return_value = step
                return readers, [], []
            return [], [], []

        with mock.patch.object(self.app.subprocess, "Popen", self.popen), \
                mock.patch.object(self.app.select, "select", wait), \
                mock.patch.object(self.app.os, "read", read), \
                mock.patch.object(self.app.time, "monotonic", lambda: now):
            self.app.watch_route_events(self.cancelled, self.refresh)

    def test_sink_input_sink_and_server_bursts_schedule_one_check_each(self):
        self.app.GLib.idle_add.side_effect = lambda notify: self.assertFalse(notify())
        self.watch(
            b"Event 'change' on sink-in", b"put #7\n", None,
            b"Event 'new' on sink #3\n", b"Event 'remove' on sink #3\n", None,
            b"Event 'change' on server #4294967295\n", None, "stop",
        )
        self.assertEqual(self.refresh.call_count, 3)
        self.assertEqual(self.popen.call_args.args[0][-2:], ["pactl", "subscribe"])
        self.assertEqual(self.popen.call_args.kwargs["env"]["LC_ALL"], "C")
        self.process.stdout.close.assert_called_once()
        self.process.terminate.assert_called_once()
        self.process.wait.assert_called_once()

    def test_client_feedback_and_sources_do_not_trigger_more_checks(self):
        self.watch(b"Event 'new' on client #1\nEvent 'change' on source #4\n", None, "stop")
        self.app.GLib.idle_add.assert_not_called()

    def test_one_pending_refresh_and_cancellation_suppresses_stale_callback(self):
        event = b"Event 'remove' on sink #7\n"
        self.watch(event, None, event, None, "stop")
        self.app.GLib.idle_add.assert_called_once()
        notify = self.app.GLib.idle_add.call_args.args[0]
        self.assertFalse(notify())
        self.refresh.assert_not_called()

    def test_disconnect_schedules_final_check_then_leaves_periodic_fallback(self):
        self.process.poll.return_value = 1
        self.watch(b"")
        self.app.GLib.idle_add.assert_called_once()
        self.popen.assert_called_once()
        self.process.terminate.assert_not_called()

    def test_cancel_escalates_to_kill_and_reaps_unresponsive_subscriber(self):
        self.process.wait.side_effect = [subprocess.TimeoutExpired("pactl", 0.5), 0]
        self.watch("stop")
        self.process.kill.assert_called_once()
        self.assertEqual(self.process.wait.call_count, 2)
        self.app.GLib.idle_add.assert_not_called()

    def test_spawn_failure_is_nonfatal(self):
        self.popen.side_effect = OSError("no resources")
        self.watch()
        self.app.diagnostic.assert_called_once()
        self.app.GLib.idle_add.assert_not_called()

    def test_cancel_before_worker_starts_skips_spawn(self):
        with mock.patch.object(self.app.threading, "Thread") as thread:
            self.cancelled = self.app.start_route_watch(self.refresh)
            thread.return_value.start.assert_called_once()
        self.cancelled.set()
        self.watch()
        self.popen.assert_not_called()
