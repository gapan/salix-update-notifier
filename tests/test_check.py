"""Tests for salix-update-manager --check-flatpak, used by the notifier loops."""

import io
import unittest
from unittest import mock

import support

m = support.load_manager()


class CheckFlatpakTests(unittest.TestCase):

    def check(self, installation, **listing):
        # check_flatpak sets FLATPAK_INSTALLATION; keep that to this test
        with mock.patch.object(m, "FLATPAK_INSTALLATION", "--user"), \
             mock.patch.object(m, "_get_flatpak_upgrades", **listing) as get, \
             mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            status = m.main(["--check-flatpak=" + installation])
            used = m.FLATPAK_INSTALLATION
        return status, used, stderr.getvalue(), get

    def test_updates(self):
        status, used, _, _ = self.check("system", return_value=[{"a": 1}])
        self.assertEqual((status, used), (0, "--system"))

    def test_no_updates(self):
        status, used, _, _ = self.check("user", return_value=[])
        self.assertEqual((status, used), (1, "--user"))

    def test_errors(self):
        status, _, stderr, _ = self.check(
            "system", side_effect=RuntimeError("no network"))
        self.assertEqual(status, 2)
        self.assertIn("no network", stderr)

    def test_opens_no_window(self):
        with mock.patch.object(m, "SalixUpdateManager") as window:
            self.check("user", return_value=[])
        window.assert_not_called()


if __name__ == "__main__":
    unittest.main()
