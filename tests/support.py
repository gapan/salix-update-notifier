"""Shared helpers for the tests: loading salix-update-manager as a module."""

import importlib.machinery
import importlib.util
import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), "src")
FIXTURES_DIR = os.path.join(TESTS_DIR, "fixtures")
# Any executable file will do where the code only checks that flatpak exists.
AN_EXECUTABLE = sys.executable

# The script has no .py extension; keep the loader from leaving a
# __pycache__ directory behind in src/.
sys.dont_write_bytecode = True

# Untranslated strings, whatever the locale of the person running the tests.
os.environ["LC_ALL"] = "C.UTF-8"
os.environ["LANGUAGE"] = "C"

_module = None


def load_manager():
    """Import src/salix-update-manager once and return the module."""
    global _module
    if _module is None:
        path = os.path.join(SRC_DIR, "salix-update-manager")
        loader = importlib.machinery.SourceFileLoader("salix_update_manager", path)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        _module = importlib.util.module_from_spec(spec)
        loader.exec_module(_module)
    return _module


def fixture(name):
    return os.path.join(FIXTURES_DIR, name)


LOOP_SCRIPT = os.path.join(SRC_DIR, "salix-update-notifier-loop")
CHECK_SCRIPT = os.path.join(SRC_DIR, "salix-update-notifier-check-for-updates")


def shell_functions(path, *names):
    """
    Return the source of the named functions from a bash script, so tests can
    run them without running the script's top-level code.
    """
    import re
    with open(path) as f:
        text = f.read()
    functions = []
    for name in names:
        match = re.search(r"^%s\(\) \{\n.*?^\}\n" % re.escape(name), text,
                          re.MULTILINE | re.DOTALL)
        if match is None:
            raise LookupError("%s() not found in %s" % (name, path))
        functions.append(match.group(0))
    return "\n".join(functions)
