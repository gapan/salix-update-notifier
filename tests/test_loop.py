"""Tests for the configuration handling in salix-update-notifier-loop."""

import os
import shutil
import subprocess
import tempfile
import unittest

import support

VARIABLES = ("CONFIG_FILE", "NOTIFY_SEND", "INITIAL_INTERVAL", "INTERVAL",
             "USER_INTERVAL")


class LoopConfigTests(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.local_conf = os.path.join(tmp.name, "local.conf")
        self.global_conf = os.path.join(tmp.name, "global.conf")

    def write(self, path, text):
        with open(path, "w") as f:
            f.write(text)

    def read_configuration(self, *steps):
        """
        Run read_configuration once per step. A step is a callable run first,
        to change the config files in between. Returns the variables after
        each run, as a list of dicts.
        """
        fifo_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, fifo_dir)
        go = os.path.join(fifo_dir, "go")
        os.mkfifo(go)
        script = support.shell_functions(support.LOOP_SCRIPT,
                                         "read_configuration")
        script += '''
DEFAULT_INITIAL_INTERVAL=10m
DEFAULT_INTERVAL=2h
DEFAULT_USER_INTERVAL=2h
CONFIG_FILE_LOCAL=%s
CONFIG_FILE_GLOBAL=%s
for i in $(seq %d); do
    read -r _ < %s
    read_configuration
    for v in %s; do printf '%%s=%%s\\n' "$v" "${!v}"; done
    echo ---
done
''' % (self.local_conf, self.global_conf, len(steps), go, " ".join(VARIABLES))
        proc = subprocess.Popen(["bash", "-c", script], stdout=subprocess.PIPE,
                                text=True)
        results = []
        for step in steps:
            step()
            with open(go, "w") as f:
                f.write("\n")
            values = {}
            for line in iter(proc.stdout.readline, "---\n"):
                key, _, value = line.rstrip("\n").partition("=")
                values[key] = value
            results.append(values)
        proc.wait()
        return results

    def test_defaults(self):
        [values] = self.read_configuration(lambda: None)
        self.assertEqual(values, {"CONFIG_FILE": "", "NOTIFY_SEND": "true",
                                  "INITIAL_INTERVAL": "10m", "INTERVAL": "2h",
                                  "USER_INTERVAL": "2h"})

    def test_removed_settings_go_back_to_the_defaults(self):
        first, second = self.read_configuration(
            lambda: self.write(self.global_conf,
                               "interval=30m\nuser-interval=4h\n"
                               "initial-interval=1m\n"),
            lambda: self.write(self.global_conf, "\n"))
        self.assertEqual((first["INTERVAL"], first["USER_INTERVAL"],
                          first["INITIAL_INTERVAL"]), ("30m", "4h", "1m"))
        self.assertEqual((second["INTERVAL"], second["USER_INTERVAL"],
                          second["INITIAL_INTERVAL"]), ("2h", "2h", "10m"))

    def test_removed_user_config_falls_back_to_the_global_one(self):
        def write_both():
            self.write(self.global_conf, "interval=3h\n")
            self.write(self.local_conf, "interval=30m\n")
        first, second = self.read_configuration(
            write_both, lambda: os.remove(self.local_conf))
        self.assertEqual(first["CONFIG_FILE"], self.local_conf)
        self.assertEqual(first["INTERVAL"], "30m")
        self.assertEqual(second["CONFIG_FILE"], self.global_conf)
        self.assertEqual(second["INTERVAL"], "3h")

    def test_removed_config_file(self):
        first, second = self.read_configuration(
            lambda: self.write(self.global_conf, "interval=3h\n"),
            lambda: os.remove(self.global_conf))
        self.assertEqual(first["CONFIG_FILE"], self.global_conf)
        self.assertEqual(second["CONFIG_FILE"], "")
        self.assertEqual(second["INTERVAL"], "2h")

    @unittest.skipUnless(os.access("/usr/bin/notify-send", os.X_OK),
                         "needs /usr/bin/notify-send")
    def test_turning_notifications_off(self):
        first, second = self.read_configuration(
            lambda: self.write(self.global_conf, "notification=true\n"),
            lambda: self.write(self.global_conf, "notification=false\n"))
        self.assertEqual(first["NOTIFY_SEND"], "/usr/bin/notify-send")
        self.assertEqual(second["NOTIFY_SEND"], "true")


if __name__ == "__main__":
    unittest.main()
