"""
Tests for listing flatpak updates through libflatpak. The installation and
the transaction are stand-ins, so nothing here talks to a real flatpak
installation or the network; the appstream data is a small file written for
each test.
"""

import gzip
import os
import tempfile
import unittest
from unittest import mock

import support

m = support.load_manager()

if m.Flatpak is not None:
    from gi.repository import Flatpak, GLib
    OP = Flatpak.TransactionOperationType

APPSTREAM = """<?xml version="1.0" encoding="UTF-8"?>
<components version="0.8" origin="flathub">
  <component type="desktop-application">
    <id>org.gimp.GIMP</id>
    <name xml:lang="ar">برنامج جنو لمعالجة الصور</name>
    <name>GNU Image Manipulation Program</name>
    <bundle type="flatpak">app/org.gimp.GIMP/x86_64/stable</bundle>
    <releases>
      <release version="3.0.6" timestamp="1700000000"/>
      <release version="3.0.8" timestamp="1760000000"/>
      <release version="3.0.7" timestamp="1730000000"/>
    </releases>
  </component>
  <component type="runtime">
    <id>org.kde.Platform</id>
    <name>KDE Application Platform</name>
    <bundle type="flatpak">runtime/org.kde.Platform/x86_64/6.10</bundle>
  </component>
  <component type="desktop-application">
    <id>org.example.NoBundle</id>
    <name>Not a flatpak</name>
  </component>
</components>
"""


def flatpak_error(code, message="error"):
    return GLib.Error.new_literal(Flatpak.error_quark(), message, code)


class FakeRef:
    """Stands in for Flatpak.InstalledRef."""

    def __init__(self, ref, version=""):
        self.ref = ref
        self.version = version

    def format_ref(self):
        return self.ref

    def get_appdata_version(self):
        return self.version


class FakeOperation:
    """Stands in for Flatpak.TransactionOperation."""

    def __init__(self, ref, kind, remote="flathub"):
        self.ref = ref
        self.kind = kind
        self.remote = remote

    def get_ref(self):
        return self.ref

    def get_operation_type(self):
        return self.kind

    def get_remote(self):
        return self.remote


class FakeTransaction:
    """
    Stands in for Flatpak.Transaction. run() emits the signals the test asked
    for, then "ready", and like the real one fails with ABORTED when the
    "ready" handler returns False. An end-of-life handler that returns True
    drops that ref's operation from the plan, as libflatpak skips it.
    """

    def __init__(self, test):
        self.test = test
        self.handlers = {}
        self.added = []
        self.rebases = []
        self.include_unused = False
        self.default_dependency_sources = False
        self.plan = list(test.plan)
        self.returned = {}

    def connect(self, signal, handler):
        self.handlers[signal] = handler

    def set_include_unused_uninstall_ops(self, value):
        self.include_unused = value

    def add_default_dependency_sources(self):
        self.default_dependency_sources = True

    def add_update(self, ref, subpaths, commit):
        if ref in self.test.add_update_errors:
            raise self.test.add_update_errors[ref]
        self.added.append(ref)

    def add_rebase_and_uninstall(self, remote, ref, previous_ref, subpaths,
                                 previous_ids):
        self.rebases.append((remote, ref, previous_ref, subpaths,
                             previous_ids))

    def get_operations(self):
        return list(self.plan)

    def run(self, cancellable):
        if self.test.run_error is not None:
            raise self.test.run_error
        for args in self.test.end_of_life:
            skip = self.handlers["end-of-lifed-with-rebase"](self, *args)
            self.returned.setdefault("end-of-lifed-with-rebase", []).append(skip)
            if skip:
                self.plan = [op for op in self.plan if op.ref != args[1]]
        for args in self.test.choose_remote:
            self.returned["choose-remote-for-ref"] = \
                self.handlers["choose-remote-for-ref"](self, *args)
        for args in self.test.new_remote:
            self.returned["add-new-remote"] = \
                self.handlers["add-new-remote"](self, *args)
        if not self.plan:
            return True
        if not self.handlers["ready"](self):
            raise flatpak_error(Flatpak.Error.ABORTED, "Aborted by user")
        return True


class FakeRemote:
    def __init__(self, directory):
        self.directory = directory

    def get_appstream_dir(self, arch):
        return mock.Mock(get_path=mock.Mock(return_value=self.directory))


class FakeInstallation:
    """Stands in for Flatpak.Installation."""

    def __init__(self, test):
        self.test = test

    def list_installed_refs(self, cancellable):
        return list(self.test.installed)

    def get_remote_by_name(self, name, cancellable):
        if name not in self.test.remotes:
            raise flatpak_error(Flatpak.Error.REMOTE_NOT_FOUND,
                                "Remote '%s' not found" % name)
        return FakeRemote(self.test.remotes[name])


@unittest.skipIf(m.Flatpak is None, "needs the Flatpak-1.0 typelib")
class FlatpakTestCase(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        flathub = os.path.join(tmp.name, "flathub")
        os.makedirs(flathub)
        with gzip.open(os.path.join(flathub, "appstream.xml.gz"), "wt",
                       encoding="utf-8") as f:
            f.write(APPSTREAM)
        empty = os.path.join(tmp.name, "empty")
        os.makedirs(empty)
        self.remotes = {"flathub": flathub, "empty": empty}

        self.installed = [
            FakeRef("app/org.gimp.GIMP/x86_64/stable", "3.0.7"),
            FakeRef("runtime/org.kde.Platform/x86_64/6.10"),
            FakeRef("runtime/org.kde.Platform/x86_64/6.8"),
        ]
        self.plan = []
        self.add_update_errors = {}
        self.run_error = None
        self.end_of_life = []
        self.choose_remote = []
        self.new_remote = []
        self.transactions = []

        def new_transaction(installation, cancellable):
            transaction = FakeTransaction(self)
            self.transactions.append(transaction)
            return transaction

        for patcher in (
            mock.patch.object(m, "_flatpak_installation",
                              return_value=FakeInstallation(self)),
            mock.patch.object(m.Flatpak.Transaction, "new_for_installation",
                              side_effect=new_transaction),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def upgrades(self):
        return {(u["flatpak_id"], u["branch"]): u
                for u in m._get_flatpak_upgrades()}

    @property
    def transaction(self):
        [transaction] = self.transactions
        return transaction


class TransactionTests(FlatpakTestCase):

    def test_set_up_like_flatpak_update(self):
        m._get_flatpak_upgrades()
        self.assertEqual(self.transaction.added,
                         [ref.ref for ref in self.installed])
        self.assertTrue(self.transaction.include_unused)
        # Runtimes in the system installation count for user flatpaks too,
        # or they would be listed as new runtimes that "flatpak update
        # --user" never installs.
        self.assertTrue(self.transaction.default_dependency_sources)

    def test_nothing_to_update(self):
        self.assertEqual(m._get_flatpak_upgrades(), [])

    def test_keeps_the_order_of_the_plan(self):
        self.plan = [
            FakeOperation("runtime/org.kde.Platform/x86_64/6.10", OP.UPDATE),
            FakeOperation("app/org.gimp.GIMP/x86_64/stable", OP.UPDATE),
        ]
        self.assertEqual([u["flatpak_id"] for u in m._get_flatpak_upgrades()],
                         ["org.kde.Platform", "org.gimp.GIMP"])

    def test_refs_whose_remote_is_gone_are_skipped(self):
        gone = "runtime/org.kde.Platform/x86_64/6.8"
        self.add_update_errors[gone] = flatpak_error(
            Flatpak.Error.REMOTE_NOT_FOUND)
        self.plan = [FakeOperation("app/org.gimp.GIMP/x86_64/stable",
                                   OP.UPDATE)]
        self.assertEqual(len(m._get_flatpak_upgrades()), 1)
        self.assertNotIn(gone, self.transaction.added)

    def test_other_errors_adding_refs_are_raised(self):
        self.add_update_errors["app/org.gimp.GIMP/x86_64/stable"] = \
            flatpak_error(Flatpak.Error.INVALID_REF)
        with self.assertRaises(GLib.Error):
            m._get_flatpak_upgrades()

    def test_errors_other_than_the_abort_are_raised(self):
        self.run_error = flatpak_error(Flatpak.Error.OUT_OF_SPACE,
                                       "Not enough disk space")
        with self.assertRaises(GLib.Error):
            m._get_flatpak_upgrades()


class EntryTests(FlatpakTestCase):

    def test_update(self):
        self.plan = [FakeOperation("app/org.gimp.GIMP/x86_64/stable",
                                   OP.UPDATE)]
        self.assertEqual(self.upgrades()[("org.gimp.GIMP", "stable")], {
            "flatpak_id": "org.gimp.GIMP", "branch": "stable", "action": "u",
            "name": "GNU Image Manipulation Program",
            "old_version": "3.0.7", "new_version": "3.0.8"})

    def test_new_runtime(self):
        self.plan = [FakeOperation("runtime/org.gnome.Platform/x86_64/51",
                                   OP.INSTALL)]
        self.assertEqual(self.upgrades()[("org.gnome.Platform", "51")], {
            "flatpak_id": "org.gnome.Platform", "branch": "51", "action": "i",
            "name": "gnome platform", "old_version": "",
            "new_version": "(new)"})

    def test_removal(self):
        self.plan = [FakeOperation("runtime/org.kde.Platform/x86_64/6.8",
                                   OP.UNINSTALL)]
        self.assertEqual(self.upgrades()[("org.kde.Platform", "6.8")], {
            "flatpak_id": "org.kde.Platform", "branch": "6.8", "action": "r",
            "name": "kde platform", "old_version": "", "new_version": ""})

    def test_appstream_entry_without_releases(self):
        self.plan = [FakeOperation("runtime/org.kde.Platform/x86_64/6.10",
                                   OP.UPDATE)]
        entry = self.upgrades()[("org.kde.Platform", "6.10")]
        self.assertEqual((entry["name"], entry["new_version"]),
                         ("KDE Application Platform", ""))

    def test_remote_without_appstream_data(self):
        self.plan = [FakeOperation("app/org.gimp.GIMP/x86_64/stable",
                                   OP.UPDATE, remote="empty")]
        entry = self.upgrades()[("org.gimp.GIMP", "stable")]
        self.assertEqual((entry["name"], entry["new_version"]), ("GIMP", ""))

    def test_unknown_remote(self):
        self.plan = [FakeOperation("app/org.gimp.GIMP/x86_64/stable",
                                   OP.UPDATE, remote="nowhere")]
        entry = self.upgrades()[("org.gimp.GIMP", "stable")]
        self.assertEqual((entry["name"], entry["new_version"]), ("GIMP", ""))


class QuestionTests(FlatpakTestCase):
    """The answers flatpak update -y would give, and declining new remotes."""

    old = "app/org.example.Old/x86_64/stable"

    def setUp(self):
        super().setUp()
        self.plan = [FakeOperation(self.old, OP.UPDATE)]

    def test_end_of_life_with_a_replacement(self):
        self.end_of_life = [("flathub", self.old, "use New",
                             "app/org.example.New/x86_64/stable", ["Old"])]
        self.assertEqual(m._get_flatpak_upgrades(), [])
        self.assertEqual(self.transaction.returned["end-of-lifed-with-rebase"],
                         [True])
        self.assertEqual(self.transaction.rebases, [
            ("flathub", "app/org.example.New/x86_64/stable", self.old, None,
             ["Old"])])

    def test_end_of_life_without_a_replacement_keeps_the_update(self):
        self.end_of_life = [("flathub", self.old, "no longer maintained",
                             None, [])]
        self.assertEqual(len(m._get_flatpak_upgrades()), 1)
        self.assertEqual(self.transaction.returned["end-of-lifed-with-rebase"],
                         [False])
        self.assertEqual(self.transaction.rebases, [])

    def test_runtime_on_several_remotes_takes_the_first(self):
        self.choose_remote = [(self.old, "runtime/org.example.Platform/x86_64/1",
                               ["flathub", "example"])]
        m._get_flatpak_upgrades()
        self.assertEqual(self.transaction.returned["choose-remote-for-ref"], 0)

    def test_new_remotes_are_not_added(self):
        self.new_remote = [(0, self.old, "example",
                            "https://example.org/repo")]
        m._get_flatpak_upgrades()
        self.assertFalse(self.transaction.returned["add-new-remote"])


@unittest.skipIf(m.Flatpak is None, "needs the Flatpak-1.0 typelib")
class InstallationTests(unittest.TestCase):

    def test_system_or_user(self):
        for option, method in (("--system", "new_system"),
                               ("--user", "new_user")):
            with self.subTest(option), \
                 mock.patch.object(m, "FLATPAK_INSTALLATION", option), \
                 mock.patch.object(m.Flatpak.Installation, method,
                                   return_value="installation") as new:
                self.assertEqual(m._flatpak_installation(), "installation")
            new.assert_called_once_with(None)


class ReadableIdTests(unittest.TestCase):

    def test_readable_ids(self):
        for flatpak_id, expected in (
            ("org.kde.Platform.Locale", "kde platform translations"),
            ("org.kde.Platform", "kde platform"),
            ("org.gnome.Sdk.Debug", "gnome development platform debug symbols"),
            ("org.freedesktop.Platform.GL.default", "default"),
            ("io.github.ungoogled_software.ungoogled_chromium.Locale",
             "ungoogled_chromium translations"),
            ("org.gimp.GIMP", "GIMP"),
        ):
            with self.subTest(flatpak_id):
                self.assertEqual(m._flatpak_readable_id(flatpak_id), expected)


class MissingLibraryTests(unittest.TestCase):

    def test_without_libflatpak(self):
        with mock.patch.object(m, "Flatpak", None), \
             self.assertRaisesRegex(RuntimeError, "libflatpak"):
            m._get_flatpak_upgrades()


if __name__ == "__main__":
    unittest.main()
