"""
Tests for the SalixUpdateManager window. They need a display, so run them
through xvfb-run (as "make check" does); without one they are skipped.
"""

import os
import tempfile
import unittest
from unittest import mock

import support

HAVE_DISPLAY = bool(os.environ.get("DISPLAY") or
                    os.environ.get("WAYLAND_DISPLAY"))

m = support.load_manager()
from gi.repository import GLib
from flatpak_fakes import FakeFlatpak, FakeOperation, FakeRef, flatpak_error
if m.Flatpak is not None:
    from gi.repository import Flatpak
    OP = Flatpak.TransactionOperationType

POPULATE_UPDATES_LIST = m.SalixUpdateManager._populate_updates_list


def slapt(name, new_dep=False):
    return {"name": name, "old_version": "(new)" if new_dep else "1.0",
            "new_version": "2.0", "new_dep": new_dep}


def flatpak(flatpak_id, action="u"):
    return {"flatpak_id": flatpak_id, "branch": "stable", "action": action,
            "name": flatpak_id.rsplit(".", 1)[-1],
            "old_version": "" if action == "i" else "1.0",
            "new_version": "(new)" if action == "i" else "2.0"}


@unittest.skipUnless(HAVE_DISPLAY, "needs a display (run under xvfb-run)")
class GuiTestCase(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Load the .ui from src/ rather than an installed copy, keep the real
        # config out of it, and do not go looking for real updates.
        cwd = os.getcwd()
        os.chdir(support.SRC_DIR)
        self.addCleanup(os.chdir, cwd)
        for patcher in (
            mock.patch.dict(os.environ, {"HOME": tmp.name}),
            mock.patch.object(m, "CONFIG_FILE_GLOBAL",
                              os.path.join(tmp.name, "none.conf")),
            mock.patch.object(m.SalixUpdateManager, "_populate_updates_list",
                              lambda self: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("PKEXEC_UID", None)
        self.app = m.SalixUpdateManager()
        self.addCleanup(self.destroy_window)

    def destroy_window(self):
        # The window's destroy handler is gtk_main_quit, and no main loop runs
        # in the tests.
        with mock.patch.object(m.Gtk, "main_quit"):
            self.app.window.destroy()

    def load_updates(self, slapt_upgrades, flatpak_upgrades):
        """
        Run the real update-reading code with the given results, in this
        thread instead of a worker one, then let the idle handler it queues
        fill in the window.
        """
        with mock.patch.object(m, "_get_slapt_get_upgrades",
                               return_value=slapt_upgrades), \
             mock.patch.object(m, "_get_flatpak_upgrades",
                               return_value=flatpak_upgrades), \
             mock.patch.object(m, "FLATPAK_BIN", support.AN_EXECUTABLE):
            POPULATE_UPDATES_LIST(self.app)
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def summary_lines(self, slapt_upgrades, flatpak_upgrades):
        self.load_updates(slapt_upgrades, flatpak_upgrades)
        return [l for l in self.app.label_update_summary.get_text().splitlines()
                if l]


class WindowTests(GuiTestCase):

    def test_ui_defines_every_widget_the_code_uses(self):
        for name in ("window", "list_box", "stack", "button_OK",
                     "label_upgrade", "progressbar_pulse", "label_pct",
                     "progressbar_pct", "img_package_type", "dialog_reading",
                     "progressbar_reading", "button_reading_cancel",
                     "label_update_summary", "label_question",
                     "dialog_no_updates", "button_no_updates_exit",
                     "dialog_error", "label_error", "button_error_exit",
                     "dialog_success", "button_success_OK"):
            with self.subTest(widget=name):
                self.assertIsNotNone(getattr(self.app, name))

    def test_no_updates(self):
        self.load_updates([], [])
        self.assertTrue(self.app.dialog_no_updates.get_visible())
        self.assertFalse(self.app.dialog_reading.get_visible())

    def test_list_rows(self):
        self.load_updates([slapt("gtk+3")],
                          [flatpak("org.gimp.GIMP"),
                           flatpak("org.gnome.Platform", "i")])
        rows = self.app.list_box.get_children()
        self.assertEqual(len(rows), 3)
        labels = []
        for row in rows:
            box = row.get_child()
            labels.append(box.get_children()[1].get_text())
        self.assertEqual(labels, [
            "gtk+3 1.0 -> 2.0",
            "GIMP (org.gimp.GIMP) 1.0 (stable) -> 2.0",
            "Platform (org.gnome.Platform) [stable] (new)",
        ])

    def test_removals_are_listed_last(self):
        self.load_updates([], [flatpak("org.kde.Platform", "r"),
                               flatpak("org.gimp.GIMP")])
        labels = [row.get_child().get_children()[1].get_text()
                  for row in self.app.list_box.get_children()]
        self.assertEqual(labels, [
            "GIMP (org.gimp.GIMP) 1.0 (stable) -> 2.0",
            "Platform (org.kde.Platform) [stable] (to be removed)",
        ])


class PerformUpdatesTests(GuiTestCase):
    """Which steps a run goes through, with the steps themselves mocked."""

    def run_updates(self, flatpak_upgrades):
        self.load_updates([], flatpak_upgrades)
        steps = {}
        for name in ("_perform_updates_download_flatpaks",
                     "_perform_updates_install_flatpaks",
                     "_perform_updates_remove_unused_flatpaks",
                     "_perform_updates_update_rest_of_flatpaks"):
            steps[name] = mock.Mock(return_value=True)
            setattr(self.app, name, steps[name])
        with mock.patch.object(m, "FLATPAK_BIN", support.AN_EXECUTABLE), \
             mock.patch.object(m.os, "geteuid", return_value=1000):
            self.app._perform_updates()
        return steps

    def test_only_removals_still_run_flatpak(self):
        steps = self.run_updates([flatpak("org.kde.Platform", "r")])
        steps["_perform_updates_install_flatpaks"].assert_called_once()

    def test_removals_are_not_counted_as_steps(self):
        steps = self.run_updates([flatpak("org.a.A"), flatpak("org.b.B", "r")])
        # 1 flatpak: download + install, plus the 2 tidying-up steps; the
        # download moves the bar from step 0 to step 1 of 4
        args = steps["_perform_updates_download_flatpaks"].call_args[0]
        self.assertEqual(args, (0, 1, 4))


class SummaryTests(GuiTestCase):

    def test_one_package(self):
        self.assertEqual(self.summary_lines([slapt("a")], []),
                         ["1 package will be updated."])

    def test_several_packages(self):
        self.assertEqual(self.summary_lines([slapt("a"), slapt("b")], []),
                         ["2 packages will be updated."])

    def test_packages_and_new_dependencies(self):
        self.assertEqual(
            self.summary_lines([slapt("a"), slapt("b"), slapt("c"),
                                slapt("d", True), slapt("e", True)], []),
            ["3 packages will be updated.",
             "2 new packages will be installed as dependencies."])

    def test_one_package_and_one_new_dependency(self):
        self.assertEqual(
            self.summary_lines([slapt("a"), slapt("b", True)], []),
            ["1 package will be updated.",
             "1 new package will be installed as a dependency."])

    def test_only_a_new_dependency(self):
        self.assertEqual(self.summary_lines([slapt("a", True)], []),
                         ["1 new package will be installed as a dependency."])

    def test_no_blank_lines(self):
        self.load_updates([slapt("a")], [flatpak("org.c.C", "i")])
        self.assertEqual(self.app.label_update_summary.get_text(),
                         "1 package will be updated.\n"
                         "1 new flatpak runtime will be installed as a "
                         "dependency.")

    def test_flatpaks(self):
        self.assertEqual(
            self.summary_lines([], [flatpak("org.a.A"), flatpak("org.b.B"),
                                    flatpak("org.c.C", "i")]),
            ["2 flatpaks will be updated.",
             "1 new flatpak runtime will be installed as a dependency."])

    def test_packages_and_flatpaks(self):
        self.assertEqual(
            self.summary_lines([slapt("a")], [flatpak("org.a.A")]),
            ["1 package will be updated.", "1 flatpak will be updated."])

    def test_removals(self):
        self.assertEqual(
            self.summary_lines([], [flatpak("org.a.A"), flatpak("org.b.B", "r"),
                                    flatpak("org.c.C", "r")]),
            ["1 flatpak will be updated.", "2 flatpaks will be removed."])

    def test_only_a_removal(self):
        self.assertEqual(self.summary_lines([], [flatpak("org.b.B", "r")]),
                         ["1 flatpak will be removed."])
        self.assertFalse(self.app.dialog_no_updates.get_visible())


class ErrorTests(GuiTestCase):

    def test_fatal_error_stops_the_run(self):
        self.app.updates_task_running = True
        self.app._show_error("boom")
        self.assertTrue(self.app.updates_failed)
        self.assertFalse(self.app.updates_task_running)
        self.assertTrue(self.app.dialog_error.get_visible())
        self.assertEqual(self.app.label_error.get_text(), "boom")

    def test_non_fatal_error_does_not_fail_the_run(self):
        # Used for the flatpak tidying-up steps at the end of a run.
        self.app.updates_task_running = True
        self.app._show_error("tidying up failed", fatal=False)
        self.assertFalse(self.app.updates_failed)
        self.assertTrue(self.app.updates_task_running)
        self.assertTrue(self.app.dialog_error.get_visible())

    def test_closing_the_window_mid_update_only_hides_it(self):
        self.app.window.show()
        self.app.updates_task_running = True
        self.assertTrue(self.app.on_window_delete_event(self.app.window, None))
        self.assertFalse(self.app.window.get_visible())
        self.app.updates_task_running = False
        self.assertFalse(self.app.on_window_delete_event(self.app.window, None))



class FlatpakStepTests(FakeFlatpak, GuiTestCase):
    """The flatpak steps of a run, against the libflatpak stand-ins."""

    gimp = "app/org.gimp.GIMP/x86_64/stable"
    kde = "runtime/org.kde.Platform/x86_64/6.10"
    old_kde = "runtime/org.kde.Platform/x86_64/6.8"

    def setUp(self):
        super().setUp()
        self.set_up_fake_flatpak()
        self.plan = [FakeOperation(self.gimp, OP.UPDATE),
                     FakeOperation(self.kde, OP.UPDATE)]

    def drain(self):
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def test_download(self):
        self.assertTrue(self.app._perform_updates_download_flatpaks(0, 2, 4))
        self.drain()
        self.assertTrue(self.transaction.no_deploy)
        self.assertFalse(self.transaction.no_pull)
        self.assertEqual(self.app.label_upgrade.get_text(),
                         "Downloading org.kde.Platform")
        # the download's share of the bar is steps 0 to 2 of 4
        self.assertAlmostEqual(self.app.progressbar_pct.get_fraction(), 0.5)

    def test_install(self):
        self.plan.append(FakeOperation(self.old_kde, OP.UNINSTALL))
        self.assertTrue(self.app._perform_updates_install_flatpaks(2, 4, 6))
        self.drain()
        self.assertTrue(self.transaction.no_pull)
        self.assertFalse(self.transaction.no_deploy)
        self.assertEqual(self.app.label_upgrade.get_text(),
                         "Removing unused flatpaks")
        self.assertAlmostEqual(self.app.progressbar_pct.get_fraction(), 4 / 6)

    def test_failure_stops_the_run(self):
        self.op_errors[self.gimp] = (
            flatpak_error(Flatpak.Error.OUT_OF_SPACE, "No space left"), 0)
        self.assertFalse(self.app._perform_updates_download_flatpaks(0, 2, 4))
        self.drain()
        self.assertTrue(self.app.updates_failed)
        self.assertTrue(self.app.dialog_error.get_visible())
        text = self.app.label_error.get_text()
        self.assertTrue(text.startswith("Flatpak download failed."), text)
        self.assertTrue(text.endswith("\n\norg.gimp.GIMP: No space left"), text)

    def test_remove_unused(self):
        self.unused = [FakeRef(self.old_kde)]
        self.plan = [FakeOperation(self.old_kde, OP.UNINSTALL)]
        self.app._perform_updates_remove_unused_flatpaks(4, 6)
        self.drain()
        self.assertEqual(self.transaction.uninstalls, [self.old_kde])
        self.assertEqual(self.transaction.performed, [self.old_kde])
        self.assertFalse(self.app.dialog_error.get_visible())

    def test_nothing_unused(self):
        self.app._perform_updates_remove_unused_flatpaks(4, 6)
        self.assertEqual(self.transactions, [])

    def test_remove_unused_failure_does_not_fail_the_run(self):
        self.unused = [FakeRef(self.old_kde)]
        self.plan = [FakeOperation(self.old_kde, OP.UNINSTALL)]
        self.op_errors[self.old_kde] = (
            flatpak_error(Flatpak.Error.RUNTIME_USED, "Runtime in use"), 0)
        self.app._perform_updates_remove_unused_flatpaks(4, 6)
        self.drain()
        self.assertFalse(self.app.updates_failed)
        self.assertIn("org.kde.Platform: Runtime in use",
                      self.app.label_error.get_text())

    def test_update_rest(self):
        self.app._perform_updates_update_rest_of_flatpaks(5, 6)
        self.drain()
        self.assertFalse(self.transaction.no_pull)
        self.assertFalse(self.transaction.no_deploy)
        self.assertEqual(self.transaction.performed, [self.gimp, self.kde])

    def test_update_rest_failure_does_not_fail_the_run(self):
        self.run_error = flatpak_error(Flatpak.Error.REMOTE_NOT_FOUND,
                                       "Remote 'flathub' not found")
        self.app._perform_updates_update_rest_of_flatpaks(5, 6)
        self.drain()
        self.assertFalse(self.app.updates_failed)
        self.assertIn("Finalizing flatpak updates failed.",
                      self.app.label_error.get_text())


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(m.cairo is None, "needs pycairo")
class TraySpinTests(GuiTestCase):
    """The tray icon turns round while a run is going."""

    # A themed icon GTK always has, since the real one is only there once
    # installed.
    ICON = "image-missing"

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(m, "TRAY_ICON", self.ICON)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app._tray_show()
        self.addCleanup(self.quit)
        # There is no tray under xvfb, so the icon never gets a size of its
        # own.
        self.app.tray_icon.get_size = lambda: 22
        self.app.tray_icon.set_from_pixbuf = mock.Mock()

    def quit(self):
        # _quit ends in gtk_main_quit, and no main loop runs in the tests.
        with mock.patch.object(m.Gtk, "main_quit"):
            self.app._quit()

    def test_frames_are_turned_copies_at_the_tray_size(self):
        frames = m._rotated_frames(self.ICON, 22, 4)
        self.assertEqual(len(frames), 4)
        for frame in frames:
            self.assertEqual((frame.get_width(), frame.get_height()),
                             (22, 22))
        self.assertNotEqual(frames[0].get_pixels(), frames[1].get_pixels())

    def test_spins_from_the_start_of_the_run(self):
        self.assertIsNotNone(self.app.tray_spin_id)
        self.assertTrue(self.app._tray_spin_step())
        self.assertTrue(self.app._tray_spin_step())
        self.assertEqual(self.app.tray_icon.set_from_pixbuf.call_count, 2)
        self.assertEqual(self.app.tray_spin_index, 2)

    def test_waits_for_the_tray_to_size_the_icon(self):
        self.app.tray_icon.get_size = lambda: 0
        self.assertTrue(self.app._tray_spin_step())
        self.app.tray_icon.set_from_pixbuf.assert_not_called()

    def test_frames_follow_a_new_tray_size(self):
        self.app._tray_spin_step()
        self.app.tray_icon.get_size = lambda: 32
        self.app._tray_spin_step()
        self.assertEqual(self.app.tray_spin_frames[0].get_width(), 32)

    def test_missing_icon_stands_still(self):
        with mock.patch.object(m, "TRAY_ICON", "no-such-icon-anywhere"), \
             mock.patch.object(m.Gtk.IconTheme, "get_default") as theme:
            theme.return_value.load_icon.side_effect = GLib.Error("missing")
            self.assertFalse(self.app._tray_spin_step())
        self.assertIsNone(self.app.tray_spin_id)
        self.app.tray_icon.set_from_pixbuf.assert_not_called()

    def test_stops_when_the_run_finishes(self):
        self.app._on_updates_finished()
        self.assertIsNone(self.app.tray_spin_id)

    def test_stops_on_a_fatal_error(self):
        self.app._show_error("boom")
        self.assertIsNone(self.app.tray_spin_id)

    def test_keeps_spinning_through_a_non_fatal_error(self):
        self.app._show_error("tidying up failed", fatal=False)
        self.assertIsNotNone(self.app.tray_spin_id)

    def test_tray_spin_false_keeps_the_icon_still(self):
        self.app._tray_spin_stop()
        self.app.tray_spin_enabled = False
        self.app._tray_spin_start()
        self.assertIsNone(self.app.tray_spin_id)

    def test_keeps_spinning_when_the_window_comes_back(self):
        self.app._show_window()
        self.assertIsNotNone(self.app.tray_spin_id)
