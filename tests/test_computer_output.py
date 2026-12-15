import unittest
from unittest import mock

from app_loader import load_app


class ComputerOutputTest(unittest.TestCase):
    def setUp(self):
        self.app = load_app("radio_computer_test")

    def resolve(self, default, sinks):
        with (mock.patch.object(self.app, "default_sink_name", return_value=default),
              mock.patch.object(self.app, "pactl_sinks", return_value=sinks)):
            return self.app.computer_sink_name()

    def test_prefers_current_local_device_even_when_it_is_not_first(self):
        built_in = {"name": "alsa_output.pci-0000_00_1f.3.analog-stereo"}
        for name in ("alsa_output.usb-DAC.analog-stereo", "alsa_output.pci-0000_01_00.1.hdmi-stereo"):
            with self.subTest(name=name):
                self.assertEqual(self.resolve(name, [built_in, {"name": name}]), name)

    def test_remote_default_falls_back_to_first_local_device(self):
        for name in ("raop_sink.receiver.local.192.0.2.1.7000", "raop_output.receiver.local",
                     "tunnel.remote", "bluez_output.11_22_33_44_55_66.1"):
            with self.subTest(name=name):
                sinks = [{"name": name}, {"name": "alsa_output.usb-DAC"}, {"name": "alsa_output.laptop"}]
                self.assertEqual(self.resolve(name, sinks), "alsa_output.usb-DAC")

    def test_renamed_local_device_can_be_identified_by_alsa_metadata(self):
        for properties in ({"device.api": "alsa"}, {"alsa.card": "0"}):
            with self.subTest(properties=properties):
                renamed = {"name": "my-speakers", "properties": properties}
                self.assertEqual(self.resolve(None, [renamed]), "my-speakers")

    def test_unknown_virtual_network_and_bluetooth_outputs_are_never_computer(self):
        for sink in (
            {"name": "custom", "description": "Built-in Speakers"},
            {"name": "auto_null", "driver": "module-null-sink.c"},
            {"name": "alsa_output.laptop.monitor"},
            {"name": "alsa_output.loop", "properties": {"node.virtual": "true"}},
            {"name": "alsa_output.alias", "properties": {"device.api": "bluez5"}},
            {"name": "renamed", "properties": {"api.bluez5.address": "11:22:33:44:55:66"}},
            {"name": "raop_sink.receiver.local.192.0.2.1.7000"},
            {"name": "raop_output.room"},
        ):
            with self.subTest(sink=sink):
                self.assertIsNone(self.resolve(sink["name"], [sink]))

    def test_stale_default_needs_a_current_sink(self):
        old = "alsa_output.usb-disconnected"
        self.assertIsNone(self.resolve(old, []))
        self.assertEqual(self.resolve(old, [{"name": "alsa_output.laptop"}]), "alsa_output.laptop")
