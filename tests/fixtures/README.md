Saved command output used by the tests.

- `slapt-get-upgrade.txt`: real `LANG=C.utf8 slapt-get --upgrade --simulate`
  output.
- `slapt-get-upgrade-new-deps.txt`: written by hand in the same format, to
  cover new dependencies and package names that contain hyphens.

The flatpak tests (`../test_flatpak.py`) need no saved output: they use
stand-ins for the libflatpak objects and write their own appstream data.
