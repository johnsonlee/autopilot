"""Supervisor-wide reviewer. No task, worker slot or inbox credential."""
from __future__ import annotations

import re
from uuid import uuid4

from .assistants import MARKER, Assistants, launch_helper
from .lock import locked
from .rsi_review import Review, read_record
from .storage import durable_json
from .tmux import ENDED, KEPT, TmuxSession, census


class RSI:
    def __init__(self, shared):
        self.shared = shared
        self.root = shared.root / "rsi"
        self.config = self.root / "session.json"
        self.disabled = self.root / "disabled"
        self.lock = self.root / "control.lock"
        self.review = Review(shared)

    def session(self):
        # A stored value can only name this supervisor's dedicated pane.
        key = read_record(self.config).get("key", "")
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            return ""
        return self.shared.session + "-rsi-" + key

    def event(self):
        return self.review.event() if self.config.exists() else None

    def progress(self, live):
        """Share the console's census without waking the reviewer or opening an inbox."""
        name = self.session()
        state = live.state(name)[0] if name else ("unknown" if self.config.exists() else "disabled")
        info = self.review.progress()
        if state == "disabled":
            info["phase"] = "disabled"
        elif self.shared.paused.exists():
            info["phase"] = "paused"
        elif state != "running":
            info["phase"] = "offline" if state == ENDED else "unknown"
        return dict(info, state=state, agent=self.shared.agent)

    def ensure(self):
        with locked(self.lock):
            shared = self.shared
            if shared.paused.exists() or self.disabled.exists():
                return
            if not self.config.exists():
                durable_json(self.config, {"key": uuid4().hex})
            name = self.session()
            if not name:
                return
            state, reason = census(shared.runner).state(name)
            if state == ENDED and shared.runner.which(shared.agent):
                if reason == KEPT:
                    TmuxSession(shared.runner, name).kill()
                launch_helper(shared, self.root, name, shared.agent, "rsi", "run")

    def suspend(self, *, disable=False):
        with locked(self.lock):
            name = self.session()
            if name:
                pane = TmuxSession(self.shared.runner, name)
                pane.kill()
                if pane.lingering():
                    raise RuntimeError("cannot confirm RSI stopped")
            if disable:
                self.disabled.touch(mode=0o600)
                self.config.unlink(missing_ok=True)

    def run(self):
        shared = self.shared
        name = shared.env.get(MARKER)
        if not name or name != self.session():
            raise PermissionError("start the review session with supervisor rsi start")
        with locked(self.root / "run.lock", blocking=False):
            while not shared.paused.exists() and self.session() == name:
                self.review.step()
                shared.sleep(60)

    def command(self, operation):
        if operation == "run":
            self.run()
            return {}
        shared = self.shared
        Assistants(shared).authorize()
        if operation == "start":
            if not shared.runner.which(shared.agent):
                raise ValueError("configured supervisor CLI unavailable")
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with locked(self.lock):
                self.disabled.unlink(missing_ok=True)
                if not self.session():
                    durable_json(self.config, {"key": uuid4().hex})
            if not shared.paused.exists():
                shared.ensure()
                self.ensure()
        elif operation == "stop":
            self.suspend(disable=True)
        name = self.session()
        state = census(shared.runner).state(name)[0] if name else "disabled"
        return dict(session=name, state=state, agent=shared.agent, paused=shared.paused.exists(),
                    pending=bool(self.event()))
