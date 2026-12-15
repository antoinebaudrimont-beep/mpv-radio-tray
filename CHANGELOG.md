# Changelog

## v0.3.0

### Linux
- Persist Bluetooth preferences, reconnect devices and verify the current sink before unmuting mpv.
- Monitor application routing through audio-server events and periodic checks.
- Recover stalled startup and interrupted streams with retry delays capped at five minutes.
- Keep Stop, station switching and shutdown responsive.
- Improve local Computer output identification, configuration parsing and preference warnings.
- Add rotating diagnostic logs and regression coverage. All 119 tests and ten physical acceptance checks passed on MX Linux.

### macOS
- Native Swift/AppKit menu-bar application with AVFoundation playback and no mpv dependency.
- Native output routing and AirPlay selection through available macOS routes. Receiver availability and activation depend on macOS and the network.
- Native lifecycle and sleep/wake handling, application and menu-bar icons.

Linux AirPlay output is not included. The project remains MIT licensed.

## v0.2.0

Earlier release. See the Git history for changes.
