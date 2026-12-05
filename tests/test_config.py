import os
import tempfile
import unittest
from unittest import mock

import support

m = support.load_manager()


class ConfigTestCase(unittest.TestCase):
    """Runs each test with a temporary HOME and global config path."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        os.makedirs(os.path.join(self.home, ".config"))
        self.global_conf = os.path.join(tmp.name, "salix-update-notifier.conf")
        self.local_conf = os.path.join(self.home, ".config",
                                       "salix-update-notifier")

        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PKEXEC_UID", None)

        conf = mock.patch.object(m, "CONFIG_FILE_GLOBAL", self.global_conf)
        conf.start()
        self.addCleanup(conf.stop)

    def write(self, path, text):
        with open(path, "w") as f:
            f.write(text)


class ConfigFileTests(ConfigTestCase):

    def test_no_config_file(self):
        self.assertIsNone(m._config_file())
        self.assertEqual(m._read_config(), {})

    def test_global_config_used_without_a_user_config(self):
        self.write(self.global_conf, "interval=2h\n")
        self.assertEqual(m._config_file(), self.global_conf)

    def test_user_config_replaces_global_config(self):
        self.write(self.global_conf, "notification=true\n")
        self.write(self.local_conf, "interval=30m\n")
        self.assertEqual(m._read_config(), {"interval": "30m"})

    def test_pkexec_uses_the_invoking_users_config(self):
        self.write(self.local_conf, "exit-timeout=5m\n")
        user = mock.Mock(pw_dir=self.home)
        with mock.patch.dict(os.environ, {"HOME": "/root",
                                          "PKEXEC_UID": "1000"}), \
             mock.patch.object(m.pwd, "getpwuid", return_value=user) as getpwuid:
            self.assertEqual(m._config_file(), self.local_conf)
        getpwuid.assert_called_once_with(1000)

    def test_unknown_pkexec_uid_falls_back_to_home(self):
        self.write(self.local_conf, "interval=1h\n")
        with mock.patch.dict(os.environ, {"PKEXEC_UID": "not-a-number"}):
            self.assertEqual(m._config_file(), self.local_conf)

    def test_parsing(self):
        self.write(self.global_conf,
                   "# a comment\n"
                   "\n"
                   "no equals sign here\n"
                   " interval = 3h \n"
                   "interval=5h\n"
                   "exit-timeout=2m\n")
        self.assertEqual(m._read_config(),
                         {"interval": "3h", "exit-timeout": "2m"})


class NotificationTests(unittest.TestCase):

    def test_only_true_enables_notifications(self):
        self.assertTrue(m._notifications_enabled({"notification": "true"}))
        for value in ("false", "yes", "True", ""):
            with self.subTest(value=value):
                self.assertFalse(
                    m._notifications_enabled({"notification": value}))
        self.assertFalse(m._notifications_enabled({}))


class TraySpinConfigTests(unittest.TestCase):

    def test_only_false_stops_the_spin(self):
        self.assertFalse(m._tray_spin_enabled({"tray-spin": "false"}))
        for value in ("true", "no", "False", ""):
            with self.subTest(value=value):
                self.assertTrue(m._tray_spin_enabled({"tray-spin": value}))
        self.assertTrue(m._tray_spin_enabled({}))


class ExitTimeoutTests(unittest.TestCase):

    def check(self, value, expected):
        with self.subTest(value=value):
            self.assertEqual(m._exit_timeout({"exit-timeout": value}), expected)

    def test_default(self):
        self.assertEqual(m._exit_timeout({}), m.DEFAULT_EXIT_TIMEOUT)

    def test_suffixes(self):
        self.check("45", 45)
        self.check("45s", 45)
        self.check("5m", 300)
        self.check("2h", 7200)
        self.check("1d", 86400)
        self.check("5M", 300)

    def test_never(self):
        self.check("never", None)
        self.check("forever", None)
        self.check("NEVER", None)
        self.check("0", None)
        self.check("0m", None)
        self.check("-5", None)

    def test_unusable_values_fall_back_to_the_default(self):
        for value in ("", "m", "soon", "1.5h", "5x"):
            self.check(value, m.DEFAULT_EXIT_TIMEOUT)


if __name__ == "__main__":
    unittest.main()
