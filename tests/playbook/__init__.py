"""Tests of the playbook's scripts: each script is loaded from where the skill ships it."""
import importlib.util
import io
import runpy
import sys
from unittest import mock

from tests.support import SKILL

SCRIPTS = SKILL / "playbook" / "scripts"

# What a shell would read as something else: every one must arrive as it is written here.
AWKWARD = ["two words", "it's \"quoted\"", "$HOME and $(id) and ${X}", "`id`", "NAME=value",
           "=lead", "a && b; c | d > e < f", "*", "~", "back\\slash", ""]


def load(name):
    """The script ``scripts/<name>.py`` as a module, without it being on the path."""
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS / (name + ".py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_as_command(name, argv):
    """Run the script as `python3 <script> <argv>` would, in this process: (status, stdout)."""
    out = io.StringIO()
    path = str(SCRIPTS / (name + ".py"))
    with mock.patch.object(sys, "argv", [path] + list(argv)), mock.patch.object(sys, "stdout", out):
        try:
            runpy.run_path(path, run_name="__main__")
        except SystemExit as stop:
            return stop.code, out.getvalue()
    raise AssertionError("%s did not exit" % name)
