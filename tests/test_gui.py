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
        # 1 flatpak: download + install, plus the 2 tidying-up steps
        args = steps["_perform_updates_download_flatpaks"].call_args[0]
        self.assertEqual(args, (0, 4))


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


if __name__ == "__main__":
    unittest.main()
