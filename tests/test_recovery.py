import unittest
from unittest import mock

from app_loader import load_app


class Player:
    returncode = None

    def poll(self):
        return self.returncode


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        app = self.app = load_app("radio_recovery")
        app.time = mock.Mock()
        self.at(0)
        app.shutil = mock.Mock()
        app.shutil.which.return_value = "/fake/mpv"
        app.spawn_player = mock.Mock(side_effect=lambda url: Player())
        app.signal_player = lambda process, sig: setattr(process, "returncode", -sig)
        app.remove_ipc_socket = mock.Mock()
        app.save_output_preference = mock.Mock()
        app.run_in_background = mock.Mock(side_effect=AssertionError("unexpected worker"))
        app.play_station("Station", "https://example.test/stream")
        self.original = app.player

    def at(self, elapsed):
        self.app.time.monotonic.return_value = 1000.0 + elapsed

    def report(self, elapsed, position=None, audio=None, paused=False):
        self.at(elapsed)
        status = {
            "ipc_ok": True, "paused_for_cache": False, "paused": paused,
            "time_pos": position, "audio_pts": audio, "eof_reached": False,
        }
        self.app.apply_watchdog_status(self.app.player, self.app.ipc_path, status)

    def test_responsive_ipc_without_clocks_restarts_at_launch_deadline(self):
        for elapsed in (5, 15, 25, 39.9):
            self.report(elapsed)
        self.assertIs(self.app.player, self.original)
        self.report(40)
        self.assertEqual(self.app.spawn_player.call_count, 2)

    def test_zero_from_start_is_not_playback_progress(self):
        for elapsed in (15, 20, 35, 40):
            self.report(elapsed, 0, 0)
        self.assertEqual(self.app.spawn_player.call_count, 2)

    def test_late_buffering_does_not_extend_startup_forever(self):
        self.report(25)
        self.at(40)
        self.app.apply_watchdog_status(self.original, self.app.ipc_path, {
            "ipc_ok": True, "paused_for_cache": True, "eof_reached": False, "time_pos": None,
        })
        self.assertEqual(self.app.spawn_player.call_count, 2)

    def test_late_playback_progress_prevents_startup_restart(self):
        self.report(15)
        self.report(35, 0)
        self.report(40, 4)
        self.report(45, 9)
        self.assertIs(self.app.player, self.original)
        self.assertTrue(self.app.time_pos_has_moved)

    def test_first_clock_or_decoder_start_at_deadline_gets_one_extra_sample(self):
        self.report(35)
        self.report(40, 0)
        self.assertIs(self.app.player, self.original)
        self.report(45, 5)
        self.assertTrue(self.app.time_pos_has_moved)

    def test_repeated_decoder_restarts_without_progress_have_a_deadline(self):
        status = {"ipc_ok": True, "paused_for_cache": False, "eof_reached": False,
                  "playback_started": True, "time_pos": None}
        for elapsed in (15, 35, 40):
            self.at(elapsed)
            self.app.apply_watchdog_status(self.original, self.app.ipc_path, status)
        self.assertIs(self.app.player, self.original)
        self.at(45)
        self.app.apply_watchdog_status(self.original, self.app.ipc_path, status)
        self.assertEqual(self.app.spawn_player.call_count, 2)

    def test_audio_timestamps_sustain_playback_when_position_is_missing_or_frozen(self):
        for elapsed in range(15, 110, 5):
            self.report(elapsed, None if elapsed < 55 else 0, audio=elapsed + 500)
        self.assertIs(self.app.player, self.original)
        self.assertTrue(self.app.time_pos_has_moved)

    def test_alternating_static_clocks_are_independent(self):
        self.report(15, 1)
        self.report(20, audio=990)
        self.report(25, 1)
        self.report(30, audio=990)
        self.assertFalse(self.app.time_pos_has_moved)
        self.report(40, 1)
        self.assertEqual(self.app.spawn_player.call_count, 2)

    def test_pause_suspends_startup_and_stall_deadlines(self):
        for elapsed in range(15, 81, 5):
            self.report(elapsed, 0, paused=True)
        self.report(85, 0)
        self.report(90, 5)
        for elapsed in range(95, 161, 5):
            self.report(elapsed, 5, paused=True)
        self.report(165, 5)
        self.report(170, 10)
        self.assertIs(self.app.player, self.original)

    def test_lost_clocks_restart_only_after_sustained_stall(self):
        self.report(15, 0, 500)
        self.report(20, 5, 505)
        self.report(25)
        self.report(49.9)
        self.assertIs(self.app.player, self.original)
        self.report(50)
        self.assertEqual(self.app.spawn_player.call_count, 2)

    def exit_player(self, elapsed):
        self.at(elapsed)
        self.app.player.returncode = 2
        self.app.watchdog_tick()

    def test_repeat_failures_back_off_and_cap_at_five_minutes(self):
        self.exit_player(5)
        self.assertEqual(self.app.spawn_player.call_count, 2)
        last = 5
        for delay in (30, 60, 120, 240, 300, 300):
            count = self.app.spawn_player.call_count
            self.exit_player(last + 1)
            self.assertEqual(self.app.output_phase, "retrying")
            self.at(last + delay - 0.1)
            self.app.watchdog_tick()
            self.assertIsNone(self.app.player)
            self.assertEqual(self.app.spawn_player.call_count, count)
            last += delay
            self.at(last)
            self.app.watchdog_tick()
            self.assertEqual(self.app.spawn_player.call_count, count + 1)
            self.assertIsNotNone(self.app.player)

    def test_stop_cancels_waiting_retry(self):
        self.exit_player(5)
        self.exit_player(6)
        self.app.stop_current_station()
        self.at(400)
        self.app.watchdog_tick()
        self.assertEqual(self.app.spawn_player.call_count, 2)
        self.assertIsNone(self.app.current_station)
        self.assertIsNone(self.app.player)

    def test_startup_configuration_failure_waits_for_manual_correction(self):
        self.original.returncode = 1
        self.app.watchdog_tick()
        self.assertEqual(self.app.output_phase, "unavailable")
        self.assertIn("configuration", self.app.output_status)
        self.at(400)
        self.app.watchdog_tick()
        self.assertEqual(self.app.spawn_player.call_count, 1)

    def test_manual_station_and_output_choices_bypass_cooldown(self):
        self.exit_player(5)
        self.exit_player(6)
        self.app.play_station("Other", "https://example.test/other")
        self.app.spawn_player.assert_called_with("https://example.test/other")
        self.exit_player(7)
        self.assertEqual(self.app.spawn_player.call_count, 4)
        self.exit_player(8)
        self.app.choose_output(None)
        self.exit_player(9)
        self.assertEqual(self.app.spawn_player.call_count, 6)

    def test_backoff_resets_after_a_full_minute_of_uninterrupted_progress(self):
        self.exit_player(5)
        self.exit_player(35)
        self.assertEqual(self.app.restart_delay, 60)
        self.report(50, 0)
        for elapsed in range(55, 85, 5):
            self.report(elapsed, elapsed)
        self.report(85)  # Interrupt the healthy interval without causing a stall.
        for elapsed in range(90, 150, 5):
            self.report(elapsed, elapsed)
        self.assertEqual(self.app.restart_delay, 60)
        self.report(150, 150)
        self.assertEqual(self.app.restart_delay, 30)
        self.assertIsNone(self.app.last_restart_at)
        self.exit_player(151)
        self.assertEqual(self.app.restart_delay, 30)


if __name__ == "__main__":
    unittest.main()
