import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app_loader import load_app


class ConfigurationTest(unittest.TestCase):
    def setUp(self):
        self.app = load_app("radio_configuration_test")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app.STATIONS_FILE = Path(directory.name) / "stations.txt"
        self.app.OUTPUT_FILE = Path(directory.name) / "output.json"
        self.app.diagnostic = mock.Mock()

    def test_bad_station_lines_do_not_hide_valid_entries_or_leak_data(self):
        original = (b"\xef\xbb\xbf# Stations\r\n"
                    b" First | https://example.test/music?token=private\r\n"
                    b"broken\xff|https://example.test/private\n"
                    b"missing separator\n"
                    b"|https://example.test/\n"
                    b"# empty line follows\n\n"
                    b"Last|http://[::1]:8000/audio\n")
        self.app.STATIONS_FILE.write_bytes(original)
        warnings = []
        self.assertEqual(self.app.load_stations(warnings), [
            ("First", "https://example.test/music?token=private"),
            ("Last", "http://[::1]:8000/audio"),
        ])
        self.assertIn("3, 4, 5", warnings[0])
        self.assertNotIn("private", str(warnings) + str(self.app.diagnostic.call_args_list))
        self.assertEqual(self.app.STATIONS_FILE.read_bytes(), original)

    def test_invalid_network_addresses_and_non_stream_arguments_are_skipped(self):
        for value in ("", "--no-audio", "file:///tmp/file", "https://", "http://:80",
                      "http://[", "https://host:99999", "http://bad port/", "https://host/\x00"):
            with self.subTest(value=value):
                self.app.STATIONS_FILE.write_text(f"Test|{value}\n")
                self.assertEqual(self.app.load_stations(), [])

    def test_missing_and_unreadable_files_are_distinguished(self):
        warnings = []
        self.assertEqual(self.app.load_stations(warnings), [])
        self.assertFalse(warnings)
        self.app.STATIONS_FILE.mkdir()
        self.assertEqual(self.app.load_stations(warnings), [])
        self.assertIn("Could not read", warnings[0])

    def test_failed_replace_preserves_preference_and_warns_until_successful_save(self):
        app = self.app
        app.output_status_item = mock.Mock()
        app.OUTPUT_FILE.write_text('{"output": null}')
        app.requested_output = "11:22:33:44:55:66"
        with mock.patch.object(Path, "replace", side_effect=OSError("private path")):
            app.save_output_preference()
        self.assertEqual(list(app.OUTPUT_FILE.parent.iterdir()), [app.OUTPUT_FILE])
        self.assertEqual(json.loads(app.OUTPUT_FILE.read_text()), {"output": None})
        app.set_output_status("Bluetooth audio routed", "ready")
        label = app.output_status_item.set_label.call_args.args[0]
        self.assertIn("Bluetooth audio routed", label)
        self.assertIn("session only", label)
        self.assertNotIn("private", str(app.diagnostic.call_args_list))
        self.assertNotIn(app.requested_output, str(app.diagnostic.call_args_list))
        app.save_output_preference()
        self.assertEqual(json.loads(app.OUTPUT_FILE.read_text()), {"output": app.requested_output})
        app.output_status_item.set_label.assert_called_with("Bluetooth audio routed")


class DiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.app = load_app("radio_diagnostics_test")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        environment = mock.patch.dict(self.app.os.environ, {"XDG_STATE_HOME": directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(self.close_handlers)

    def close_handlers(self):
        for handler in self.app.log.handlers[:]:
            self.app.log.removeHandler(handler)
            handler.close()

    def test_unwritable_diagnostics_are_nonfatal(self):
        with mock.patch.object(Path, "mkdir", side_effect=OSError):
            self.app.configure_diagnostics()
        self.app.diagnostic("Ignored")
        self.assertFalse(self.app.log.handlers)

    def test_diagnostics_record_state_and_delays_without_urls_or_device_addresses(self):
        app = self.app
        app.configure_diagnostics()
        app.current_station = ("Private", "https://example.test/secret?token=private")
        app.requested_output = "11:22:33:44:55:66"
        app.last_restart_at = 100
        with mock.patch.object(app.time, "monotonic", return_value=105):
            app.handle_player_exit(2)
            app.watchdog_tick()
        path = self.state / "mpv-radio-tray" / "player.log"
        text = path.read_text()
        self.assertIn("code 2", text)
        self.assertIn("retry in 25.0 seconds", text)
        self.assertEqual(text.count("waiting to retry"), 1)
        self.assertNotIn(app.requested_output, text)
        self.assertNotIn("private", text.lower())
        self.assertNotIn("example.test", text)
        for _ in range(160):
            app.diagnostic("%s", "x" * 1024)
        self.assertEqual({p.name for p in path.parent.iterdir()}, {"player.log", "player.log.1"})
        self.assertTrue(all(p.stat().st_size <= 65536 for p in path.parent.iterdir()))
