"""A pull request template read as a schema for the pull request's body.

Every ``## Heading`` in the template is a required section.  A heading is one
that GitHub renders as such: a line inside a fenced code block or an HTML
comment is an example or a note, in the template and in a body alike.  A body satisfies
the template when each section is present and says something: not empty, not
the template's own comment or placeholder, not "N/A".  A section may carry
checks, written in the template as ``<!-- check: <name> -->``:

``number``  the section must contain a figure: "quantify it" is checkable.

The same rules serve a repository's CI and an agent filling the template in.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

LOCATIONS = (".github/pull_request_template.md", ".github/PULL_REQUEST_TEMPLATE.md",
             "pull_request_template.md", "PULL_REQUEST_TEMPLATE.md",
             "docs/pull_request_template.md", "docs/PULL_REQUEST_TEMPLATE.md")
CHECKS = {"number": (re.compile(r"\d"), "needs a number: quantify it")}
_HEADING = re.compile(r"##[ \t]+(.+?)[ \t]*$")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_CHECK = re.compile(r"<!--\s*check:\s*([\w-]+)\s*-->")
_SAYS_NOTHING = ("n/a", "na", "none", "tbd", "todo", "-", "...", "…")


def _sections(text: str) -> List[Tuple[str, str]]:
    """``(heading, raw text)`` for each ``## `` section, in order.

    Lines are read as Markdown reads them: a fence stays open until a fence
    of the same character, at least as long and with nothing after it; an
    HTML comment until its ``-->``.  A ``## `` line inside either is text of
    the section it stands in.
    """
    headings: List[Tuple[str, int, int]] = []  # title, where its line starts, where it ends
    fence, comment, offset = "", False, 0
    for line in text.splitlines(keepends=True):
        opened = _FENCE.match(line)
        heading = _HEADING.match(line.rstrip("\r\n"))
        if comment:
            comment = "-->" not in line
        elif fence:
            if opened and opened.group(1).startswith(fence) and not line[opened.end():].strip():
                fence = ""
        elif opened:
            fence = opened.group(1)
        elif heading:
            headings.append((heading.group(1), offset, offset + len(line)))
        else:
            comment = "-->" not in line.rpartition("<!--")[2] if "<!--" in line else False
        offset += len(line)
    ends = [start for _title, start, _end in headings[1:]] + [len(text)]
    return [(title, text[end:following]) for (title, _start, end), following in zip(headings, ends)]


def _content(raw: str) -> str:
    return _COMMENT.sub("", raw).strip()


class PullRequestTemplate:
    def __init__(self, text: str):
        self.sections: List[Tuple[str, str, List[str]]] = []
        for heading, raw in _sections(text):
            checks = _CHECK.findall(raw)
            unknown = [name for name in checks if name not in CHECKS]
            if unknown:
                raise ValueError("template section `%s` asks for unknown check(s): %s"
                                 % (heading, ", ".join(unknown)))
            self.sections.append((heading, _content(raw), checks))

    @classmethod
    def find(cls, repository: Path) -> Optional["PullRequestTemplate"]:
        """The template of a repository, from the places GitHub looks for one."""
        for location in LOCATIONS:
            path = Path(repository) / location
            if path.is_file():
                return cls(path.read_text(encoding="utf-8"))
        return None

    def problems(self, body: str) -> List[str]:
        """Every way ``body`` falls short of the template; empty when it conforms."""
        written: Dict[str, str] = {}
        for heading, raw in _sections(body):
            written.setdefault(heading.casefold(), _content(raw))
        found: List[str] = []
        for heading, placeholder, checks in self.sections:
            content = written.get(heading.casefold())
            if content is None:
                found.append("section `## %s` is missing" % heading)
            elif not content or content.casefold() in _SAYS_NOTHING:
                found.append("section `## %s` says nothing" % heading)
            elif placeholder and content == placeholder:
                found.append("section `## %s` still holds the template's placeholder" % heading)
            else:
                found.extend("section `## %s` %s" % (heading, CHECKS[name][1])
                             for name in checks if not CHECKS[name][0].search(content))
        return found
