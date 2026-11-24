"""Shared helpers for the tests: loading salix-update-manager as a module."""

import importlib.machinery
import importlib.util
import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), "src")
FIXTURES_DIR = os.path.join(TESTS_DIR, "fixtures")
FAKE_FLATPAK = os.path.join(TESTS_DIR, "fake-flatpak")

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
