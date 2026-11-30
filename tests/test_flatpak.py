"""
Tests for listing and applying flatpak updates through libflatpak, with the
stand-ins from flatpak_fakes.
"""

import gzip
import os
import tempfile
import unittest
import warnings
from unittest import mock

import support
from flatpak_fakes import FakeFlatpak, FakeOperation, FakeRef, flatpak_error

m = support.load_manager()

if m.Flatpak is not None:
    from gi.repository import Flatpak, Gio, GLib, GObject
    OP = Flatpak.TransactionOperationType


@unittest.skipIf(m.Flatpak is None, "needs the Flatpak-1.0 typelib")
class FlatpakTestCase(FakeFlatpak, unittest.TestCase):

    def setUp(self):
        self.set_up_fake_flatpak()

    def upgrades(self):
        return {(u["flatpak_id"], u["branch"]): u
                for u in m._get_flatpak_upgrades()}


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


class AppstreamTests(FlatpakTestCase):
    """Reading only the wanted components of the appstream data."""

    GIMP = "app/org.gimp.GIMP/x86_64/stable"
    KDE = "runtime/org.kde.Platform/x86_64/6.10"

    def appstream(self, refs):
        return m._get_flatpak_appstream(m._flatpak_installation(), "flathub",
                                        "x86_64", set(refs))

    def write_appstream(self, components):
        path = os.path.join(self.remotes["flathub"], "appstream.xml.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<components version="0.8" origin="flathub">'
                    + components + '</components>\n')

    def test_only_the_wanted_refs(self):
        self.assertEqual(self.appstream([self.KDE]), {
            self.KDE: ("KDE Application Platform", "")})

    def test_first_component(self):
        # its start tag comes right after the one of <components>
        self.assertEqual(self.appstream([self.GIMP]), {
            self.GIMP: ("GNU Image Manipulation Program", "3.0.8")})

    def test_ref_not_in_the_data(self):
        self.assertEqual(self.appstream(["app/org.example.None/x86_64/stable"]),
                         {})

    def test_bundle_attributes_and_whitespace(self):
        self.write_appstream(
            '<component type="desktop-application"><name>GIMP</name>'
            "<bundle runtime='org.gnome.Platform/x86_64/49' type='flatpak'>\n"
            '  ' + self.GIMP + '\n</bundle>'
            '<releases><release version="3.2"/></releases></component>')
        self.assertEqual(self.appstream([self.GIMP]),
                         {self.GIMP: ("GIMP", "3.2")})

    def test_bundles_that_are_not_flatpaks(self):
        self.write_appstream(
            '<component><name>GIMP</name>'
            '<bundle type="snap">' + self.GIMP + '</bundle></component>')
        self.assertEqual(self.appstream([self.GIMP]), {})

    def test_bundle_in_a_comment(self):
        self.write_appstream(
            '<component><name>Other</name>'
            '<!-- <bundle type="flatpak">' + self.GIMP + '</bundle> -->'
            '<bundle type="flatpak">app/org.example.Other/x86_64/stable'
            '</bundle></component>'
            '<component><name>GIMP</name>'
            '<bundle type="flatpak">' + self.GIMP + '</bundle></component>')
        self.assertEqual(self.appstream([self.GIMP]),
                         {self.GIMP: ("GIMP", "")})

    def test_the_last_component_of_a_ref_counts(self):
        # as when the whole file is parsed
        self.write_appstream(''.join(
            '<component><name>%s</name><bundle type="flatpak">%s</bundle>'
            '</component>' % (name, self.GIMP) for name in ("Old", "New")))
        self.assertEqual(self.appstream([self.GIMP]),
                         {self.GIMP: ("New", "")})

    def test_parse_errors_fall_back_to_the_whole_file(self):
        # the component's own end tag is in a CDATA section, so the piece cut
        # out ends there and is not well-formed
        self.write_appstream(
            '<component><name>GIMP</name>'
            '<bundle type="flatpak">' + self.GIMP + '</bundle>'
            '<description><![CDATA[</component>]]></description>'
            '<releases><release version="3.2"/></releases></component>')
        with mock.patch.object(m.ET, "iterparse",
                               wraps=m.ET.iterparse) as iterparse:
            self.assertEqual(self.appstream([self.GIMP]),
                             {self.GIMP: ("GIMP", "3.2")})
        iterparse.assert_called_once()

    def test_the_whole_file_is_not_parsed_normally(self):
        with mock.patch.object(m.ET, "iterparse") as iterparse:
            self.appstream([self.GIMP, self.KDE])
        iterparse.assert_not_called()

    def test_one_lookup_per_remote_and_arch(self):
        self.plan = [FakeOperation(self.GIMP, OP.UPDATE),
                     FakeOperation(self.KDE, OP.UPDATE),
                     FakeOperation("runtime/org.kde.Platform/x86_64/6.8",
                                   OP.UNINSTALL, remote="empty")]
        with mock.patch.object(m, "_get_flatpak_appstream",
                               wraps=m._get_flatpak_appstream) as appstream:
            m._get_flatpak_upgrades()
        self.assertEqual(sorted(c.args[1:] for c in appstream.call_args_list), [
            ("empty", "x86_64", {"runtime/org.kde.Platform/x86_64/6.8"}),
            ("flathub", "x86_64", {self.GIMP, self.KDE})])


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



class RunTests(FlatpakTestCase):
    """_run_flatpak_transaction, as "flatpak --noninteractive" runs."""

    gimp = "app/org.gimp.GIMP/x86_64/stable"
    kde = "runtime/org.kde.Platform/x86_64/6.10"

    def setUp(self):
        super().setUp()
        self.plan = [FakeOperation(self.gimp, OP.UPDATE),
                     FakeOperation(self.kde, OP.UPDATE)]

    def run_update(self):
        started, fractions = [], []
        transaction = m._new_flatpak_transaction(m._flatpak_installation(),
                                                 listing=False)
        result = m._run_flatpak_transaction(
            transaction, lambda op: started.append(op.get_ref()),
            fractions.append)
        return result, started, fractions

    def test_success(self):
        result, started, fractions = self.run_update()
        self.assertIsNone(result)
        self.assertEqual(started, [self.gimp, self.kde])
        self.assertEqual(self.transaction.performed, [self.gimp, self.kde])
        self.assertEqual(fractions, sorted(fractions))
        self.assertEqual(fractions[-1], 1)
        self.assertIn(0.5, fractions)

    def test_exports_added_to_data_dirs(self):
        # pkexec leaves XDG_DATA_DIRS unset; the triggers libflatpak runs
        # (update-mime-database) warn unless the exports are in it.
        os.environ.pop("XDG_DATA_DIRS", None)
        self.run_update()
        self.assertEqual(os.environ["XDG_DATA_DIRS"],
                         "/var/lib/flatpak/exports/share:"
                         "/usr/local/share:/usr/share")

    def test_exports_added_in_front_of_existing_data_dirs(self):
        os.environ["XDG_DATA_DIRS"] = "/usr/share"
        self.path = "/home/someone/.local/share/flatpak"
        self.run_update()
        self.assertEqual(os.environ["XDG_DATA_DIRS"],
                         "/home/someone/.local/share/flatpak/exports/share:"
                         "/usr/share")

    def test_exports_already_in_data_dirs_are_not_added_again(self):
        dirs = "/usr/share:/var/lib/flatpak/exports/share/"
        os.environ["XDG_DATA_DIRS"] = dirs
        self.run_update()
        self.assertEqual(os.environ["XDG_DATA_DIRS"], dirs)

    def test_progress_never_goes_back(self):
        # libflatpak's estimate can make an operation's percentage drop
        self.progress_steps = [40, 39, 40, 60, 55, 100]
        _, _, fractions = self.run_update()
        self.assertEqual(fractions, [0.2, 0.3, 0.5, 0.7, 0.8, 1])

    def test_skipped_operation_carries_on(self):
        self.op_errors[self.gimp] = (flatpak_error(Flatpak.Error.SKIPPED), 0)
        result, _, fractions = self.run_update()
        self.assertIsNone(result)
        self.assertEqual(self.transaction.performed, [self.kde])
        self.assertEqual(fractions[-1], 1)

    def test_non_fatal_error_carries_on(self):
        self.op_errors[self.gimp] = (
            flatpak_error(Flatpak.Error.NOT_INSTALLED, "not installed"),
            m.FLATPAK_ERROR_DETAILS_NON_FATAL)
        result, _, _ = self.run_update()
        self.assertIsNone(result)
        self.assertEqual(self.transaction.performed, [self.kde])

    def test_fatal_error_stops_the_run(self):
        self.op_errors[self.gimp] = (
            flatpak_error(Flatpak.Error.OUT_OF_SPACE, "No space left"), 0)
        result, _, _ = self.run_update()
        self.assertEqual(result, "org.gimp.GIMP: No space left")
        self.assertEqual(self.transaction.performed, [])

    def test_error_outside_any_operation(self):
        self.run_error = flatpak_error(Flatpak.Error.REMOTE_NOT_FOUND,
                                       "Remote 'flathub' not found")
        result, _, _ = self.run_update()
        self.assertEqual(result, "Remote 'flathub' not found")

    def test_failed_end_of_life_replacement_fails_the_run(self):
        old = "app/org.example.Old/x86_64/stable"
        self.plan = [FakeOperation(old, OP.UPDATE)]
        self.end_of_life = [("flathub", old, "use New",
                             "app/org.example.New/x86_64/stable", [])]
        self.rebase_error = flatpak_error(Flatpak.Error.REF_NOT_FOUND,
                                          "No such ref")
        result, _, _ = self.run_update()
        # the update of the old ref goes ahead, as flatpak does it
        self.assertEqual(self.transaction.performed, [old])
        self.assertEqual(result, "org.example.Old: No such ref")

    def test_empty_transaction_is_not_run(self):
        self.installed = []
        result, _, _ = self.run_update()
        self.assertIsNone(result)
        self.assertFalse(self.transaction.ran)

    def test_new_remotes_are_added_when_running(self):
        # unlike the listing: "flatpak update --noninteractive" adds them
        self.new_remote = [(0, self.gimp, "example",
                            "https://example.org/repo")]
        self.run_update()
        self.assertTrue(self.transaction.returned["add-new-remote"])

    def test_answers_the_same_questions_as_the_listing(self):
        self.choose_remote = [(self.gimp, "runtime/org.example.Platform/x86_64/1",
                               ["flathub", "example"])]
        self.run_update()
        self.assertEqual(self.transaction.returned["choose-remote-for-ref"], 0)
        self.assertTrue(self.transaction.include_unused)
        self.assertTrue(self.transaction.default_dependency_sources)


@unittest.skipIf(m.Flatpak is None, "needs the Flatpak-1.0 typelib")
class NonFatalFlagTests(unittest.TestCase):

    def test_python_name_of_the_non_fatal_flag(self):
        # If this fails, GObject introspection now names the flag properly
        # and FLATPAK_ERROR_DETAILS_NON_FATAL could use that name.
        self.assertEqual([n for n in dir(Flatpak.TransactionErrorDetails)
                          if n.isupper()], ["FATAL"])
        self.assertEqual(int(Flatpak.TransactionErrorDetails.FATAL),
                         m.FLATPAK_ERROR_DETAILS_NON_FATAL)


@unittest.skipIf(m.Flatpak is None, "needs the Flatpak-1.0 typelib")
class RealTransactionTests(unittest.TestCase):
    """_FlatpakTransaction on the real libflatpak, in an empty installation."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        installation = Flatpak.Installation.new_for_path(
                Gio.File.new_for_path(tmp.name), True, None)
        self.transaction = m._flatpak_transaction_new(installation)
        self.operation = GObject.new(Flatpak.TransactionOperation)
        self.error = flatpak_error(Flatpak.Error.OUT_OF_SPACE)
        self.seen = []

    def emit(self, *args):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = self.transaction.emit(*args)
        self.assertEqual([str(w.message) for w in caught], [])
        return result

    def test_is_a_transaction_for_the_installation(self):
        self.assertIsInstance(self.transaction, Flatpak.Transaction)
        self.assertTrue(self.transaction.is_empty())

    def test_operation_error_gets_the_details(self):
        # Connected from Python, details would always be 0, with a warning.
        self.transaction.on_operation_error = \
                lambda t, op, error, details: self.seen.append(details) or True
        self.assertTrue(self.emit("operation-error", self.operation,
                                  self.error,
                                  m.FLATPAK_ERROR_DETAILS_NON_FATAL))
        self.assertEqual(self.seen, [m.FLATPAK_ERROR_DETAILS_NON_FATAL])

    def test_operation_done_gets_the_result(self):
        self.transaction.on_operation_done = \
                lambda t, op, commit, result: self.seen.append((commit, result))
        self.emit("operation-done", self.operation, "0123abcd", 1)
        self.assertEqual(self.seen, [("0123abcd", 1)])

    def test_without_handlers_an_error_stops_the_run(self):
        self.assertFalse(self.emit("operation-error", self.operation,
                                   self.error, 0))


if __name__ == "__main__":
    unittest.main()
