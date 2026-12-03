"""Against a real tmux server; skipped where tmux is not installed."""
import shutil
import sys
import time
import unittest
import uuid

from tests.support import Case

from autopilot.observe import MenuDriver, Observer
from autopilot.runner import Runner
from autopilot.tmux import TmuxSession, sessions

MENU = r"""
import sys, termios, tty
options, at = ["No, exit", "Yes, continue"], 0
tty.setcbreak(sys.stdin.fileno())
while True:
    sys.stdout.write("\033[2J\033[H" + "\n".join(("> " if i == at else "  ") + o for i, o in enumerate(options)) + "\n")
    sys.stdout.flush()
    key = sys.stdin.read(1)
    if key == "\x1b":
        at = (at + (1 if sys.stdin.read(2) == "[B" else -1)) % 2
    elif key in "\r\n":
        break
sys.stdout.write("\033[2J\033[Hchose: %s\n" % options[at])
sys.stdout.flush()
print("typed: " + sys.stdin.readline().strip())
print("pasted: " + sys.stdin.readline().strip())
sys.stdin.readline()
"""


@unittest.skipUnless(shutil.which("tmux"), "tmux is not installed")
class RealTmuxTest(Case):
    def wait_for(self, session, text):
        for _ in range(100):
            if text in session.capture():
                return
            time.sleep(0.1)
        self.fail("%r never appeared in:\n%s" % (text, session.capture()))

    def test_session_lifecycle_menu_and_input(self):
        runner = Runner()
        task_id = "it-" + uuid.uuid4().hex[:8]
        script = self.root / "menu.py"
        script.write_text(MENU)
        first = TmuxSession.open(runner, task_id, str(self.root), [sys.executable, str(script)])
        self.addCleanup(first.kill)
        second = TmuxSession.open(runner, task_id, str(self.root), ["sh", "-c", "exit 4"])
        self.addCleanup(second.kill)
        self.assertEqual((first.name, second.name), ("autopilot-" + task_id, "autopilot-%s-2" % task_id))
        self.assertTrue({first.name, second.name} <= set(sessions(runner)))

        self.wait_for(first, "Yes, continue")
        self.assertTrue(MenuDriver(first, time.sleep).choose("Yes, continue"))
        self.wait_for(first, "chose: Yes, continue")
        first.type("hello")
        first.keys("Enter")
        self.wait_for(first, "typed: hello")
        first.paste("multi word paste")
        first.keys("Enter")
        self.wait_for(first, "pasted: multi word paste")
        self.assertTrue(Observer(first).look().alive)

        for _ in range(50):
            if second.status().exit_code is not None:
                break
            time.sleep(0.1)
        self.assertEqual((second.status().alive, second.status().exit_code), (False, 4))
        first.kill()
        self.assertFalse(first.exists())
        # a killed session is gone, not alive: tmux 3.4 answers for it with exit status 0
        self.assertEqual((first.status().alive, Observer(first).look().detail), (False, "session gone"))
