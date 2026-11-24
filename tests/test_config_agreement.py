"""
salix-update-notifier-loop (bash) and salix-update-manager (Python) each read
the configuration file. These tests run both parsers on the same files and
check that they come up with the same values.
"""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

import support

m = support.load_manager()

KEYS = ("interval", "initial-interval", "user-interval", "notification",
        "exit-timeout")

CASES = {
    "plain": "interval=30m\nnotification=true\nexit-timeout=5m\n",
    "spaces around =": "interval = 30m\nnotification = true\n",
    "leading and trailing whitespace": "  interval=30m  \n\tnotification=true\t\n",
    "first occurrence wins": "interval=30m\ninterval=1h\n",
    "empty value wins too": "interval=\ninterval=1h\n",
    "comments": "# interval=1h\n#notification=true\ninterval=30m\n",
    "no equals sign": "interval\nnotification true\n",
    "equals sign in the value": "exit-timeout=a=b\n",
    "similar keys": "user-interval=4h\ninitial-interval=1m\ninterval=2h\n",
    "windows line endings": "interval=30m\r\nnotification=true\r\n",
    "empty file": "",
}


class AgreementTests(unittest.TestCase):

    def bash_values(self, path):
        script = support.shell_functions(support.LOOP_SCRIPT, "config_value")
        script += "\nCONFIG_FILE=%s\n" % path
        for key in KEYS:
            script += 'printf "%%s\\n" "$(config_value %s)"\n' % key
        out = subprocess.run(["bash", "-c", script], capture_output=True,
                             text=True, check=True).stdout
        return dict(zip(KEYS, out.split("\n")))

    def python_values(self, path):
        with mock.patch.object(m, "_config_file", return_value=path):
            config = m._read_config()
        return {key: config.get(key, "") for key in KEYS}

    def test_both_parsers_agree(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "salix-update-notifier.conf")
            for name, text in CASES.items():
                with self.subTest(name), open(path, "w") as f:
                    f.write(text)
                    f.flush()
                    self.assertEqual(self.bash_values(path),
                                     self.python_values(path))

    def test_spaces_around_equals(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "salix-update-notifier.conf")
            with open(path, "w") as f:
                f.write(" interval = 30m \n")
            self.assertEqual(self.bash_values(path)["interval"], "30m")


if __name__ == "__main__":
    unittest.main()
