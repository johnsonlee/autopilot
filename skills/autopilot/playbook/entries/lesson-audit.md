---
id: lesson-audit
title: Audit lesson reuse across tasks
kind: script
audience: outer
tags: [retrospective]
since: 0.19.0
script: scripts/lesson_audit.py
---
Counts prompt entries and recorded obstacle avoidances by lesson kind and source. Use `--supervisor <dir>` for a read-only retrospective of the available task history. The JSON contains counts only.

From the playbook directory, run `python3 scripts/lesson_audit.py --supervisor <dir>` with the supervisor directory that holds the task folders.

Each started round contributes one prompt entry per lesson it carried. Prompt inclusion alone says nothing about script execution. A sighting must match the task, round, lesson and revision. `without_sighting` counts entries with no such record. `avoided_sightings` counts recorded avoidances, and `tasks_with_avoidance` counts each affected task once. `revisions_avoided_in_multiple_tasks` counts lesson revisions with avoidances in at least two tasks. Use `autopilot lesson list` for current validation decisions.
