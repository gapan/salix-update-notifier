import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import support

m = support.load_manager()


class FlatpakTestCase(unittest.TestCase):
    """Runs the flatpak functions against tests/fake-flatpak."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = os.path.join(tmp.name, "flatpak.log")
        for patcher in (
            mock.patch.object(m, "FLATPAK_BIN", support.FAKE_FLATPAK),
            mock.patch.object(m, "FLATPAK_INSTALLATION", "--system"),
            # so that a wrong answer to a prompt fails quickly
            mock.patch.object(m, "FLATPAK_LIST_TIMEOUT", 10),
            mock.patch.dict(os.environ, {
                "FAKE_FLATPAK_FIXTURES": support.FIXTURES_DIR,
                "FAKE_FLATPAK_LOG": self.log,
            }),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def logged(self):
        with open(self.log) as f:
            return f.read().splitlines()


class InstalledAndRemoteTests(FlatpakTestCase):

    def test_installed_flatpaks(self):
        installed = m._get_installed_flatpaks()
        self.assertEqual(installed[("org.gimp.GIMP", "stable")],
                         {"old_version": "3.0.8"})
        # flatpak leaves the version column out entirely when it is empty
        self.assertEqual(installed[("org.kde.Platform", "6.8")],
                         {"old_version": ""})
        self.assertEqual(len(installed), 8)
        self.assertEqual(self.logged(), [
            "args: list --system --all --columns=application,branch,version"])

    def test_remote_flatpaks(self):
        remote = m._get_remote_flatpaks()
        self.assertEqual(remote[("org.gimp.GIMP", "stable")], {
            "name": "GNU Image Manipulation Program",
            "new_version": "3.0.8"})
        self.assertEqual(remote[("org.gnome.Platform", "51")], {
            "name": "gnome platform", "new_version": ""})
        self.assertEqual(self.logged(), [
            "args: remote-ls --system --all "
            "--columns=application,name,version,branch"])


class FlatpakUpgradeTests(FlatpakTestCase):

    def test_answers_the_prompts_without_installing_anything(self):
        m._get_flatpak_upgrades()
        log = self.logged()
        self.assertEqual(log[0], "args: update --system")
        # yes to pulling in the missing runtime, no to actually proceeding
        self.assertEqual([l for l in log if l.startswith("answer:")],
                         ["answer: y", "answer: n"])

    def test_upgrades(self):
        upgrades = {(u["flatpak_id"], u["branch"]): u
                    for u in m._get_flatpak_upgrades()}
        self.assertEqual(len(upgrades), 7)
        self.assertEqual(upgrades[("org.gimp.GIMP", "stable")], {
            "flatpak_id": "org.gimp.GIMP", "branch": "stable", "action": "u",
            "name": "GNU Image Manipulation Program",
            "old_version": "3.0.8", "new_version": "3.0.8"})
        self.assertEqual(
            upgrades[("org.freedesktop.Platform.GL.default", "25.08")], {
                "flatpak_id": "org.freedesktop.Platform.GL.default",
                "branch": "25.08", "action": "u", "name": "Mesa",
                "old_version": "25.3.3", "new_version": "25.3.3"})

    def test_new_runtime(self):
        upgrades = {(u["flatpak_id"], u["branch"]): u
                    for u in m._get_flatpak_upgrades()}
        self.assertEqual(upgrades[("org.gnome.Platform", "51")], {
            "flatpak_id": "org.gnome.Platform", "branch": "51", "action": "i",
            "name": "gnome platform", "old_version": "",
            "new_version": "(new)"})

    def test_removals(self):
        upgrades = {(u["flatpak_id"], u["branch"]): u
                    for u in m._get_flatpak_upgrades()}
        self.assertEqual(upgrades[("org.kde.Platform", "6.8")], {
            "flatpak_id": "org.kde.Platform", "branch": "6.8", "action": "r",
            "name": "kde platform", "old_version": "", "new_version": ""})

    def test_refs_missing_from_the_remote(self):
        # An out-of-date remote listing must not stop the list being read.
        with mock.patch.object(m, "_get_remote_flatpaks", return_value={}):
            upgrades = {(u["flatpak_id"], u["branch"]): u
                        for u in m._get_flatpak_upgrades()}
        self.assertEqual(len(upgrades), 7)
        self.assertEqual(upgrades[("org.gimp.GIMP", "stable")], {
            "flatpak_id": "org.gimp.GIMP", "branch": "stable", "action": "u",
            "name": "org.gimp.GIMP", "old_version": "3.0.8",
            "new_version": ""})
        self.assertEqual(upgrades[("org.gnome.Platform", "51")]["new_version"],
                         "(new)")

    def test_removal_missing_from_the_remote(self):
        # End-of-life refs can disappear from the remote; that must not stop
        # the rest of the list from being read.
        upgrades = {(u["flatpak_id"], u["branch"]): u
                    for u in m._get_flatpak_upgrades()}
        self.assertEqual(upgrades[("org.kde.Platform.Locale", "6.8")]["name"],
                         "org.kde.Platform.Locale")



class FlatpakPromptTests(FlatpakTestCase):

    def use_update_fixture(self, name):
        patcher = mock.patch.dict(os.environ, {"FAKE_FLATPAK_UPDATE": name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_end_of_life_replacement(self):
        self.use_update_fixture("flatpak-update-eol-rebase.txt")
        remote = {("org.example.New", "stable"): {"name": "New",
                                                  "new_version": "2.0"}}
        with mock.patch.object(m, "_get_remote_flatpaks", return_value=remote):
            upgrades = m._get_flatpak_upgrades()
        self.assertEqual([(u["flatpak_id"], u["action"]) for u in upgrades],
                         [("org.example.New", "i"), ("org.example.Old", "r")])
        # yes to the replacement, no to proceeding
        self.assertEqual([l for l in self.logged() if l.startswith("answer:")],
                         ["answer: y", "answer: n"])

    def test_end_of_life_replacement_missing_from_the_remote(self):
        self.use_update_fixture("flatpak-update-eol-rebase.txt")
        upgrades = m._get_flatpak_upgrades()
        self.assertEqual([(u["name"], u["new_version"]) for u in upgrades],
                         [("org.example.New", "(new)"), ("org.example.Old", "")])

    def test_runtime_on_more_than_one_remote(self):
        self.use_update_fixture("flatpak-update-choose-remote.txt")
        upgrades = m._get_flatpak_upgrades()
        self.assertEqual([(u["flatpak_id"], u["action"]) for u in upgrades],
                         [("org.example.Platform", "i"),
                          ("org.example.App", "u")])
        # the first remote, as flatpak update -y would pick, then no
        self.assertEqual([l for l in self.logged() if l.startswith("answer:")],
                         ["answer: 1", "answer: n"])

    def test_unknown_question_gives_up_instead_of_hanging(self):
        self.use_update_fixture("flatpak-update-unknown-prompt.txt")
        start = time.monotonic()
        with mock.patch.object(m, "FLATPAK_LIST_TIMEOUT", 1), \
             self.assertRaises(RuntimeError) as raised:
            m._get_flatpak_upgrades()
        self.assertLess(time.monotonic() - start, 10)
        self.assertIn("This question is made up", str(raised.exception))
        # flatpak must not be left waiting for an answer
        left = subprocess.run(["pgrep", "-f", support.FAKE_FLATPAK + " update"],
                              capture_output=True, text=True).stdout
        self.assertEqual(left, "")


if __name__ == "__main__":
    unittest.main()
