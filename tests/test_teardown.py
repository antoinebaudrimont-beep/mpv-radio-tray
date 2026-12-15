import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app_loader import load_app


class TeardownTest(unittest.TestCase):
    def setUp(self):
        self.app = load_app("radio_teardown")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.socket = Path(temp.name) / "old.sock"
        self.socket.touch()
        self.app.ipc_path = str(self.socket)
        self.old = mock.Mock(pid=1234)
        self.old.poll.return_value = None
        self.app.player = self.old
        self.killpg = self.patch(self.app.os, "killpg")
        self.clock = self.patch(self.app.time, "monotonic", return_value=100.0)
        self.launch = self.patch(self.app, "launch_player")
        self.patch(self.app, "diagnostic")

    def patch(self, obj, name, **kwargs):
        patcher = mock.patch.object(obj, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def reaper(self):
        self.app.GLib.timeout_add.assert_called_once()
        return self.app.GLib.timeout_add.call_args.args[1]

    def test_stop_returns_immediately_escalates_once_and_keeps_ownership(self):
        self.app.stop_current_station()
        self.old.wait.assert_not_called()
        self.assertIsNone(self.app.player)
        self.assertIsNone(self.app.ipc_path)
        self.assertIs(self.app.stopping_player, self.old)
        reap = self.reaper()
        self.clock.return_value = 101.9
        self.assertTrue(reap())
        self.killpg.assert_called_once_with(1234, signal.SIGTERM)
        self.clock.return_value = 102
        self.assertTrue(reap())
        self.assertTrue(reap())
        self.assertEqual(self.killpg.call_args_list, [
            mock.call(1234, signal.SIGTERM), mock.call(1234, signal.SIGKILL),
        ])
        self.assertTrue(self.socket.exists())
        self.assertIs(self.app.stopping_player, self.old)
        self.old.poll.return_value = -signal.SIGKILL
        self.assertFalse(reap())
        self.assertFalse(self.socket.exists())
        self.assertIsNone(self.app.stopping_player)
        self.old.wait.assert_not_called()

    def test_latest_station_wins_only_after_old_player_exits(self):
        self.app.play_station("First", "https://example.test/first")
        self.app.play_station("Last", "https://example.test/last")
        self.app.watchdog_tick()
        self.launch.assert_not_called()
        reap = self.reaper()
        self.assertTrue(reap())
        self.killpg.assert_called_once_with(1234, signal.SIGTERM)
        self.old.poll.return_value = 0
        self.assertFalse(reap())
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args[:2], ("Last", "https://example.test/last"))
        self.assertIsNone(self.app.stopping_player)
        self.assertFalse(self.socket.exists())

    def test_failed_mute_on_wrong_route_skips_grace_and_still_reaps(self):
        self.app.apply_live_route(self.app.output_generation, self.old, "wrong", False)
        self.killpg.assert_called_once_with(1234, signal.SIGKILL)
        self.assertEqual(self.app.output_phase, "unavailable")
        self.assertIs(self.app.stopping_player, self.old)
        self.old.poll.return_value = -signal.SIGKILL
        self.assertFalse(self.reaper()())
        self.assertIsNone(self.app.stopping_player)
        self.assertFalse(self.socket.exists())

    def test_stop_cancels_pending_start(self):
        self.app.play_station("First", "https://example.test/first")
        self.app.stop_current_station()
        self.old.poll.return_value = 0
        self.assertFalse(self.reaper()())
        self.launch.assert_not_called()
        self.assertIsNone(self.app.current_station)

    def test_output_change_replaces_pending_station_launch_before_cleanup(self):
        self.patch(self.app, "save_output_preference")
        prepare = self.patch(self.app, "prepare_output")
        self.app.play_station("Next", "https://example.test/next")
        self.app.select_computer_output()
        self.app.watchdog_tick()
        prepare.assert_not_called()
        self.launch.assert_not_called()
        self.old.poll.return_value = 0
        self.assertFalse(self.reaper()())
        prepare.assert_called_once_with(("Next", "https://example.test/next"))
        self.launch.assert_not_called()
        self.assertEqual(self.app.requested_output, "computer")

    def test_quit_waits_for_reap_and_cancels_pending_start(self):
        self.app.play_station("First", "https://example.test/first")
        self.app.quit_app()
        self.app.after_player_stopped(self.launch)
        self.app.Gtk.main_quit.assert_not_called()
        self.old.poll.return_value = 0
        self.assertFalse(self.reaper()())
        self.app.Gtk.main_quit.assert_called_once_with()
        self.app.after_player_stopped(self.launch)
        self.launch.assert_not_called()
        self.assertFalse(self.socket.exists())

    def test_unexpected_main_loop_exit_drains_an_outstanding_stop(self):
        self.patch(self.app, "load_output_preference")
        self.patch(self.app, "start_indicator")
        self.app.Gtk.main.side_effect = lambda: self.app.play_station("A", "https://example.test/a")

        def finish_after_kill(timeout):
            if self.killpg.call_count < 2:
                raise subprocess.TimeoutExpired("mpv", timeout)
            self.old.poll.return_value = -signal.SIGKILL

        self.old.wait.side_effect = finish_after_kill
        self.app.main()
        self.assertEqual(self.killpg.call_args_list, [
            mock.call(1234, signal.SIGTERM), mock.call(1234, signal.SIGKILL),
        ])
        self.assertIsNone(self.app.stopping_player)
        self.assertFalse(self.socket.exists())
        self.launch.assert_not_called()
        self.assertFalse(self.reaper()())


if __name__ == "__main__":
    unittest.main()
