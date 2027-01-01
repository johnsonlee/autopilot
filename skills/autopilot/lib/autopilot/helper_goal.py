"""One read-only Codex service goal per helper directory, active only for a new brief."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from uuid import UUID

from .agent_messaging import TOKEN
from .runner import Result
from .storage import durable_json, read_regular


def _park(rpc, thread, objective):
    # An interrupted process can leave the goal active. Park it BEFORE resume,
    # which would otherwise start a turn on the previous brief automatically.
    goal = rpc.call("thread/goal/get", {"threadId": thread})["goal"]
    if not goal or goal["objective"] != objective or goal["status"] not in ("paused", "active", "complete"):
        raise RuntimeError("service goal unavailable")
    if goal["status"] != "paused":
        rpc.call("thread/goal/set", {"threadId": thread, "status": "paused"})


def _brief(rpc, cwd, objective, prompt):
    rpc.call("initialize", {"clientInfo": {"name": "autopilot", "version": "1"},
                            "capabilities": {"experimentalApi": True}})
    rpc.send({"method": "initialized"})
    options = {"cwd": str(cwd), "sandbox": "read-only", "approvalPolicy": "never"}
    state = cwd / "thread.json"
    try:
        thread = str(UUID(json.loads(read_regular(state))["id"]))
    except FileNotFoundError:
        thread = str(UUID(rpc.call("thread/start", options)["thread"]["id"]))
        rpc.call("thread/goal/set", {"threadId": thread, "objective": objective, "status": "paused"})
        durable_json(state, {"id": thread})
    else:
        _park(rpc, thread, objective)
        rpc.call("thread/resume", dict(options, threadId=thread, excludeTurns=True))

    rpc.call("thread/inject_items", {"threadId": thread, "items": [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}]})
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
            _park(rpc, thread, objective)
            answer = answers.get(turn["id"])
            if turn["status"] == "completed" and answer:
                return Result(0, answer)
            break
    return Result(1)


def run_goal(cwd: Path, objective: str, prompt: str, timeout: int) -> Result:
    """The caller owns the session lock. No supervisor credentials or raw diagnostics escape."""
    from .shared_supervisor import Protocol, SESSION_ENVIRONMENT

    command = ["codex", "app-server", "--enable", "goals", "--disable", "multi_agent"]
    env = {key: value for key, value in os.environ.items() if key not in (*SESSION_ENVIRONMENT, TOKEN)}
    expired = threading.Event()
    try:
        with subprocess.Popen(command, cwd=str(cwd), env=env, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
            def expire():
                expired.set()
                server.kill()

            timer = threading.Timer(timeout, expire)
            timer.start()
            try:
                result = _brief(Protocol(server.stdout, server.stdin, lambda _: None), cwd, objective, prompt)
            finally:
                timer.cancel()
                timer.join()
                server.kill()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        result = Result(1)
    return Result(124) if expired.is_set() else result
