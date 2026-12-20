"""Stdio MCP server for the role delegated by the Autopilot launcher."""
from __future__ import annotations

import json
import sqlite3

from .agent_messaging import TODO_UPDATES, USER_NOTIFICATIONS
from .messaging import INNER, PRIORITIES, SUPERVISOR, TODO_STATES

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
STRING = {"type": "string"}
PRIORITY = {"type": "string", "enum": list(PRIORITIES)}


def tool(name, description, required, **properties):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False}}


def tools(actor):
    supervisor = actor.role == SUPERVISOR
    receivers = ["user", INNER] if supervisor else [SUPERVISOR]
    send = "Send a message inside the assigned task."
    todo = "Add a todo or change its status by item ID."
    if supervisor:
        send += " Use todo for routine progress. " + USER_NOTIFICATIONS
        todo += " " + TODO_UPDATES
    return [
        tool("send", send, ["task", "receiver", "content"],
             task=STRING, receiver={"type": "string", "enum": receivers}, content=STRING, priority=PRIORITY),
        tool("inbox", "Receive unread messages in priority order and mark them read atomically.",
             [], task=STRING, limit={"type": "integer", "minimum": 1, "maximum": 100},
             wait={"type": "number", "minimum": 0, "maximum": 45}),
        tool("history", "Read previous deliveries and inspect receipts for this task.",
             ["task"], task=STRING, before={"type": "integer", "minimum": 0},
             limit={"type": "integer", "minimum": 1, "maximum": 100}),
        tool("task", "Read the goal, worktrees, outcomes and todo items.", ["task"], task=STRING),
        tool("todo", todo, ["task"], task=STRING,
             content=STRING, status={"type": "string", "enum": list(TODO_STATES)},
             priority=PRIORITY, item={"type": "integer"}),
    ]


def serve_messaging(store, token, source, sink):
    for line in source:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            reply["id"] = request.get("id")
            if request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
                raise ValueError("invalid JSON-RPC request")
            if "id" not in request:
                continue
            method, params = request["method"], request.get("params", {})
            actor = store.principal(token)
            if method == "initialize":
                version = params.get("protocolVersion")
                result = {"protocolVersion": version if version in PROTOCOLS else PROTOCOLS[0],
                          "serverInfo": {"name": "autopilot-messaging", "version": "1.0"},
                          "capabilities": {"tools": {}}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": tools(actor)}
            elif method == "tools/call":
                functions = {"send": store.send, "inbox": store.receive,
                             "task": store.schedule, "todo": store.todo, "history": store.history}
                try:
                    value = functions[params["name"]](actor, **params.get("arguments", {}))
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
                except (PermissionError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                    result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
            else:
                reply["error"] = {"code": -32601, "message": "method not found"}
                result = None
            if result is not None:
                reply["result"] = result
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "parse error"}
        except (AttributeError, ValueError, TypeError):
            reply["error"] = {"code": -32600, "message": "invalid JSON-RPC request"}
        except (PermissionError, sqlite3.Error) as error:
            reply["error"] = {"code": -32000, "message": str(error)}
        sink.write(json.dumps(reply, ensure_ascii=False) + "\n")
        sink.flush()
