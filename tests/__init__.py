"""The suite runs in a user home of its own.

``HOME`` and the four XDG variables point into a temporary directory before any
test is loaded, so nothing a test starts (the CLI in this process, a script, a
child process) can resolve a root of the real user's home.  Nothing else decides
a path: autopilot has one layout.  ``tests.test_layout.IsolationTest`` checks
that this holds.
"""
import atexit
import os
import shutil
import tempfile

REAL_HOME = os.path.expanduser("~")
USER = os.path.realpath(tempfile.mkdtemp(prefix="autopilot-tests-"))
atexit.register(shutil.rmtree, USER, True)
ISOLATED = {"HOME": os.path.join(USER, "home"),
            "XDG_DATA_HOME": os.path.join(USER, "xdg", "data"),
            "XDG_CONFIG_HOME": os.path.join(USER, "xdg", "config"),
            "XDG_STATE_HOME": os.path.join(USER, "xdg", "state"),
            "XDG_CACHE_HOME": os.path.join(USER, "xdg", "cache")}
os.environ.update(ISOLATED)
