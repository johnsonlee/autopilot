"""One opt-in Telegram poller per state root, independent of agent availability."""
from __future__ import annotations

import re
import shlex
from contextlib import contextmanager
from uuid import uuid4

from .lock import locked
from .rsi_review import read_record
from .storage import durable_json
from .tmux import ENDED, KEPT, TmuxSession, census

MARKER = "AUTOPILOT_TELEGRAM_SESSION"


class TelegramSession:
    def __init__(self, shared):
        self.shared = shared
        self.root = shared.root / "telegram"
        self.config = self.root / "config.json"
        self.enabled = self.root / "enabled.json"
        self.lock = self.root / "control.lock"
        self.run_lock = self.root / "run.lock"

    def session(self):
        key = read_record(self.enabled).get("key")
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            return ""
        return self.shared.session + "-telegram-" + key

    def status(self):
        name = self.session()
        state = census(self.shared.runner).state(name)[0] if name else "disabled"
        return dict(session=name, state=state)

    def start(self):
        if not self.config.is_file():
            raise ValueError("Set up Telegram first.")
        if not self.shared.runner.which("tmux"):
            raise RuntimeError("Telegram requires tmux.")
        with locked(self.lock):
            if not self.session():
                durable_json(self.enabled, {"key": uuid4().hex})
        self.shared.ensure(standby=False)
        self.ensure()
        return self.status()

    def ensure(self):
        """Restart only a confirmed dead pane. Never put bot credentials in tmux."""
        shared = self.shared
        if not self.enabled.exists():
            return
        with locked(self.lock):
            name = self.session()
            if not name or not self.config.is_file() or shared._held(self.run_lock):
                return
            state, reason = census(shared.runner).state(name)
            if state != ENDED:
                return
            if reason == KEPT:
                TmuxSession(shared.runner, name).kill()
            # An existing tmux server can have stale XDG roots or agent credentials.
            keys = ("HOME", "PATH", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                    "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
            env = [key + "=" + shared.env[key] for key in keys if key in shared.env]
            command = ["env", "-i", *env, MARKER + "=" + name, str(shared.launcher), "telegram", "run"]
            shared.runner.run(["tmux", "new-session", "-d", "-s", name, "-c", str(self.root),
                               "exec " + shlex.join(command)], check=True, timeout=5)

    def stop(self):
        if self.enabled.exists():
            with locked(self.lock):
                name = self.session()
                # Revoke the child before stopping it, including if tmux is unreachable.
                self.enabled.unlink(missing_ok=True)
                if name:
                    pane = TmuxSession(self.shared.runner, name)
                    pane.kill()
                    if pane.lingering():
                        raise RuntimeError("Cannot confirm Telegram stopped.")
        return self.status()

    @contextmanager
    def running(self):
        """Reject stale launches and keep concurrent pollers out of getUpdates."""
        name = self.shared.env.get(MARKER)
        if not name or name != self.session():
            raise PermissionError("Start Telegram in Console Settings.")
        with locked(self.run_lock, blocking=False):
            yield lambda: self.session() == name
