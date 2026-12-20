"""Find reusable scripts without loading their code or counting a search as use."""
from __future__ import annotations

import json
import re
import shlex
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from .archive import write_atomic
from .playbook import ALWAYS, BUILT_IN, CANDIDATE, Entry

Item = Tuple[Entry, Path, str]


def automatic(entry: Entry, source: str) -> bool:
    """Policies and targeted guidance stay upfront. Tools are pulled in by id."""
    if entry.kind == "script":
        return False
    return (entry.kind == "policy" or source == BUILT_IN or bool(entry.agents)
            or ALWAYS not in entry.tags)


def script_path(entry: Entry, root: Path) -> Path:
    path = root / entry.script
    if (entry.problems() or not path.is_file() or path.is_symlink()
            or (root / "scripts").is_symlink()):
        raise ValueError("invalid or missing script for %s" % entry.id)
    return path


def give_catalog(work: Path, items: Sequence[Item], requested: Sequence[str]) -> None:
    """Expose only this task's scope. Never give a worker the supervisor's directory."""
    book = work / "playbook"
    if book.is_symlink() or (book / "scripts").is_symlink():
        raise ValueError("unexpected link in task playbook")
    catalog = []
    for entry, root, source in items:
        if entry.kind == "script":
            try:
                path = script_path(entry, root)
                if source == CANDIDATE:
                    write_atomic(book / entry.script, path.read_bytes())
            except (ValueError, OSError):
                if entry.id in requested:
                    raise
                continue  # An unrelated, unavailable tool must not block the prompt.
        # Leave task ids and screen patterns with the supervisor.
        public = replace(entry, evidence=[], applies="", detect="")
        catalog.append([source, public.dump()])
    write_atomic(book / "catalog.json", json.dumps(catalog, ensure_ascii=False).encode())


def task_catalog(work: Path, built_in: Path) -> Iterable[Item]:
    book = work / "playbook"
    rows = json.loads((book / "catalog.json").read_text(encoding="utf-8"))
    for source, text in rows:
        yield Entry.parse(text), built_in if source == BUILT_IN else book, source


def _words(text: str) -> List[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def _rank(entry: Entry, terms: Sequence[str]) -> int:
    """All terms must match. Prefer exact names, then metadata over body text."""
    names = [entry.id, Path(entry.script).name, Path(entry.script).stem]
    if list(terms) in [_words(name) for name in names]:
        return 100 * len(terms)
    fields = [" ".join(names), entry.title, " ".join(entry.tags), entry.body]
    words = [set(_words(field)) for field in fields]
    score = 0
    for term in terms:
        for weight, tokens in zip((8, 4, 2, 1), words):
            if (term in tokens or (len(term) >= 3 and any(w.startswith(term) for w in tokens))
                    or (not term.isascii() and any(term in w for w in tokens))):
                score += weight
                break
        else:
            return 0
    return score


def search(items: Iterable[Item], query: str, *, kind: str, audience: str, agent: str,
           tags: Sequence[str], limit: int) -> Dict[str, Any]:
    terms = _words(query)
    if not terms or limit < 1:
        raise ValueError("provide search words and a positive --limit")
    ranked = []
    for entry, root, source in items:
        if entry.kind != kind or (audience and entry.audience != audience):
            continue
        if (agent and not entry.applies_to(agent)) or (tags and not entry.tagged(tags)):
            continue
        score = _rank(entry, terms)
        if score:
            ranked.append((-score, entry.id, entry, root, source))
    results = []
    for _, key, entry, root, source in sorted(ranked, key=lambda hit: hit[:2])[:limit]:
        row = dict(id=key, title=entry.title, summary=entry.summary, kind=kind, source=source,
                   tags=entry.tags, agents=entry.agents, audience=entry.audience)
        if kind == "script":
            row["command"] = "python3 " + shlex.quote(str(script_path(entry, root)))
        results.append(row)
    return {"total": len(ranked), "matches": results}
