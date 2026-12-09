"""The skill as a versioned artefact that improves itself.

``Skill``  the skill directory: its version (one source of truth, the
           ``metadata.version`` of SKILL.md), its CHANGELOG and its playbook.
           ``promote`` is the write-back: a validated lesson becomes an
           indexed playbook entry and a line under ``[Unreleased]`` in the
           CHANGELOG.  SKILL.md itself stays a lean procedure; knowledge
           accumulates in the playbook, never as paragraphs appended to it.
``Origin`` the skill's own repository, which is one of the shared clones
           (``Home.repository``): where write-backs are committed and
           contributed from.

Two rules are owned here:

- A change never sets the version.  Changes describe themselves under
  ``[Unreleased]``; ``Skill.release`` turns that section into a version, and
  only the release workflow, after a merge, calls it.
- A write-back reaches the original repository through a pull request from
  its own branch, and only for someone who has push access to it.  Learning
  does not depend on that: a lesson is adopted locally either way, and
  ``Contributions`` records how far upstream each one got.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .home import Home
from .playbook import Entry, Playbook
from .repo import parse_source
from .runner import Runner

SKILL_PATH = Path("skills") / "autopilot"
MAX_SKILL_LINES = 200
# The procedure is in the supervisor's context for the whole task: at most 4,000
# tokens.  No tokenizer ships with Python and each model has its own, so the count is
# an estimate on the careful side: 3.5 UTF-8 bytes a token (2 tokens for 7 bytes),
# where English prose runs nearer 4.
MAX_SKILL_TOKENS = 4000
# What an agent reads of a reference is what its file tool returns in one call, and
# that can stop without saying so (20,000 characters in one CLI on record).  A
# reference fits that, and a long one opens with its contents, so a reader who was
# given only its beginning still knows what the rest holds.
MAX_REFERENCE_BYTES = 20000
MAX_REFERENCE_LINES_WITHOUT_CONTENTS = 100
# Names an agent CLI loads as its own instructions wherever it meets them, on a
# file system that ignores case too.
INSTRUCTION_FILES = ("agents.md", "claude.md")
_FENCED = re.compile(r"^```.*?^```", re.S | re.M)
_HEADING = re.compile(r"^(#+)[ \t]+(.+?)[ \t]*$", re.M)
_LINK = re.compile(r"\]\(([^)\s]+)\)")
UNRELEASED = "Unreleased"
INITIAL = "0.0.0"
_VERSION = re.compile(r"^(\s+version:\s*)\"?(\d+\.\d+\.\d+)\"?\s*$", re.M)
_REPOSITORY = re.compile(r"^\s+repository:\s*(\S+)\s*$", re.M)
_RELEASED = re.compile(r"^## \[(\d+\.\d+\.\d+)\]", re.M)
_ANY_SECTION = re.compile(r"^## \[", re.M)
_GITHUB = re.compile(r"github\.com[/:](?P<owner>[^/]+)/(?P<name>[^/]+?)(?:\.git)?/?$")


def _declared_version(manifest: str) -> str:
    """``metadata.version`` in a SKILL.md text, empty when it declares none."""
    front = re.match(r"\A---\n(.*?)\n---\n", manifest, re.S)
    found = _VERSION.search(front.group(1)) if front else None
    return found.group(2) if found else ""


def _anchor(heading: str) -> str:
    """The fragment a Markdown renderer gives a heading."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def _headings(path: Path) -> List["re.Match[str]"]:
    return list(_HEADING.finditer(_FENCED.sub("", path.read_text(encoding="utf-8"))))


class Skill:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.manifest = self.root / "SKILL.md"
        self.changelog = self.root / "CHANGELOG.md"
        self.playbook = Playbook(self.root / "playbook")

    def _front_matter(self) -> str:
        found = re.match(r"\A---\n(.*?)\n---\n", self.manifest.read_text(encoding="utf-8"), re.S)
        if not found:
            raise ValueError("%s has no front matter" % self.manifest)
        return found.group(1)

    @property
    def version(self) -> str:
        version = _declared_version(self.manifest.read_text(encoding="utf-8"))
        if not version:
            self._front_matter()
            raise ValueError("%s declares no metadata.version" % self.manifest)
        return version

    @property
    def repository(self) -> str:
        found = _REPOSITORY.search(self._front_matter())
        return found.group(1).strip("\"'") if found else ""

    @property
    def repo_root(self) -> Path:
        """The repository root when this skill lives in a clone of its repo."""
        return self.root.parent.parent

    def development(self, what: str) -> None:
        """Refuse ``what``, which writes built-in files, unless this skill is a
        development checkout: its repository root is a git work tree.  An
        installed copy is what a version shipped, and nothing rewrites it."""
        if not (self.repo_root / ".git").exists():
            raise RuntimeError(
                "%s writes the skill's own files and %s is not a development checkout (no .git "
                "in %s): run it from a checkout of the repository" % (what, self.root, self.repo_root))

    # -- changelog -------------------------------------------------------

    def _section(self, name: str) -> Optional["re.Match[str]"]:
        text = self.changelog.read_text(encoding="utf-8") if self.changelog.exists() else ""
        return re.search(r"^## \[%s\][^\n]*\n(.*?)(?=^## \[|\Z)" % re.escape(name), text, re.S | re.M)

    def notes(self, name: str) -> str:
        """The body of one CHANGELOG section: a version, or ``Unreleased``."""
        section = self._section(name)
        return section.group(1).strip() if section else ""

    def record(self, heading: str, changes: Sequence[str]) -> None:
        """Describe changes under ``[Unreleased]``, the only section a change may write to."""
        bullets = "\n".join("- " + change for change in changes)
        text = self.changelog.read_text(encoding="utf-8")
        section = self._section(UNRELEASED)
        if section is None:
            first = _ANY_SECTION.search(text)
            position = first.start() if first else len(text)
            fresh = "## [%s]\n\n### %s\n\n%s\n\n" % (UNRELEASED, heading, bullets)
            self.changelog.write_text(text[:position] + fresh + text[position:], encoding="utf-8")
            return
        body = section.group(1)
        under = re.search(r"^### %s\n\n(?:- .*\n(?:  .*\n)*)*" % re.escape(heading), body, re.M)
        if under:
            body = body[:under.end()] + bullets + "\n" + body[under.end():]
        else:
            last = section.end(1) == len(text)
            body = body.rstrip("\n") + "\n\n### %s\n\n%s\n" % (heading, bullets) + ("" if last else "\n")
        self.changelog.write_text(text[:section.start(1)] + body + text[section.end(1):],
                                  encoding="utf-8")

    # -- versions --------------------------------------------------------

    def next_version(self) -> str:
        """The version ``[Unreleased]`` amounts to, empty when it holds no change.

        Removals and breaking changes are major (minor before 1.0), additions
        minor, anything else a patch.
        """
        notes = self.notes(UNRELEASED)
        if not re.search(r"^- ", notes, re.M):
            return ""
        major, minor, patch = (int(piece) for piece in self.version.split("."))
        if re.search(r"^### Removed|BREAKING", notes, re.M):
            return "%d.0.0" % (major + 1) if major else "0.%d.0" % (minor + 1)
        if re.search(r"^### Added", notes, re.M):
            return "%d.%d.0" % (major, minor + 1)
        return "%d.%d.%d" % (major, minor, patch + 1)

    def release(self, date: str) -> str:
        """Turn ``[Unreleased]`` into a version: the release workflow's job, after a merge.

        Stamps the CHANGELOG section, the version in SKILL.md and the
        ``since`` of playbook entries added since the last release.  Returns
        the new version, empty when there was nothing to release.
        """
        version = self.next_version()
        if not version:
            return ""
        text = self.changelog.read_text(encoding="utf-8")
        self.changelog.write_text(
            re.sub(r"^## \[%s\][^\n]*$" % UNRELEASED, "## [%s] - %s" % (version, date), text,
                   count=1, flags=re.M), encoding="utf-8")
        manifest = self.manifest.read_text(encoding="utf-8")
        self.manifest.write_text(_VERSION.sub(lambda m: '%s"%s"' % (m.group(1), version),
                                              manifest, count=1), encoding="utf-8")
        for entry in self.playbook.entries():
            if not entry.since:
                entry.since = version
                self.playbook.put(entry)
        return version

    def version_change(self, base_manifest: str) -> str:
        """Why this skill's version is not acceptable in a pull request, or empty.

        ``base_manifest`` is SKILL.md on the base branch (empty when the base
        has none): the version must be the same, because a change never sets it.
        """
        base = _declared_version(base_manifest) or INITIAL
        if self.version == base:
            return ""
        return ("SKILL.md declares version %s but the base branch has %s: a pull request must not "
                "change the version; the release workflow sets it after the merge"
                % (self.version, base))

    # -- write-back ------------------------------------------------------

    def promote(self, entry: Entry, tasks: Sequence[str], *,
                script: Optional[Path] = None, test: Optional[Path] = None) -> None:
        """Write a validated lesson back into the skill.

        The entry joins the playbook and the CHANGELOG's ``[Unreleased]``
        section; its ``since`` stays empty until a release stamps it.
        """
        if entry.kind == "script" and not (script and test):
            raise ValueError("a script is promoted together with its source and its test")
        existing = self.playbook.get(entry.id)
        entry.since = existing.since if existing else ""
        entry.evidence = sorted(set(entry.evidence) | set(tasks))
        if script and test:
            target = self.root / "playbook" / entry.script
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(script, target)
            tests = self.repo_root / "tests" / "playbook"
            tests.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(test, tests / ("test_" + Path(entry.script).name))
        self.playbook.put(entry)
        self.record("Changed" if existing else "Added", [
            "Playbook: %s (`%s`, %s %s), validated in %s." % (
                entry.title, entry.id, entry.audience, entry.kind,
                ", ".join(tasks) or "review")])

    def _lint_documents(self) -> List[str]:
        """What keeps the procedure and its references readable in full: every link
        leads somewhere, and no reference is longer than one read returns, named like
        an instruction file, or long without saying up front what it holds."""
        problems: List[str] = []
        references = sorted((self.root / "references").glob("*.md"))
        for path in [self.manifest] + references:
            name = path.relative_to(self.root).as_posix()
            for link in _LINK.findall(_FENCED.sub("", path.read_text(encoding="utf-8"))):
                if "://" in link:
                    continue
                file, _, fragment = link.partition("#")
                target = path.parent / file if file else path
                if not target.is_file():
                    problems.append("%s links to %s, which does not exist" % (name, link))
                elif fragment and fragment not in {_anchor(h.group(2)) for h in _headings(target)}:
                    problems.append("%s links to %s, and %s has no such heading"
                                    % (name, link, target.name))
        for path in references:
            name = path.relative_to(self.root).as_posix()
            raw = path.read_bytes()
            if path.name.lower() in INSTRUCTION_FILES:
                problems.append("%s is named like an agent CLI's instruction file, which loads it "
                                "as one, cut to its own limit: rename it" % name)
            if len(raw) > MAX_REFERENCE_BYTES:
                problems.append("%s has %d bytes (limit %d): one read of a file may return no more, "
                                "so split it" % (name, len(raw), MAX_REFERENCE_BYTES))
            sections = [h for h in _headings(path) if len(h.group(1)) == 2]
            if len(raw.splitlines()) <= MAX_REFERENCE_LINES_WITHOUT_CONTENTS or not sections:
                continue
            opening = _FENCED.sub("", raw.decode("utf-8"))[:sections[0].start()]
            missing = [h.group(2) for h in sections if "(#%s)" % _anchor(h.group(2)) not in opening]
            if missing:
                problems.append("%s has more than %d lines and does not link to these sections "
                                "before the first of them: %s"
                                % (name, MAX_REFERENCE_LINES_WITHOUT_CONTENTS, ", ".join(missing)))
        return problems

    def lint(self) -> List[str]:
        problems = list(self.playbook.lint())
        try:
            version = self.version
        except ValueError as error:
            return problems + [str(error)]
        raw = self.manifest.read_bytes()
        lines = len(raw.decode("utf-8").splitlines())
        if lines > MAX_SKILL_LINES:
            problems.append("SKILL.md has %d lines (limit %d): move detail into references/ "
                            "or the playbook" % (lines, MAX_SKILL_LINES))
        tokens = -(-len(raw) * 2 // 7)
        if tokens > MAX_SKILL_TOKENS:
            problems.append("SKILL.md has about %d tokens (limit %d, estimated at 3.5 bytes a token "
                            "from %d bytes): move detail into references/ or the playbook"
                            % (tokens, MAX_SKILL_TOKENS, len(raw)))
        problems.extend(self._lint_documents())
        text = self.changelog.read_text(encoding="utf-8") if self.changelog.exists() else ""
        latest = _RELEASED.search(text)
        released = latest.group(1) if latest else INITIAL
        if released != version:
            problems.append("SKILL.md declares version %s but the latest release in CHANGELOG.md "
                            "is %s: describe changes under [Unreleased] and leave versions to "
                            "the release workflow" % (version, released))
        tests = self.repo_root / "tests" / "playbook"
        if tests.is_dir():
            for entry in self.playbook.entries():
                if entry.script and not (tests / ("test_" + Path(entry.script).name)).exists():
                    problems.append("%s: no test for %s" % (entry.id, entry.script))
        return problems


def _normalise(url: str) -> str:
    url = re.sub(r"^(?:https?://|ssh://|git@)", "", url.strip().lower())
    return re.sub(r"(?:\.git)?/?$", "", url.replace(":", "/"))


class Origin:
    """The clone of the skill's own repository: the workspace a write-back is committed
    in and contributed from.  It is never chosen as the source of built-ins by a skill
    that runs from elsewhere: the skill that runs reads its own files, whether or not
    a clone exists.  (A CLI run from the clone on purpose is that running skill.)

    It is the shared clone of that repository, the one a task that names the same
    repository makes its worktrees from: one remote, one clone.  What keeps the two
    apart: tasks work in worktrees only, on branches of their own, and everything
    here acts on the clone's own checkout and on the one branch checked out in it.
    ``sync`` rebases that branch on the default branch (so a pending write-back
    commit is rewritten on top of it, which is intended) and touches no other
    branch; ``commit`` switches that checkout to the write-back branch.  A branch
    that a worktree has checked out is never taken: ``held`` says so before a
    write-back writes anything, and git refuses the switch besides."""

    def __init__(self, home: Home, runner: Runner, repository: str):
        self.home = home
        self.runner = runner
        self.repository = repository

    @staticmethod
    def path(home: Home, repository: str) -> Path:
        """Where the repository's shared clone is: the place ``SharedRepository`` uses."""
        owner, name, _url = parse_source(repository)
        return home.repository(owner, name)

    @classmethod
    def local_skill(cls, home: Home, repository: str) -> Optional[Skill]:
        """The cloned skill, when a clone is already present."""
        if not repository:
            return None
        cloned = cls.path(home, repository) / SKILL_PATH
        return Skill(cloned) if (cloned / "SKILL.md").is_file() else None

    def default_branch(self) -> str:
        listing = self.runner.run(["git", "ls-remote", "--symref", self.repository, "HEAD"],
                                  check=True).out
        found = re.search(r"^ref: refs/heads/(\S+)\s+HEAD", listing, re.M)
        if not found:
            raise RuntimeError("cannot determine the default branch of %s" % self.repository)
        return found.group(1)

    def sync(self) -> Skill:
        """Clone the repository, or bring an existing clone up to date.

        A clone that sits on a write-back branch stays on it: its pending
        commits are replayed on top of the default branch, and drop out once
        their pull request has been merged.
        """
        if not self.repository:
            raise RuntimeError("SKILL.md declares no metadata.repository to clone")
        branch = self.default_branch()
        path = self.path(self.home, self.repository)
        if path.exists():
            remote = self.runner.run(["git", "-C", str(path), "remote", "get-url", "origin"])
            if not remote.ok or _normalise(remote.out) != _normalise(self.repository):
                raise RuntimeError(
                    "%s holds a different repository (%s); move it away, then retry"
                    % (path, remote.out.strip() or "none"))
            self.runner.run(["git", "-C", str(path), "pull", "--rebase", "--autostash",
                             "origin", branch], check=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.runner.run(["git", "clone", "--branch", branch, self.repository, str(path)],
                            check=True)
        return Skill(path / SKILL_PATH)

    def held(self, skill: Skill, branch: str) -> str:
        """The worktree, other than the clone's own checkout, that has ``branch`` checked
        out; empty when none has.  A write-back cannot be committed on such a branch."""
        listing = self.runner.run(["git", "-C", str(skill.repo_root), "worktree", "list", "--porcelain"]).out
        own = skill.repo_root.resolve()
        for block in listing.split("\n\n"):
            lines = block.splitlines()
            if "branch refs/heads/" + branch in lines and Path(lines[0][len("worktree "):]).resolve() != own:
                return lines[0][len("worktree "):]
        return ""

    def commit(self, skill: Skill, message: str, branch: str) -> bool:
        """Commit the write-back on its own branch; ``False`` when there was nothing to commit.

        Only the playbook, the CHANGELOG and the playbook's tests are staged,
        and never on the default branch: a write-back travels as a pull request.
        """
        root = skill.repo_root
        git = ["git", "-C", str(root)]
        if not self.runner.run(git + ["switch", "-c", branch]).ok:
            self.runner.run(git + ["switch", branch], check=True)
        relative = skill.root.relative_to(root)
        paths = [str(relative / "playbook"), str(relative / "CHANGELOG.md")]
        if (root / "tests" / "playbook").is_dir():
            paths.append("tests/playbook")
        self.runner.run(git + ["add", "--"] + paths, check=True)
        if self.runner.run(git + ["diff", "--cached", "--quiet"]).ok:
            return False
        self.runner.run(git + ["commit", "-m", message], check=True)
        return True

    def can_push(self) -> bool:
        """Whether the signed-in GitHub user may push to the skill's repository:
        the condition for contributing a write-back to it."""
        found = _GITHUB.search(self.repository)
        if not found:
            return False
        answer = self.runner.run(["gh", "api", "repos/%s/%s" % (found.group("owner"), found.group("name")),
                                  "--jq", ".permissions.push"])
        return answer.ok and answer.out.strip() == "true"

    def pull_request(self, skill: Skill, branch: str) -> Optional["Contribution"]:
        """The pull request that already exists for a write-back branch, if any."""
        view = self.runner.run(["gh", "pr", "view", branch, "--json", "url,state"],
                               cwd=str(skill.repo_root))
        if not view.ok:
            return None
        found = json.loads(view.out)
        return Contribution(branch, found["state"].lower(), found["url"])

    def contribute(self, skill: Skill, branch: str, title: str, body: str) -> "Contribution":
        """Take a committed write-back as far upstream as it can go, and say how far that was.

        Each step is its own outcome, so a retry resumes instead of repeating:
        ``local`` (no push access, or the push failed), ``pushed`` (the branch
        is published but no pull request could be opened), then the pull
        request's own state.  An existing pull request is reused, never
        duplicated.  Nothing is pushed to the default branch, and there is no
        fork fallback: without push access the write-back simply stays local.
        """
        if branch == self.default_branch():
            raise RuntimeError("a write-back is contributed through a pull request from its own "
                               "branch, never from %s" % branch)
        if not self.can_push():
            return Contribution(branch, LOCAL, detail="no push access to %s" % self.repository)
        root = str(skill.repo_root)
        pushed = self.runner.run(["git", "-C", root, "push", "-u", "origin", branch])
        if not pushed.ok:
            return Contribution(branch, LOCAL, detail="push failed: %s" % pushed.err.strip()[:200])
        existing = self.pull_request(skill, branch)
        if existing:
            return existing
        created = self.runner.run(["gh", "pr", "create", "--head", branch, "--title", title,
                                   "--body", body], cwd=root)
        if not created.ok:
            return Contribution(branch, PUSHED, detail="branch published, pull request not opened: %s"
                                % created.err.strip()[:200])
        return Contribution(branch, "open", created.out.strip())


LOCAL, PUSHED = "local", "pushed"
SETTLED = ("merged", "closed")


@dataclass(frozen=True)
class Contribution:
    """How far one write-back has travelled: ``local``, ``pushed``, ``open``, ``merged`` or ``closed``."""

    branch: str
    state: str
    url: str = ""
    detail: str = ""

    def line(self) -> str:
        return "%s %s" % (self.state, self.url or self.detail or self.branch)


class Contributions:
    """The record of every write-back and how far upstream it got.

    Adopting a lesson locally, publishing its branch, opening the pull
    request and having it merged are separate facts; keeping them apart lets
    a failed step be retried without losing the lesson or calling it merged.
    """

    def __init__(self, home: Home):
        self.path = home.supervisor / "contributions.json"

    def all(self) -> Dict[str, Dict[str, str]]:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def record(self, key: str, title: str, body: str, contribution: Contribution) -> None:
        """``title`` and ``body`` are the pull request's, kept so that a retry opens the same one."""
        records = self.all()
        records[key] = {"title": title, "body": body, "branch": contribution.branch,
                        "state": contribution.state, "url": contribution.url,
                        "detail": contribution.detail}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
