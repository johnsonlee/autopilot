"""Configure the built-in stdio server for each supported CLI."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .messaging import INNER, Messaging
from .prompt import DECISION_POLICY
from .runner import Runner
from .storage import durable_json, durable_write, lease, read_regular

NAME = "autopilot_messaging"
TOKEN = "AUTOPILOT_MESSAGE_TOKEN"
STATE = "XDG_STATE_HOME"
AGENTS = ("codex", "claude", "devin")
ALLOW = "mcp__autopilot_messaging__*"
WAKE = "Autopilot inbox has new messages. Read them with the autopilot_messaging inbox tool."
TOPIC_GUIDANCE = (
    "Keep each decision, update and result on its topic. Reuse [topic:slug] or [topic:owner/repo#123] "
    "in messages and todos, including replies. Repeat tags for multiple topics. Do not infer missing links."
)
WORKER_GUIDANCE = (
    "Use the autopilot_messaging MCP server for communication with your supervisor. "
    "Call inbox at startup, before choosing or changing your next action, and between tool steps. "
    "Handle urgent and high priority messages before lower priorities. When waiting for other work, "
    "long-poll inbox. Use send to report progress, questions, blockers and outcomes to the supervisor. "
    "Your messages and todos can appear in Agent Activity. Keep them concise and safe for users. "
    "Use task and todo to keep your work plan current. "
    "Under shared supervision call progress before a long job with task-relative outputs "
    "(result file, directory of results or verified ID log). Report a wait reason and seconds "
    "only when blocked, then wait=none on resumption. Apply the latest capacity instruction "
    "at a safe boundary and reply with actual concurrency or the blocker. "
    "Under shared supervision, assistant provides two read-only slots by default. "
    "Use list, submit independent checks, and read status when the supervisor notifies you. "
    "Use request with a total count and reason if you need more slots. " + TOPIC_GUIDANCE
)
# The description of the worker's event argument: the principle, and what becomes of the report.
EVENT_GUIDANCE = (
    "What a measurement or repeated check observed and what you conclude: topic, metric, impact, decision "
    "and any value or detail. Judge impact against the task's criteria and actual use, never by the size "
    "of a number: none (known not to matter), material, limit (a criterion or hard gate is crossed, however "
    "small the margin), failure, unknown (evidence missing or inconclusive), recovery, or user (the user "
    "asked for this detail). Omit impact when you have not judged it. decision is your current conclusion "
    "in a few stable words, or unchanged while the last one reported stands. Every report is kept. "
    "Two kinds are filed without delivery to the supervisor: impact none with decision unchanged, and a "
    "repeated material event with the same decision. A high or urgent priority, of the message or in the "
    "event, is always delivered. Stop repeating a measurement whose result cannot change a decision."
)
FILED_REPORTS = (
    " A worker's measurement that changes no decision is filed without delivery. "
    "Read it with history filed=true only when the user asks for such detail."
)
FILED_HISTORY = "Also return reports filed without delivery, and each report's declared event."
USER_NOTIFICATIONS = (
    "Reply to user messages in their task conversation and honor the user's requested reporting cadence. "
    "Otherwise notify the user only for a required user decision, a new blocker, a key milestone "
    "or task completion. A key milestone changes what the user can review or use. "
    "Check task history across polls and resumes. Send each change once, combining related events. "
    "Send the final result before closing the task."
)
TODO_UPDATES = (
    "Keep routine progress in todos. Read them with task and update status by item ID with todo. "
    "Add only distinct work. For each decision the user must make, create one blocked todo with "
    "[needs-user] and the question. Mark it done or cancelled once resolved."
)
SUPERVISOR_UPDATES = (
    "Check autopilot_messaging inbox before work and whenever supervisor inbox reports messages. "
    "Read urgent messages first and change task plans when warranted. Use send for worker guidance. "
    "Users can see worker messages and todos in Agent Activity. Keep them safe for users. "
    f"{TODO_UPDATES} On creation, mark the owner when known with [owner:supervisor] or "
    "[owner:worker]. Use [progress:2/3] for measured progress or [ongoing] for continuous work. "
    "Only give an estimated UTC finish time like [eta:2026-12-20T16:30Z] when supported by evidence. "
    "Never guess. Use autopilot_messaging send with task set to the current task ID and receiver=user "
    f"for user messages. {USER_NOTIFICATIONS} Keep routine PR checks, plan changes and verification "
    "details in task state. Keep monitoring the inbox while idle. " + TOPIC_GUIDANCE
)
SUPERVISOR_GUIDANCE = SUPERVISOR_UPDATES + " " + DECISION_POLICY

# What the supervisor does with the conversation that belongs to no task. It follows
# SUPERVISOR_GUIDANCE in every prompt, and a saved objective gains it once.
_DIRECT_CONTEXT = (
    "The inbox task @supervisor is the user's direct conversation with you. It belongs to no task. "
    "Read it with autopilot_messaging inbox task=@supervisor. Check history task=@supervisor on resume, "
    "when a reply is awaited or when context matters. Reply there with send task=@supervisor receiver=user. "
    "Use the user's own words and context. Answer questions and discuss ideas without creating work. "
    "Continue an existing task for follow-ups. Ask one focused question only if a missing detail "
    "materially changes the outcome or authority to act. "
)
_DIRECT_LIMITS = (
    "If the user only asks to record or create a task, stop after creation. "
    "Honor any limits on scope, timing or execution. "
    "For new work use task new --direct-request ID with the original user message ID. "
    "Retries return the same task. Never duplicate a task or redispatch a running worker. "
    "Report the exact task ID and confirmed state (created only, launched or dispatched). "
    "Report a failed step with the error and next option. Keep further updates in the task conversation. "
    "Merging, force-pushing, deleting and whatever a policy withholds stay the user's decisions."
)
DIRECT_GUIDANCE = _DIRECT_CONTEXT + (
    "When the user assigns new work, follow SKILL.md to create the task, compose the prompt, "
    "launch the worker and dispatch the task without a separate start command. "
) + _DIRECT_LIMITS

# Only used to recognize a saved Claude or Devin objective on upgrade.
CALLER_DIRECT_GUIDANCE = _DIRECT_CONTEXT + (
    "For a clear assignment you are the caller. A request to do the work authorizes creating the task "
    "and starting it under SKILL.md without a separate start command. "
) + _DIRECT_LIMITS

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
    # A shared daemon retains the thread writer after tmux exits. Give local
    # workers their own writer so a deputy can resume the same thread.
    if Path(command[0]).name == "codex" and not any(
            arg.partition("=")[0] in ("--no-daemon", "--remote", "--cloud") for arg in command):
        if "--no-daemon" in Runner().run([command[0], "--help"], timeout=5).out.split():
            command = [command[0], "--no-daemon", *command[1:]]
    store = Messaging(task.home)
    store.save_task(task.data, import_only=True)
    token = store.issue(INNER, task.id)
    argv = configure(command, os.getcwd(), launcher, task.home)
    os.execvpe(argv[0], argv, dict(env, AUTOPILOT_MESSAGE_TOKEN=token,
                                   XDG_STATE_HOME=str(task.home.root.resolve().parent)))
