"""Run one console per state root and requested port, without probing unrelated HTTP servers."""
from __future__ import annotations

import os
import shlex
import webbrowser

from .agent_messaging import TOKEN
from .assistants import MARKER
from .runner import CommandError
from .shared_supervisor import ENVIRONMENT, SESSION_ENVIRONMENT

CHILD = "AUTOPILOT_CONSOLE_SESSION"
READY = "@autopilot_console"


def session_name(shared, port):
    return f"ap-console-{shared.session.removeprefix('ap-supervisor-')}-{port}"


def notifier(shared, port):
    """Only the detached child announces the port selected by a successful bind."""
    name = session_name(shared, port)
    if shared.env.pop(CHILD, None) != name:
        return None

    def ready(bound):
        shared.runner.run(["tmux", "set-option", "-p", "-t", "=" + name + ":", READY,
                           f"{os.getpid()}:{bound}"], check=True, timeout=2)

    return ready


def _wait(shared, name, port):
    # Match the announcement to the live foreground process. A retained dead pane,
    # a reused session name or another service on this port cannot prove readiness.
    query = ["tmux", "list-panes", "-t", "=" + name + ":", "-F",
             "#{session_name} #{pane_dead} #{pane_pid} #{@autopilot_console}"]
    deadline = shared.clock() + 8
    while shared.clock() < deadline:
        status = shared.runner.run(query, timeout=2)
        fields = status.out.split()
        if not status.ok or len(fields) < 3 or fields[:2] != [name, "0"]:
            raise RuntimeError(f"console exited before binding to port {port}. The port may already be in use.")
        if len(fields) == 4:
            pid, _, bound = fields[3].partition(":")
            if pid == fields[2] and bound.isdecimal() and 0 < int(bound) <= 65535 and port in (0, int(bound)):
                return int(bound)
            raise RuntimeError(f"console process or port mismatch in tmux session {name}")
        shared.sleep(0.1)
    raise RuntimeError(f"cannot confirm console readiness in tmux session {name}")


def detach(shared, port, launch_browser):
    if not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    if not shared.runner.which("tmux"):
        raise RuntimeError("tmux is required for background serving. Install it or use serve --foreground.")
    name = session_name(shared, port)
    env = shared.env
    options = [flag for key in ENVIRONMENT if key in env for flag in ("-e", key + "=" + env[key])]
    unset = [flag for key in (*SESSION_ENVIRONMENT, TOKEN, MARKER, *(k for k in ENVIRONMENT if k not in env))
             for flag in ("-u", key)]
    command = ["env", *unset, CHILD + "=" + name, str(shared.launcher), "serve", "--foreground", "--port", str(port)]
    started = shared.runner.run(["tmux", "new-session", "-d", "-s", name, "-c", str(shared.launcher.parent.parent),
                                 *options, "exec " + shlex.join(command)], timeout=5)
    if not started.ok and "duplicate session" not in started.err:
        raise CommandError(["tmux", "new-session"], started)
    bound = _wait(shared, name, port)
    url = f"http://127.0.0.1:{bound}/"
    if launch_browser:
        webbrowser.open(url)
    return name, url
