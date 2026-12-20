#!/usr/bin/env python3
"""Count lessons in started rounds and matching obstacle sightings across tasks.

usage: python3 lesson_audit.py --supervisor <dir>

Read only */task.json. A prompt entry records exposure. Script execution and
time saved cannot be inferred. Counts describe historical revisions, including
those since replaced. No task or lesson identifiers appear in the JSON.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path


class Counts:
    def __init__(self):
        self.entries = self.without_sighting = self.avoided = 0
        self.tasks = set()
        self.avoided_in = defaultdict(set)

    def add(self, task, lesson, statuses):
        self.entries += 1
        self.without_sighting += not statuses
        self.avoided += statuses.count("avoided")
        if "avoided" in statuses:
            self.tasks.add(task)
            self.avoided_in[lesson].add(task)

    def summary(self):
        return {
            "prompt_entries": self.entries,
            "without_sighting": self.without_sighting,
            "avoided_sightings": self.avoided,
            "tasks_with_avoidance": len(self.tasks),
            "revisions_avoided_in_multiple_tasks": sum(len(tasks) >= 2 for tasks in self.avoided_in.values()),
        }


def kind(entry):
    """Read the kind from the frozen front matter. Ignore any example in the body."""
    header, end, _ = entry.partition("\n---\n")
    if end and header.startswith("---\n"):
        for line in header.splitlines():
            if line.startswith("kind:"):
                return line[5:].strip()
    return "unknown"


def audit(supervisor):
    tasks = rounds = 0
    total = Counts()
    by_kind = {key: Counts() for key in ("tip", "policy", "script", "unknown")}
    by_source = {key: Counts() for key in ("built-in", "candidate", "unknown")}
    for directory in supervisor.iterdir():
        path = directory / "task.json"
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        tasks += 1
        sightings = defaultdict(list)
        for item in data.get("obstacles", []):
            for sighting in item["sightings"]:
                if sighting.get("revision"):
                    lesson = (item["key"], sighting["revision"])
                    sightings[sighting["round"], lesson].append(sighting["status"])

        # Prompt preparation can leave a snapshot for a round that never started.
        for record in data["rounds"]:
            if record.get("started") is None:
                continue
            rounds += 1
            number = record["n"]
            for key, snapshot in data.get("applied", {}).get(str(number), {}).items():
                lesson = (key, snapshot.get("revision"))
                statuses = sightings.get((number, lesson), ())
                source = snapshot.get("source", "").partition(" ")[0]
                entry_kind = kind(snapshot.get("entry", ""))
                for counts in (total, by_kind.get(entry_kind, by_kind["unknown"]),
                               by_source.get(source, by_source["unknown"])):
                    counts.add(tasks, lesson, statuses)
    return {"tasks": tasks, "started_rounds": rounds, **total.summary(),
            "by_kind": {k: v.summary() for k, v in by_kind.items()},
            "by_source": {k: v.summary() for k, v in by_source.items()}}


def main():
    parser = argparse.ArgumentParser(prog="python3 lesson_audit.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--supervisor", required=True, type=Path, metavar="<dir>")
    args = parser.parse_args()
    try:
        result = audit(args.supervisor)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("Cannot read supervisor history. Check the directory and task.json records.", file=sys.stderr)
        return 65
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
