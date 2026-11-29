"""
Stand-ins for the libflatpak objects, shared by the flatpak and GUI tests.
Nothing here talks to a real flatpak installation or the network.

A test that mixes in FakeFlatpak and calls set_up_fake_flatpak() describes
the installation through attributes: installed refs, the plan a transaction
comes up with, errors for given refs, the questions flatpak asks, and so on.
Every transaction created is kept in self.transactions.
"""

import gzip
import os
import tempfile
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


class FakeProgress:
    """Stands in for Flatpak.TransactionProgress."""

    def __init__(self):
        self.value = 0
        self.handlers = []

    def connect(self, signal, handler):
        assert signal == "changed", signal
        self.handlers.append(handler)

    def get_progress(self):
        return self.value

    def set(self, value):
        self.value = value
        for handler in self.handlers:
            handler(self)


class FakeTransaction:
    """
    Stands in for Flatpak.Transaction. run() emits the questions the test
    asked for, then "ready": like the real one, it fails with ABORTED when a
    "ready" handler returns False. An end-of-life handler that returns True
    drops that ref's operation from the plan, as libflatpak skips it. Then
    each operation runs: "new-operation", progress at each of the test's
    progress_steps (50 and 100 unless the test changes them), and either
    "operation-done" or, for refs in op_errors, "operation-error", which
    stops the run when it returns False.
    """

    def __init__(self, test, installation=None):
        self.test = test
        self.installation = installation
        self.handlers = {}
        self.added = []
        self.uninstalls = []
        self.rebases = []
        self.performed = []
        self.include_unused = False
        self.default_dependency_sources = False
        self.no_deploy = False
        self.no_pull = False
        self.ran = False
        self.plan = list(test.plan)
        self.returned = {}
        # set by the code instead of connecting, as on _FlatpakTransaction
        self.on_operation_done = None
        self.on_operation_error = None

    def connect(self, signal, handler):
        # _FlatpakTransaction explains why these two can't be connected
        assert signal not in ("operation-done", "operation-error"), signal
        assert signal not in self.handlers, "%s connected twice" % signal
        self.handlers[signal] = handler

    def set_include_unused_uninstall_ops(self, value):
        self.include_unused = value

    def add_default_dependency_sources(self):
        self.default_dependency_sources = True

    def set_no_deploy(self, value):
        self.no_deploy = value

    def set_no_pull(self, value):
        self.no_pull = value

    def add_update(self, ref, subpaths, commit):
        if ref in self.test.add_update_errors:
            raise self.test.add_update_errors[ref]
        self.added.append(ref)

    def add_uninstall(self, ref):
        self.uninstalls.append(ref)

    def add_rebase_and_uninstall(self, remote, ref, previous_ref, subpaths,
                                 previous_ids):
        if self.test.rebase_error is not None:
            raise self.test.rebase_error
        self.rebases.append((remote, ref, previous_ref, subpaths,
                             previous_ids))

    def is_empty(self):
        return not self.added and not self.uninstalls

    def get_operations(self):
        return list(self.plan)

    def run(self, cancellable):
        self.ran = True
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
        ready = self.handlers.get("ready")
        if ready is not None and not ready(self):
            raise flatpak_error(Flatpak.Error.ABORTED, "Aborted by user")
        for op in list(self.plan):
            progress = FakeProgress()
            if "new-operation" in self.handlers:
                self.handlers["new-operation"](self, op, progress)
            for value in self.test.progress_steps:
                progress.set(value)
            if op.ref in self.test.op_errors:
                error, details = self.test.op_errors[op.ref]
                if not self.on_operation_error(self, op, error, details):
                    raise flatpak_error(Flatpak.Error.ABORTED,
                                        "Aborted due to failure (%s)"
                                        % error.message)
                continue
            self.performed.append(op.ref)
            if self.on_operation_done is not None:
                self.on_operation_done(self, op, "0123abcd", 0)
        return True


    def get_installation(self):
        return self.installation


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

    def get_path(self):
        return mock.Mock(get_path=mock.Mock(return_value=self.test.path))

    def list_unused_refs(self, arch, cancellable):
        return list(self.test.unused)

    def get_remote_by_name(self, name, cancellable):
        if name not in self.test.remotes:
            raise flatpak_error(Flatpak.Error.REMOTE_NOT_FOUND,
                                "Remote '%s' not found" % name)
        return FakeRemote(self.test.remotes[name])


class FakeFlatpak:
    """Mixin for unittest.TestCase classes."""

    def set_up_fake_flatpak(self):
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
        self.unused = []
        self.plan = []
        self.add_update_errors = {}
        self.op_errors = {}
        self.run_error = None
        self.rebase_error = None
        self.end_of_life = []
        self.choose_remote = []
        self.new_remote = []
        self.transactions = []
        self.path = "/var/lib/flatpak"
        # what each operation's progress reports, in order
        self.progress_steps = [50, 100]

        def new_transaction(installation, cancellable):
            transaction = FakeTransaction(self, installation)
            self.transactions.append(transaction)
            return transaction

        for patcher in (
            mock.patch.object(m, "_flatpak_installation",
                              return_value=FakeInstallation(self)),
            mock.patch.object(m, "_flatpak_transaction_new",
                              side_effect=lambda installation:
                                  new_transaction(installation, None)),
            # running a transaction sets XDG_DATA_DIRS
            mock.patch.dict(os.environ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @property
    def transaction(self):
        [transaction] = self.transactions
        return transaction
