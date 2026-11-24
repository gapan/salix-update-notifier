import unittest
from unittest import mock

import support

m = support.load_manager()


def upgrades_from(fixture_name):
    with open(support.fixture(fixture_name), "rb") as f:
        output = f.read()
    with mock.patch.object(m.os, "geteuid", return_value=0), \
         mock.patch.object(m.subprocess, "check_output",
                           return_value=output) as check_output:
        upgrades = m._get_slapt_get_upgrades()
    return upgrades, check_output


class SlaptGetUpgradeTests(unittest.TestCase):

    def test_not_root_returns_nothing(self):
        with mock.patch.object(m.os, "geteuid", return_value=1000), \
             mock.patch.object(m.subprocess, "check_output") as check_output:
            self.assertEqual(m._get_slapt_get_upgrades(), [])
        check_output.assert_not_called()

    def test_runs_slapt_get_in_the_c_locale(self):
        _, check_output = upgrades_from("slapt-get-upgrade.txt")
        args, kwargs = check_output.call_args
        self.assertIn("--upgrade", args[0])
        self.assertIn("--simulate", args[0])
        self.assertEqual(kwargs["env"]["LANG"], "C.utf8")

    def test_upgrade(self):
        upgrades, _ = upgrades_from("slapt-get-upgrade.txt")
        self.assertEqual(upgrades, [
            {"name": "depfinder", "old_version": "2.0",
             "new_version": "1.4.4", "new_dep": False},
        ])

    def test_new_dependencies_and_hyphenated_names(self):
        upgrades, _ = upgrades_from("slapt-get-upgrade-new-deps.txt")
        self.assertEqual(upgrades, [
            {"name": "libadwaita-gtk3", "old_version": "(new)",
             "new_version": "1.2.3", "new_dep": True},
            {"name": "gtk+3", "old_version": "3.24.43",
             "new_version": "3.24.49", "new_dep": False},
            {"name": "xf86-video-intel",
             "old_version": "git_20230223_31486f40",
             "new_version": "git_20240101_abcdef12", "new_dep": False},
        ])

    def test_nothing_to_upgrade(self):
        output = (b"Reading Package Lists...Done\n"
                  b"0 upgraded, 0 reinstalled, 0 newly installed, "
                  b"0 to remove, 0 not upgraded.\n\nDone\n")
        with mock.patch.object(m.os, "geteuid", return_value=0), \
             mock.patch.object(m.subprocess, "check_output",
                               return_value=output):
            self.assertEqual(m._get_slapt_get_upgrades(), [])


if __name__ == "__main__":
    unittest.main()
