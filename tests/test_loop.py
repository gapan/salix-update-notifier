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


class ScriptCopyTestCase(unittest.TestCase):
    """
    Runs copies of the shell scripts with their absolute paths pointed at
    stubs. Stubs can append to self.log through $STUB_LOG.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.log = os.path.join(self.dir, "stub.log")
        open(self.log, "w").close()
        self.env = dict(os.environ, HOME=self.dir, STUB_LOG=self.log)

    def write(self, path, text, mode=0o644):
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)

    def stub(self, name, body):
        path = os.path.join(self.dir, name)
        self.write(path, "#!/bin/sh\n" + body + "\n", 0o755)
        return path

    def copy_script(self, script, replacements):
        with open(script) as f:
            text = f.read()
        for real, stub in replacements.items():
            self.assertIn(real, text)
            text = text.replace(real, stub)
        path = os.path.join(self.dir, os.path.basename(script))
        self.write(path, text, 0o755)
        return path

    def logged(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def start_loop(self, replacements, config):
        os.makedirs(os.path.join(self.dir, ".config"), exist_ok=True)
        self.write(os.path.join(self.dir, ".config", "salix-update-notifier"),
                   config)
        self.loop = self.copy_script(support.LOOP_SCRIPT, replacements)
        # Own session, so that whatever happens the cleanup can kill it all.
        self.proc = subprocess.Popen(["/bin/bash", self.loop], env=self.env,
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

    def wait_for_log(self, line, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if line in self.logged():
                return
            time.sleep(0.1)
        self.fail("%r never logged: %r" % (line, self.logged()))


class RestartTests(ScriptCopyTestCase):
    """A check that always finds updates and a tray icon that just sleeps."""

    def setUp(self):
        super().setUp()
        self.start_loop({
            "/usr/libexec/salix-update-notifier-check-for-updates":
                self.stub("check", "exit 0"),
            "/usr/libexec/salix-update-notifier-tray-icon":
                self.stub("tray", "exec sleep 1001"),
            "/usr/bin/flatpak": os.path.join(self.dir, "no-flatpak"),
        }, "initial-interval=1s\ninterval=1h\nuser-interval=1h\n")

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



class UserLoopTests(ScriptCopyTestCase):
    """The user loop asks salix-update-manager --check-flatpak=user."""

    def start(self, check_status):
        self.env["CHECK_STATUS"] = str(check_status)
        self.start_loop({
            "/usr/libexec/salix-update-notifier-check-for-updates":
                self.stub("check", "exit 1"),
            "/usr/libexec/salix-update-notifier-tray-icon":
                self.stub("tray", 'echo tray >> "$STUB_LOG"; exec sleep 1001'),
            "/usr/bin/flatpak": self.stub("flatpak", """
case "$1" in
    list) echo org.example.App ;;
esac
exit 0"""),
            "/usr/bin/salix-update-manager": self.stub("manager", """
echo "manager $*" >> "$STUB_LOG"
[ "$1" = --check-flatpak=user ] && exit $CHECK_STATUS
exit 0"""),
        }, "initial-interval=1s\ninterval=1h\nuser-interval=1h\n")

    def test_no_user_flatpak_updates(self):
        self.start(1)
        self.wait_for_log("manager --check-flatpak=user")
        time.sleep(1)
        self.assertNotIn("tray", self.logged())

    def test_user_flatpak_updates(self):
        self.start(0)
        self.wait_for_log("tray")

    def test_errors_reading_the_updates_show_no_icon(self):
        self.start(2)
        self.wait_for_log("manager --check-flatpak=user")
        time.sleep(1)
        self.assertNotIn("tray", self.logged())


class CheckForUpdatesTests(ScriptCopyTestCase):
    """salix-update-notifier-check-for-updates, used by the system loop."""

    def run_check(self, slapt_get_updates, manager_status, flatpak=True):
        need = 'echo "Need to get 1.0kB/1.0kB of archives."' \
            if slapt_get_updates else "echo Done"
        script = self.copy_script(support.CHECK_SCRIPT, {
            "/usr/sbin/slapt-get": self.stub("slapt-get", need),
            "/usr/bin/flatpak": self.stub("flatpak", "exit 0") if flatpak
                else os.path.join(self.dir, "no-flatpak"),
            "/usr/bin/salix-update-manager": self.stub("manager",
                'echo "manager $*" >> "$STUB_LOG"; exit %d' % manager_status),
        })
        return subprocess.run([script], env=self.env, timeout=10).returncode

    def test_package_updates(self):
        self.assertEqual(self.run_check(True, 1), 0)
        # no need to look at flatpak then
        self.assertEqual(self.logged(), [])

    def test_system_flatpak_updates(self):
        self.assertEqual(self.run_check(False, 0), 0)
        self.assertEqual(self.logged(), ["manager --check-flatpak=system"])

    def test_nothing_to_update(self):
        self.assertEqual(self.run_check(False, 1), 1)

    def test_errors_reading_the_flatpak_updates(self):
        self.assertEqual(self.run_check(False, 2), 1)

    def test_without_flatpak(self):
        self.assertEqual(self.run_check(False, 0, flatpak=False), 1)
        self.assertEqual(self.logged(), [])


if __name__ == "__main__":
    unittest.main()
