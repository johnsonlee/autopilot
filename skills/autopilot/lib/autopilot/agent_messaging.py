"""Configure the built-in stdio server for each supported CLI."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .messaging import INNER, Messaging
from .runner import Runner
from .storage import durable_json, durable_write, lease, read_regular

NAME = "autopilot_messaging"
TOKEN = "AUTOPILOT_MESSAGE_TOKEN"
STATE = "XDG_STATE_HOME"
AGENTS = ("codex", "claude", "devin")
ALLOW = "mcp__autopilot_messaging__*"
WAKE = "Autopilot inbox has new messages. Read them with the autopilot_messaging inbox tool."
WORKER_GUIDANCE = (
    "Use the autopilot_messaging MCP server for communication with your supervisor. "
    "Call inbox at startup, before choosing or changing your next action, and between tool steps. "
    "Handle urgent and high priority messages before lower priorities. When waiting for other work, "
    "long-poll inbox. Use send to report progress, questions, blockers and outcomes to the supervisor. "
    "Use task and todo to keep your work plan current. "
    "Under shared supervision call progress before a long job with task-relative outputs "
    "(result file, directory of results or verified ID log). Report a wait reason and seconds "
    "only when blocked, then wait=none on resumption. Apply the latest capacity instruction "
    "at a safe boundary and reply with actual concurrency or the blocker. "
    "Under shared supervision, assistant provides two read-only slots by default. "
    "Use list, submit independent checks, and read status when the supervisor notifies you. "
    "Use request with a total count and reason if you need more slots."
)
SUPERVISOR_GUIDANCE = (
    "Check autopilot_messaging inbox before work and whenever supervisor inbox reports messages. "
    "Read urgent messages first and change task plans when warranted. Use task for context, todo "
    "for planning and send for worker guidance. Reply to user messages in their task conversation. "
    "Users see only their conversation with you. For proactive updates, use "
    "autopilot_messaging send with task set to the current task ID and receiver=user. "
    "Send concise progress updates without being asked at meaningful milestones, blockers, "
    "plan changes and verification results. Send the final result before closing the task. "
    "During long active work, send a brief status every five minutes even without "
    "a new event. Count from the last user update. Say what is running and what you will check "
    "next. Check task history to avoid "
    "duplicate updates on repeated polls or resume. Keep monitoring the inbox while idle without "
    "sending status messages."
)


LOCAL_FILES = (".devin/mcp_config.local.json", ".devin/config.local.json")


def devin_project(cwd, runner):
    found = runner.run(["git", "rev-parse", "--path-format=absolute", "--show-toplevel",
                        "--git-path", "info/exclude"], cwd=str(cwd), timeout=5)
    lines = found.out.splitlines()
    if not found.ok or len(lines) != 2:
        return Path(cwd).resolve(), None
    project, exclude = (Path(value).resolve() for value in lines)
    tracked = runner.run(["git", "ls-files", "--", *LOCAL_FILES], cwd=str(project), check=True)
    if tracked.out.strip():
        raise ValueError("tracked Devin local configuration cannot be changed for messaging")
    return project, exclude


def exclude_local_files(path):
    try:
        contents = read_regular(path)
    except FileNotFoundError:
        contents = b""
    patterns = [("/" + filename).encode() for filename in LOCAL_FILES]
    missing = [line for line in patterns if line not in contents.splitlines()]
    if missing:
        durable_write(path, contents.rstrip(b"\n") + b"\n" + b"\n".join(missing) + b"\n")


def configure(command, cwd, launcher, home, runner=None):
    agent = Path(command[0]).name
    args = ["messaging", "mcp"]
    state = str(home.root.resolve().parent)
    if agent == "codex":
        prefix = f"mcp_servers.{NAME}"
        settings = {"command": str(launcher), "args": args, "env_vars": [TOKEN],
                    f"env.{STATE}": state, "default_tools_approval_mode": "approve", "required": True}
        # JSON string and list syntax is also valid TOML. TOML booleans use the same spelling.
        overrides = [part for key, value in settings.items()
                     for part in ("-c", f"{prefix}.{key}={json.dumps(value)}")]
        return [command[0], *overrides, *command[1:]]
    if agent == "claude":
        config = {"mcpServers": {NAME: {"command": str(launcher), "args": args,
                   "env": {TOKEN: "${" + TOKEN + "}", STATE: state}}}}
        return [command[0], "--mcp-config", json.dumps(config), "--allowedTools", ALLOW, *command[1:]]
    if agent == "devin":
        project, exclude = devin_project(cwd, runner or Runner())
        root = project / ".devin"
        root.mkdir(exist_ok=True)
        path = root / "mcp_config.local.json"
        entry = {"command": str(launcher), "args": args,
                 "env": {TOKEN: "${env:" + TOKEN + "}", STATE: "${env:" + STATE + "}"}}
        # The lock is a lease in autopilot's own state, named after the Git metadata the
        # worktrees of one clone share: a file inside that metadata would be foreign to
        # Git, and would keep the clone from ever being retired.
        with lease(home, "devin-messaging:" + str(exclude.parent if exclude else project),
                   exclusive=True):
            if exclude:
                exclude_local_files(exclude)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = {}
            servers = data.setdefault("mcpServers", {})
            if NAME in servers and servers[NAME] != entry:
                raise ValueError("the Devin project already defines autopilot_messaging")
            if NAME not in servers:
                servers[NAME] = entry
                durable_json(path, data)
            permission_file = root / "config.local.json"
            try:
                permissions = json.loads(permission_file.read_text(encoding="utf-8"))
            except FileNotFoundError:
                permissions = {}
            allow = permissions.setdefault("permissions", {}).setdefault("allow", [])
            if ALLOW not in allow:
                allow.append(ALLOW)
                durable_json(permission_file, permissions)
    return command


def run_worker(task, command, launcher, env):
    store = Messaging(task.home)
    store.save_task(task.data, import_only=True)
    token = store.issue(INNER, task.id)
    argv = configure(command, os.getcwd(), launcher, task.home)
    os.execvpe(argv[0], argv, dict(env, AUTOPILOT_MESSAGE_TOKEN=token,
                                   XDG_STATE_HOME=str(task.home.root.resolve().parent)))
