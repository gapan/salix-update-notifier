"""Tests for the configuration handling in salix-update-notifier-loop."""

import os
import shutil
import signal
import subprocess
import tempfile
import time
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
        script = support.shell_functions(support.LOOP_SCRIPT, "config_value",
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
        proc.stdout.close()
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

    def test_whitespace_around_equals(self):
        # salix-update-manager accepts this, so the loop must too.
        [values] = self.read_configuration(
            lambda: self.write(self.global_conf, " interval = 30m \n"))
        self.assertEqual(values["INTERVAL"], "30m")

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


class PauseTests(unittest.TestCase):

    def run_pause(self, interval, default):
        """Run pause and return (seconds it took, stderr)."""
        script = support.shell_functions(support.LOOP_SCRIPT, "pause")
        script += "\npause %s %s\n" % (interval, default)
        start = time.monotonic()
        result = subprocess.run(["bash", "-c", script], capture_output=True,
                                text=True, timeout=10)
        return time.monotonic() - start, result.stderr

    def test_valid_interval(self):
        elapsed, stderr = self.run_pause("0.2", "5")
        self.assertLess(elapsed, 3)
        self.assertEqual(stderr, "")

    def test_invalid_interval_falls_back_to_the_default(self):
        elapsed, stderr = self.run_pause("soon", "1")
        self.assertGreaterEqual(elapsed, 1)
        self.assertEqual(stderr, "")


def descendants(pid):
    """PIDs of every process below pid, with their command lines."""
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="],
                         capture_output=True, text=True).stdout
    children = {}
    for line in out.splitlines():
        child, parent, args = line.split(None, 2)
        children.setdefault(int(parent), []).append((int(child), args))
    found, todo = {}, [pid]
    while todo:
        for child, args in children.get(todo.pop(), []):
            found[child] = args
            todo.append(child)
    return found


class RestartTests(unittest.TestCase):
    """
    Runs a copy of the loop with its absolute paths pointed at stubs: a check
    that always finds updates and a tray icon that just sleeps.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = tmp.name
        os.makedirs(os.path.join(d, ".config"))
        self.write(os.path.join(d, ".config", "salix-update-notifier"),
                   "initial-interval=1s\ninterval=1h\nuser-interval=1h\n")
        self.write(os.path.join(d, "check"), "#!/bin/sh\nexit 0\n", 0o755)
        self.write(os.path.join(d, "tray"), "#!/bin/sh\nexec sleep 1001\n",
                   0o755)
        with open(support.LOOP_SCRIPT) as f:
            loop = f.read()
        loop = loop.replace(
            "/usr/libexec/salix-update-notifier-check-for-updates",
            os.path.join(d, "check"))
        loop = loop.replace("/usr/libexec/salix-update-notifier-tray-icon",
                            os.path.join(d, "tray"))
        loop = loop.replace("/usr/bin/flatpak", os.path.join(d, "no-flatpak"))
        self.loop = os.path.join(d, "loop")
        self.write(self.loop, loop)
        env = dict(os.environ, HOME=d)
        # Own session, so that whatever happens the cleanup can kill it all.
        self.proc = subprocess.Popen(["/bin/bash", self.loop], env=env,
                                     start_new_session=True,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        self.addCleanup(self.kill_session)

    def kill_session(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()

    def write(self, path, text, mode=0o644):
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)

    def test_stopping_the_loop_leaves_nothing_behind(self):
        # Wait for the tray icon stub, and for the user loop to be sleeping.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            running = descendants(self.proc.pid)
            commands = list(running.values())
            if "sleep 1001" in commands and "sleep 1h" in commands:
                break
            time.sleep(0.1)
        else:
            self.fail("the loop did not get going: %r" % running)

        # This is what salix-update-notifier does.
        subprocess.run(["pkill", "--full", "--uid", str(os.getuid()),
                        "/bin/bash " + self.loop])
        self.proc.wait(timeout=5)
        time.sleep(0.5)
        left = {pid: args for pid, args in running.items()
                if os.path.exists("/proc/%d" % pid)}
        self.assertEqual(left, {})


if __name__ == "__main__":
    unittest.main()
