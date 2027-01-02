"""One read-only Codex service goal per helper directory, active only for a new brief."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from .agent_messaging import TOKEN
from .runner import Result
from .storage import Preserve, durable_json, read_regular


_ERRORS = (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError)


def _saved(cwd):
    record = json.loads(read_regular(cwd / "thread.json"))
    return str(UUID(record["id"])), record.get("pending"), record.get("handoff")


def pending_goal(cwd: Path, request: str) -> bool:
    """Only an acknowledged injection into an identified thread is resumable."""
    try:
        return bool(request and _saved(cwd)[1] == request)
    except _ERRORS:
        return False


def _park(rpc, thread, objective, recovering=False):
    # An interrupted process can leave the goal active. Park it BEFORE resume,
    # which would otherwise start a turn on the previous brief automatically.
    goal = rpc.call("thread/goal/get", {"threadId": thread})["goal"]
    if not goal or goal["objective"] != objective or goal["status"] not in ("paused", "active", "complete"):
        raise RuntimeError("service goal unavailable")
    if recovering and goal["status"] == "complete":
        # No observed turn ID ties a historical answer to the interrupted brief.
        raise RuntimeError("cannot attribute a completed goal to this brief")
    if goal["status"] != "paused":
        rpc.call("thread/goal/set", {"threadId": thread, "status": "paused"})


def goal_digest(objective):
    return hashlib.sha256(objective.strip().encode()).hexdigest()


def codex_goal_digest(objective):
    """Codex can store a long /goal as a private attachment instead of inline."""
    match = re.fullmatch(r"Read the Codex goal objective file at (.+) before continuing\.", objective)
    if not match:
        return goal_digest(objective)
    # Never follow a path supplied by a goal outside Codex's attachment layout.
    path = Path(match[1])
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        expected = home / "attachments" / str(UUID(path.parent.name)) / "goal-objective.md"
        if path == expected:
            return goal_digest(read_regular(expected).decode())
    except (ValueError, OSError, Preserve):
        pass
    return None


def _brief(rpc, cwd, objective, prompt, request):
    options = {"cwd": str(cwd), "sandbox": "read-only", "approvalPolicy": "never"}
    state = cwd / "thread.json"
    recovering = False
    try:
        thread, pending, handoff = _saved(cwd)
    except FileNotFoundError:
        thread = str(UUID(rpc.call("thread/start", options)["thread"]["id"]))
        rpc.call("thread/goal/set", {"threadId": thread, "objective": objective, "status": "paused"})
        durable_json(state, {"id": thread})
    else:
        recovering = bool(request and pending == request)
        if handoff:
            # A role change must not resume the old goal, even for a single turn.
            goal = rpc.call("thread/goal/get", {"threadId": thread})["goal"]
            if (goal["status"] not in ("paused", "complete") or
                    codex_goal_digest(goal["objective"]) not in (handoff, goal_digest(objective))):
                raise RuntimeError("source goal changed during handoff")
            rpc.call("thread/goal/set", {"threadId": thread, "objective": objective, "status": "paused"})
            options["developerInstructions"] = objective
        else:
            _park(rpc, thread, objective, recovering)
        rpc.call("thread/resume", dict(options, threadId=thread, excludeTurns=True))
        if handoff:
            rpc.call("thread/inject_items", {"threadId": thread, "items": [
                {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": objective}]}]})
            durable_json(state, {"id": thread})

    if not recovering:
        rpc.call("thread/inject_items", {"threadId": thread, "items": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}]})
        if request:
            durable_json(state, {"id": thread, "pending": request})
    # Activation itself starts the turn. Sending turn/start would duplicate it.
    rpc.call("thread/goal/set", {"threadId": thread, "status": "active"})
    answers = {}
    for frame in rpc.messages():
        params = frame.get("params", {})
        if params.get("threadId") != thread:
            continue
        if frame["method"] == "item/completed":
            item = params["item"]
            if item["type"] == "agentMessage" and item.get("phase") in (None, "final_answer"):
                answers[params["turnId"]] = item["text"].strip()
        elif frame["method"] == "turn/completed":
            turn = params["turn"]
            if turn["status"] == "interrupted":
                break
            if request:
                # A disconnect while parking an already finished turn cannot retry it.
                durable_json(state, {"id": thread})
            _park(rpc, thread, objective)
            answer = answers.get(turn["id"])
            if turn["status"] == "completed" and answer:
                return Result(0, answer)
            return Result(1)
    return Result(125 if request else 1)


@contextmanager
def server(cwd, timeout, expired):
    from .shared_supervisor import Protocol, SESSION_ENVIRONMENT

    command = ["codex", "app-server", "--enable", "goals", "--disable", "multi_agent"]
    env = {key: value for key, value in os.environ.items() if key not in (*SESSION_ENVIRONMENT, TOKEN)}
    with subprocess.Popen(command, cwd=str(cwd), env=env, text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        def expire():
            expired.set()
            process.kill()

        timer = threading.Timer(timeout, expire)
        timer.start()
        try:
            rpc = Protocol(process.stdout, process.stdin, lambda _: None)
            rpc.call("initialize", {"clientInfo": {"name": "autopilot", "version": "1"},
                                    "capabilities": {"experimentalApi": True}})
            rpc.send({"method": "initialized"})
            yield rpc
        finally:
            timer.cancel()
            timer.join()
            process.kill()


def run_goal(cwd: Path, objective: str, prompt: str, timeout: int, request: str = "") -> Result:
    """The caller owns the session lock. No supervisor credentials or raw diagnostics escape."""
    expired = threading.Event()
    try:
        with server(cwd, timeout, expired) as rpc:
            result = _brief(rpc, cwd, objective, prompt, request)
    except _ERRORS as error:
        lost = isinstance(error, ConnectionError) or str(error).startswith("codex disconnected during ")
        result = Result(125 if lost and pending_goal(cwd, request) else 1)
    if expired.is_set():
        result = Result(124)
    if result.code != 125 and pending_goal(cwd, request):
        # A terminal error or timeout retires this request, never another brief.
        try:
            durable_json(cwd / "thread.json", {"id": _saved(cwd)[0]})
        except _ERRORS:
            return Result(1)
    return result
