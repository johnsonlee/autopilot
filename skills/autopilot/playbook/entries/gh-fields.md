---
id: gh-fields
title: Pick fields from the JSON a gh command prints
kind: script
audience: inner
tags: [always]
since: 0.7.0
evidence: [n15-release-wait]
script: scripts/gh_fields.py
---
runs a `gh` command that prints JSON and prints the fields you name, one tab-separated line per item, in place of `--jq "<filter>"`: `--fields a,b.c [--list <key>] [--where FIELD=VALUE] [--unless FIELD=VALUE] -- gh <arguments>`. The arguments reach gh as they are and a failing gh keeps its exit status; an answer that is not JSON, or an item without a field you asked for, is an error that says so, never an empty result. Run it without arguments for the whole usage.

It replaces the script a task wrote for itself (`ghpick.py`) after `gh ... --jq "<filter>"` stopped for approval.
