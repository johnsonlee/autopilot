import shutil

from tests.support import SKILL, Case

from autopilot.playbook import PROSE, Entry, LessonBook, Playbook, desensitized, exposure_line
from autopilot.repo import SharedRepository
from autopilot.runner import CommandError, Result, Runner
from autopilot.skill import Contribution, Contributions, Origin, Skill
from autopilot.task import AVOIDED, BLOCKED, Task

TIP = r"""---
id: plain-commands
title: Run plain commands
kind: tip
audience: inner
tags: [always]
agents: [claude]
applies: Ran \d+ shell command
detect: requires approval
---
Use one plain command per call.

More detail here.
"""


def entry(**changes):
    values = dict(id="plain-commands", title="Run plain commands", tags=["always"], body="Use plain commands.")
    values.update(changes)
    return Entry(**values)


class EntryTest(Case):
    def test_round_trip(self):
        parsed = Entry.parse(TIP)
        self.assertEqual((parsed.id, parsed.tags, parsed.agents, parsed.detect),
                         ("plain-commands", ["always"], ["claude"], "requires approval"))
        self.assertEqual(parsed.summary, "Use one plain command per call.")
        self.assertEqual(Entry.parse(parsed.dump()), parsed)
        self.assertNotIn("evidence", parsed.dump())

    def test_rejects_malformed_front_matter(self):
        for text in ("no front matter", "---\nid: x\n---\nbody", "---\nid: x\ntitle: t\nbogus: 1\n---\n",
                     "---\nid: x\ntitle: t\nno separator\n---\n"):
            with self.assertRaises(ValueError):
                Entry.parse(text)

    def test_selection_and_detection(self):
        tip = Entry.parse(TIP)
        self.assertTrue(tip.matches([], "claude"))
        self.assertFalse(tip.matches([], "codex"))
        self.assertTrue(tip.applies_to("claude") and not tip.applies_to("codex"))
        tagged = entry(tags=["gradle"])
        self.assertTrue(tagged.matches(["gradle", "pr"], "codex") and tagged.applies_to("codex"))
        self.assertFalse(tagged.matches(["pr"], "codex"))
        self.assertTrue(tip.detects("This command requires approval"))
        self.assertTrue(tip.detects("This command requires\n \u2502 approval"))
        self.assertFalse(tip.detects("all good") or tagged.detects("requires approval"))
        self.assertTrue(tip.applicable("Ran 2 shell commands"))
        self.assertFalse(tip.applicable("thinking") or tagged.applicable("Ran 2 shell commands"))

    def test_patterns_see_the_raw_screen_before_the_flattened_one(self):
        anchored = entry(detect=r"(?m)^ERROR:")
        self.assertTrue(anchored.detects("step done\nERROR: failed"))
        self.assertFalse(anchored.detects("step done, no ERROR: here"))
        literal_pipe = entry(detect=r"permission\|denied")
        self.assertTrue(literal_pipe.detects("permission|denied"))
        self.assertFalse(literal_pipe.detects("permission denied"))
        wrapped = entry(detect="cannot analyze asks the person")
        self.assertTrue(wrapped.detects(" │ parser cannot analyze asks the\n │ person"))

    def test_revision_changes_with_anything_that_decides_whether_it_works(self):
        base = entry(kind="script", script="scripts/tool.py", detect="x", applies="y")
        (self.root / "scripts").mkdir()
        revision = base.revision(self.root)
        self.assertEqual(len(revision), 16)
        self.assertEqual(entry(kind="script", script="scripts/tool.py", detect="x", applies="y",
                               title="Other title", tags=["pr"]).revision(self.root), revision)
        for change in (dict(body="Other."), dict(detect="z"), dict(applies="z")):
            values = dict(kind="script", script="scripts/tool.py", detect="x", applies="y")
            values.update(change)
            self.assertNotEqual(entry(**values).revision(self.root), revision, change)
        (self.root / "scripts" / "tool.py").write_text("X = 1\n")
        self.assertNotEqual(base.revision(self.root), revision)

    def test_prompt_line(self):
        self.assertEqual(entry().line(self.root), "Use plain commands.")
        script = entry(kind="script", script="scripts/pr_wait.py", body="Waits for CI.")
        self.assertEqual(script.line(self.root), "`python3 %s/scripts/pr_wait.py`: Waits for CI." % self.root)

    def test_problems(self):
        self.assertEqual(entry().problems(), [])
        self.assertIn("`applies` needs a `detect` pattern", "\n".join(entry(applies="x").problems()))
        self.assertIn("applies is not a valid pattern", "\n".join(entry(applies="(", detect="x").problems()))
        bad = entry(id="Bad Id", kind="x", audience="y", tags=[], body="", script="scripts/a.sh", detect="(")
        text = "\n".join(bad.problems())
        for expected in ("invalid task id", "kind must be", "audience must be", "at least one tag",
                         "body is empty", "only for it", "scripts/<name>.py", "detect is not a valid pattern"):
            self.assertIn(expected, text)
        self.assertIn("required for kind script", "\n".join(entry(kind="script").problems()))

    def test_desensitizing_masks_what_a_rule_can_tell_and_finds_nothing_the_second_time(self):
        text = ("token=hunter2hunter2 for jane@example.com at /Users/jane/x in 20261203-101112-fix-ci, "
                "call +82 10-1234-5678")
        clean, found = desensitized(text)
        self.assertEqual(clean, "token=[REDACTED] for [REDACTED:email] at ~/x in <task>, call [REDACTED:phone]")
        self.assertEqual(found, {"assignment": 1, "email": 1, "home-path": 1, "phone": 1, "task-id": 1})
        self.assertEqual(desensitized(clean), (clean, {}))
        # a stamp without a slug, an id inside a longer word and a hand-made task id are no generated id
        for kept in ("20261203-101112", "x20261203-101112-a", "run-20261203-101112-a", "n15-release-wait",
                     "order 20261202000017", "3f2b8c1e-9d4a-4f6b-8a2e-1c7d5e9f0a3b"):
            self.assertEqual(desensitized(kept), (kept, {}), kept)

    def test_an_entry_masks_its_prose_and_only_reports_its_patterns(self):
        lesson = entry(title="For jane@example.com", body="Look in /home/jane/logs.",
                       detect=r"/Users/jane/\.lock", applies=r"/Users/[^/]+/")
        self.assertEqual(lesson.exposure(), {"title": {"email": 1}, "body": {"home-path": 1},
                                             "detect": {"home-path": 1}, "applies": {"home-path": 1}})
        self.assertEqual(exposure_line(lesson.exposure()),
                         "title: email 1; body: home-path 1; detect: home-path 1; applies: home-path 1")
        self.assertEqual(exposure_line({"body": {"task-id": 2, "email": 1}}), "body: email 1, task-id 2")
        self.assertEqual(lesson.desensitize(), {"title": {"email": 1}, "body": {"home-path": 1}})
        self.assertEqual((lesson.title, lesson.body, lesson.detect, lesson.applies),
                         ("For [REDACTED:email]", "Look in ~/logs.", r"/Users/jane/\.lock", r"/Users/[^/]+/"))
        self.assertEqual((lesson.desensitize(), lesson.exposure(PROSE)), ({}, {}))
        self.assertEqual((entry().desensitize(), entry().exposure()), ({}, {}))

    def test_every_shipped_entry_passes_the_check_it_would_meet_at_promotion(self):
        for shipped in Skill(SKILL).playbook.entries():
            self.assertEqual(shipped.exposure(), {}, shipped.id)


class PlaybookTest(Case):
    def test_put_get_select_remove_and_index(self):
        book = Playbook(self.root / "book")
        self.assertEqual((book.entries(), book.get("x")), ([], None))
        self.assertIn("No entries yet.", book.index())
        book.put(entry())
        book.put(entry(id="outer-tip", title="Watch first", audience="outer", since="0.2.0"))
        book.put(entry(id="pol", title="Policy", kind="policy", tags=["pr"]))
        self.assertEqual(book.get("plain-commands").title, "Run plain commands")
        self.assertEqual([e.id for e in book.select("inner", [], "claude")], ["plain-commands"])
        self.assertEqual([e.id for e in book.select("inner", ["pr"], "claude")], ["plain-commands", "pol"])
        index = book.index_path.read_text()
        self.assertIn("## Inner agent: tip", index)
        self.assertIn("| [outer-tip](entries/outer-tip.md) | Watch first | always | any | 0.2.0 |", index)
        self.assertIn("| unreleased |", index)
        self.assertEqual(book.lint(), [])
        book.remove("pol")
        book.remove("pol")
        self.assertNotIn("pol", book.index_path.read_text())
        with self.assertRaisesRegex(ValueError, "at least one tag"):
            book.put(entry(tags=[]))

    def test_lint_finds_disorder(self):
        book = Playbook(self.root / "book")
        book.put(entry())
        book.index_path.write_text("stale")
        self.assertEqual(book.lint(), ["INDEX.md is stale: run `autopilot playbook index`"])
        book.index_path.unlink()
        self.assertEqual(len(book.lint()), 1)
        (book.root / "entries" / "broken.md").write_text("nope")
        (book.root / "entries" / "renamed.md").write_text(entry().dump())
        (book.root / "entries" / "tool.md").write_text(
            entry(id="tool", kind="script", script="scripts/tool.py").dump())
        (book.root / "entries" / "extra.md").write_text("---\nid: e\ntitle: t\nbody: x\n---\n")
        problems = "\n".join(book.lint())
        for expected in ("broken.md: entry has no front matter", "renamed.md: file name does not match",
                         "tool: scripts/tool.py is missing", "extra.md: unexpected front matter"):
            self.assertIn(expected, problems)
        self.assertNotIn("stale", problems)


class LessonBookTest(Case):
    def sight(self, task_id, status, at, key="plain-commands", revision=None):
        lessons = LessonBook(self.home)
        try:
            task = Task.load(self.home, task_id)
        except KeyError:
            task = Task.create(self.home, task_id, at, task_id)
        task.obstacles.sight(key, status, 1, at, title="T",
                             revision=lessons.revision(key) if revision is None else revision)
        task.save()

    def test_validation_needs_two_tasks_and_no_relapse(self):
        lessons = LessonBook(self.home)
        self.assertEqual((lessons.revision("plain-commands"), lessons.verdict("plain-commands").reason),
                         ("", "no candidate lesson"))
        lessons.candidates.put(entry())
        revision = lessons.revision("plain-commands")
        self.assertEqual(lessons.verdict("plain-commands").reason,
                         "revision %s avoided in 0 task(s); needs 2" % revision)
        self.sight("a", BLOCKED, 10)
        self.sight("a", AVOIDED, 20, key="other")
        self.sight("b", AVOIDED, 30)
        first = lessons.verdict("plain-commands")
        self.assertEqual((first.validated, first.avoided_in, first.hit_in), (False, ("b",), ("a",)))
        self.sight("c", AVOIDED, 40)
        validated = lessons.verdict("plain-commands")
        self.assertTrue(validated.validated)
        self.assertEqual(validated.reason, "avoided in 2 tasks with no relapse")
        self.sight("d", BLOCKED, 50)
        relapse = lessons.verdict("plain-commands")
        self.assertEqual((relapse.validated, relapse.reason), (False, "hit again in d after it was first avoided"))
        self.assertEqual([s["task"] for s in lessons.sightings("plain-commands")], ["a", "b", "c", "d"])

    def test_a_revised_lesson_does_not_inherit_the_evidence_of_its_predecessor(self):
        lessons = LessonBook(self.home)
        lessons.candidates.put(entry())
        self.sight("a", AVOIDED, 10)
        self.sight("b", AVOIDED, 20)
        self.sight("c", AVOIDED, 30, revision="")
        self.assertTrue(lessons.verdict("plain-commands").validated)
        lessons.candidates.put(entry(body="A different, untested instruction."))
        revised = lessons.verdict("plain-commands")
        self.assertEqual((revised.validated, revised.avoided_in), (False, ()))
        self.assertIn("avoided in 0 task(s); needs 2", revised.reason)
        lessons.candidates.put(entry())
        self.assertTrue(lessons.verdict("plain-commands").validated)


def make_skill(root, version="0.3.1"):
    skill_dir = root / "skills" / "autopilot"
    (skill_dir / "playbook").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        '---\nname: autopilot\ndescription: d\nmetadata:\n  version: "%s"\n'
        '  repository: https://github.com/o/autopilot\n---\n# Body\n' % version)
    (skill_dir / "CHANGELOG.md").write_text("# Changelog\n\n## [%s] - 2026-01-01\n\n### Added\n\n- First.\n" % version)
    skill = Skill(skill_dir)
    skill.playbook.write_index()
    return skill


class SkillTest(Case):
    def test_the_shipped_skill_is_well_organised(self):
        self.assertEqual(Skill(SKILL).lint(), [])

    def test_the_plain_commands_tip_is_one_paragraph_with_its_patterns_as_they_were(self):
        """It states a rule and one remedy; whether the rule covers a command form is for a
        reader to judge (references/compounding.md keeps the forms on record), not for a test."""
        tip = Skill(SKILL).playbook.get("plain-commands")
        self.assertEqual((tip.applies, tip.detect),
                         ("(Ran|Running) [0-9]+ shell commands?",
                          "cannot analyze asks the person|manual approval required|requires approval"))
        self.assertEqual((tip.kind, tip.audience, tip.tags, tip.agents), ("tip", "inner", ["always"], ["claude"]))
        self.assertNotIn("\n", tip.body.strip())
        self.assertEqual(tip.summary, tip.body.strip())
        self.assertTrue(tip.body.startswith("Run one plain command per call from the working directory: "))
        self.assertEqual(tip.body.count("goes one way"), 1)
        self.assertIn("write one journal line naming the form and the checker's reason", tip.body)

    def test_the_shipped_scripts_are_entries_with_a_script_a_test_and_usage(self):
        scripts = {entry.id: entry for entry in Skill(SKILL).playbook.entries() if entry.kind == "script"}
        self.assertEqual({key: (entry.script, entry.audience, entry.tags, entry.agents)
                          for key, entry in scripts.items()},
                         {"autopilot-sandbox": ("scripts/autopilot_sandbox.py", "inner", ["changes-autopilot"], []),
                          "gh-fields": ("scripts/gh_fields.py", "inner", ["always"], []),
                          "lesson-audit": ("scripts/lesson_audit.py", "outer", ["retrospective"], [])})
        index = (SKILL / "playbook" / "INDEX.md").read_text(encoding="utf-8")
        for key, entry in scripts.items():
            source = (SKILL / "playbook" / entry.script).read_text(encoding="utf-8")
            self.assertIn("usage: python3 %s " % entry.script.split("/")[1], source)
            self.assertTrue((SKILL.parents[1] / "tests" / "playbook" / ("test_" + entry.script.split("/")[1]))
                            .is_file())
            self.assertIn("| [%s](entries/%s.md) | %s |" % (key, key, entry.title), index)

    def test_version_and_repository_come_from_the_manifest(self):
        skill = make_skill(self.root)
        self.assertEqual((skill.version, skill.repository), ("0.3.1", "https://github.com/o/autopilot"))
        self.assertEqual(skill.repo_root, self.root)

    def test_changes_are_described_under_unreleased(self):
        skill = make_skill(self.root)
        self.assertEqual((skill.notes("Unreleased"), skill.next_version()), ("", ""))
        skill.record("Added", ["One.", "Two."])
        text = skill.changelog.read_text()
        self.assertLess(text.index("## [Unreleased]"), text.index("## [0.3.1]"))
        skill.record("Added", ["Three."])
        skill.record("Fixed", ["A bug."])
        self.assertEqual(skill.notes("Unreleased"),
                         "### Added\n\n- One.\n- Two.\n- Three.\n\n### Fixed\n\n- A bug.")
        self.assertEqual(skill.notes("0.3.1"), "### Added\n\n- First.")
        self.assertEqual(skill.notes("9.9.9"), "")
        self.assertIn("- A bug.\n\n## [0.3.1]", skill.changelog.read_text())
        self.assertEqual((skill.version, skill.lint()), ("0.3.1", []))
        skill.changelog.write_text("# Changelog\n")
        skill.record("Added", ["x"])
        skill.record("Changed", ["y"])
        self.assertTrue(skill.changelog.read_text().endswith("### Added\n\n- x\n\n### Changed\n\n- y\n"))
        skill.changelog.unlink()
        self.assertEqual(skill.notes("Unreleased"), "")

    def test_the_next_version_follows_from_what_is_unreleased(self):
        cases = (("Fixed", "0.3.1", "0.3.2"), ("Changed", "1.2.3", "1.2.4"), ("Added", "0.3.1", "0.4.0"),
                 ("Added", "0.0.0", "0.1.0"), ("Removed", "0.3.1", "0.4.0"), ("Removed", "1.2.3", "2.0.0"))
        for index, (heading, current, expected) in enumerate(cases):
            skill = make_skill(self.root / str(index), current)
            skill.record(heading, ["Something."])
            self.assertEqual(skill.next_version(), expected, (heading, current))
        breaking = make_skill(self.root / "breaking", "1.0.0")
        breaking.record("Changed", ["BREAKING: the launch command moved."])
        self.assertEqual(breaking.next_version(), "2.0.0")

    def test_release_stamps_the_version_everywhere_at_once(self):
        skill = make_skill(self.root)
        self.assertEqual((skill.release("2026-04-04"), skill.version), ("", "0.3.1"))
        skill.promote(entry(), ["task-a"])
        skill.playbook.put(entry(id="older", title="Older", since="0.2.0"))
        self.assertEqual(skill.release("2026-04-04"), "0.4.0")
        self.assertEqual(skill.version, "0.4.0")
        self.assertIn('  version: "0.4.0"\n', skill.manifest.read_text())
        self.assertIn("## [0.4.0] - 2026-04-04\n\n### Added", skill.changelog.read_text())
        self.assertNotIn("Unreleased", skill.changelog.read_text())
        self.assertEqual((skill.playbook.get("plain-commands").since, skill.playbook.get("older").since),
                         ("0.4.0", "0.2.0"))
        self.assertIn("| 0.4.0 |", skill.playbook.index_path.read_text())
        self.assertEqual((skill.lint(), skill.release("2026-04-05")), ([], ""))

    def test_a_pull_request_must_not_change_the_version(self):
        skill = make_skill(self.root)
        self.assertEqual(skill.version_change(skill.manifest.read_text()), "")
        changed = skill.version_change(skill.manifest.read_text().replace("0.3.1", "0.3.0"))
        self.assertIn("declares version 0.3.1 but the base branch has 0.3.0", changed)
        self.assertIn("base branch has 0.0.0", skill.version_change(""))
        self.assertIn("base branch has 0.0.0", skill.version_change("no front matter"))
        self.assertEqual(make_skill(self.root / "new", "0.0.0").version_change(""), "")

    def test_promote_adds_then_updates_without_touching_the_version(self):
        skill = make_skill(self.root)
        skill.promote(entry(), ["task-b", "task-a"])
        stored = skill.playbook.get("plain-commands")
        self.assertEqual((stored.since, stored.evidence, skill.version), ("", ["task-a", "task-b"], "0.3.1"))
        self.assertIn("Playbook: Run plain commands (`plain-commands`, inner tip), validated in task-b, task-a.",
                      skill.notes("Unreleased"))
        self.assertIn("| unreleased |", skill.playbook.index_path.read_text())
        self.assertEqual(skill.lint(), [])
        skill.release("2026-03-03")
        skill.promote(entry(body="Sharper wording."), [])
        self.assertEqual((skill.playbook.get("plain-commands").since, skill.version), ("0.4.0", "0.4.0"))
        self.assertEqual(skill.notes("Unreleased"),
                         "### Changed\n\n- Playbook: Run plain commands (`plain-commands`, inner tip), "
                         "validated in review.")
        self.assertEqual(skill.next_version(), "0.4.1")

    def test_promote_script_ships_with_its_test(self):
        skill = make_skill(self.root)
        script, test = self.root / "tool.py", self.root / "test_tool.py"
        script.write_text("VALUE = 1\n")
        test.write_text("# test\n")
        tool = entry(id="tool", kind="script", script="scripts/tool.py")
        with self.assertRaisesRegex(ValueError, "together with its source and its test"):
            skill.promote(tool, [])
        skill.promote(tool, ["t"], script=script, test=test)
        self.assertEqual((skill.root / "playbook" / "scripts" / "tool.py").read_text(), "VALUE = 1\n")
        self.assertTrue((self.root / "tests" / "playbook" / "test_tool.py").exists())
        self.assertEqual(skill.lint(), [])
        (self.root / "tests" / "playbook" / "test_tool.py").unlink()
        self.assertEqual(skill.lint(), ["tool: no test for scripts/tool.py"])

    def test_line_limit_applies_independently_of_byte_size(self):
        skill = make_skill(self.root)
        manifest = skill.manifest.read_bytes()
        skill.manifest.write_bytes(manifest + b"\n" * (200 - len(manifest.splitlines())))
        self.assertEqual(skill.lint(), [])
        with skill.manifest.open("ab") as stream:
            stream.write(b"\n")
        self.assertEqual(skill.lint(), ["SKILL.md has 201 lines (limit 200): move detail into references/ "
                                       "or the playbook"])

    def test_lint_keeps_the_references_readable_in_full(self):
        """A reference an agent is sent to is read with one call of its file tool: the link
        has to lead somewhere, and the file has to fit what that call returns."""
        skill = make_skill(self.root)
        references = skill.root / "references"
        references.mkdir()
        (references / "short.md").write_text("# Short\n\n## One\n\n```\n## not a heading\n[x](gone.md)\n```\n")
        with skill.manifest.open("a") as stream:
            stream.write("[a](references/short.md#one) [b](#body) [c](https://example.com/x.md)\n")
        self.assertEqual(skill.lint(), [])
        with skill.manifest.open("a") as stream:
            stream.write("[d](references/gone.md) [e](references/short.md#two)\n")
        self.assertEqual(skill.lint(), [
            "SKILL.md links to references/gone.md, which does not exist",
            "SKILL.md links to references/short.md#two, and short.md has no such heading"])
        skill.manifest.write_text(skill.manifest.read_text().replace("[d](references/gone.md) ", "")
                                  .replace("#two", "#one"))
        filler = "line\n" * 100
        (references / "plain.md").write_text("# No sections\n" + filler)
        (references / "long.md").write_text(
            "# Long\n\nContents: [One: a `b`](#one-a-b)\n\n## One: a `b`\n" + filler + "## Two\n[up](short.md)\n")
        (references / "AGENTS.md").write_text("# Rules\n" + "x" * 20000)
        self.assertEqual(skill.lint(), [
            "references/AGENTS.md is named like an agent CLI's instruction file, which loads it as one, "
            "cut to its own limit: rename it",
            "references/AGENTS.md has 20008 bytes (limit 20000): one read of a file may return no more, "
            "so split it",
            "references/long.md has more than 100 lines and does not link to these sections before the "
            "first of them: Two"])
        (references / "AGENTS.md").unlink()
        (references / "long.md").write_text(
            (references / "long.md").read_text().replace("(#one-a-b)", "(#one-a-b) [Two](#two)"))
        self.assertEqual(skill.lint(), [])

    def test_lint_guards_the_skill_shape(self):
        skill = make_skill(self.root)
        self.assertEqual(skill.lint(), [])
        skill.manifest.write_text(skill.manifest.read_text().replace("0.3.1", "0.4.0") + "line\n" * 250)
        problems = "\n".join(skill.lint())
        self.assertIn("SKILL.md has", problems)
        self.assertIn("SKILL.md declares version 0.4.0 but the latest release in CHANGELOG.md is 0.3.1", problems)
        skill.changelog.unlink()
        self.assertIn("latest release in CHANGELOG.md is 0.0.0", "\n".join(skill.lint()))
        skill.manifest.write_text("---\nname: autopilot\n---\n")
        self.assertEqual(skill.repository, "")
        self.assertEqual(skill.lint(), ["%s declares no metadata.version" % skill.manifest])
        skill.manifest.write_text("no front matter")
        with self.assertRaisesRegex(ValueError, "no front matter"):
            skill.version


class OriginTest(Case):
    def upstream(self):
        git = Runner()
        source = self.root / "upstream"
        make_skill(source)
        for args in (["init", "-q", "-b", "trunk"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init"]):
            git.run(["git", "-C", str(source)] + args, check=True)
        return git, source

    def test_sync_clones_then_updates_and_commits_write_backs(self):
        git, source = self.upstream()
        self.assertIsNone(Origin.local_skill(self.home, str(source)))
        self.assertIsNone(Origin.local_skill(self.home, ""))
        origin = Origin(self.home, git, str(source))
        skill = origin.sync()
        self.assertEqual(skill.root, self.home.repository("local", "upstream") / "skills" / "autopilot")
        self.assertEqual(Origin.local_skill(self.home, str(source)).version, "0.3.1")
        self.assertEqual(origin.sync().version, "0.3.1")
        for key, value in (("user.name", "t"), ("user.email", "t@t")):
            git.run(["git", "-C", str(skill.repo_root), "config", key, value], check=True)
        root = ["git", "-C", str(skill.repo_root)]
        self.assertFalse(origin.commit(skill, "nothing", "playbook/plain-commands"))
        git.run(root + ["switch", "-q", "trunk"], check=True)
        skill.promote(entry(), ["a", "b"])
        (skill.repo_root / "unrelated.txt").write_text("not part of the write-back")
        self.assertTrue(origin.commit(skill, "feat(playbook): add plain-commands", "playbook/plain-commands"))
        self.assertEqual(git.run(root + ["rev-parse", "--abbrev-ref", "HEAD"]).out.strip(), "playbook/plain-commands")
        self.assertIn("add plain-commands", git.run(root + ["log", "--oneline", "-1"]).out)
        self.assertNotIn("add plain-commands", git.run(root + ["log", "--oneline", "-1", "trunk"]).out)
        changed = git.run(root + ["show", "--name-only", "--format=", "HEAD"]).out.split()
        self.assertEqual(sorted(changed), ["skills/autopilot/CHANGELOG.md", "skills/autopilot/playbook/INDEX.md",
                                           "skills/autopilot/playbook/entries/plain-commands.md"])
        (skill.repo_root / "tests" / "playbook").mkdir(parents=True)
        (skill.repo_root / "tests" / "playbook" / "test_tool.py").write_text("# t\n")
        self.assertTrue(origin.commit(skill, "test", "playbook/plain-commands"))
        self.assertEqual(origin.sync().version, "0.3.1")

    def test_the_own_clone_and_a_tasks_clone_are_one_repository_and_neither_disturbs_the_other(self):
        """Real git.  A task clones the skill's repository and works in a worktree; then the
        skill's own operations (sync, a write-back, a sync that replays it) run in that same
        clone.  The task's files, branch and unpushed commit are as they were."""
        git, source = self.upstream()
        shared = SharedRepository(self.home, git, str(source))
        clone = shared.sync()
        for key, value in (("user.name", "t"), ("user.email", "t@t")):
            git.run(["git", "-C", str(clone), "config", key, value], check=True)
        tree = shared.worktree("t1", "autopilot/t1")

        def said(where, *args):
            return git.run(["git", "-C", str(where)] + list(args), check=True).out.strip()

        (tree / "done.txt").write_text("committed, not pushed")
        said(tree, "add", "done.txt")
        said(tree, "commit", "-q", "-m", "work of t1")
        (tree / "wip.txt").write_text("not committed")
        (tree / "staged.txt").write_text("in the index")
        said(tree, "add", "staged.txt")
        unpushed = said(tree, "rev-parse", "HEAD")

        def the_task_is_untouched():
            self.assertEqual(said(tree, "rev-parse", "--abbrev-ref", "HEAD"), "autopilot/t1")
            self.assertEqual(said(clone, "rev-parse", "autopilot/t1"), unpushed)
            self.assertEqual(said(tree, "status", "--porcelain"), "A  staged.txt\n?? wip.txt")
            self.assertEqual((tree / "wip.txt").read_text(), "not committed")
            self.assertEqual(said(tree, "log", "--format=%s", "-1"), "work of t1")
            self.assertIn(str(tree), said(clone, "worktree", "list"))

        origin = Origin(self.home, git, str(source))
        skill = origin.sync()
        self.assertEqual(skill.repo_root, clone, "the skill's own clone is the task's shared clone")
        self.assertEqual(Origin.path(self.home, str(source)), shared.path)
        self.assertEqual([path.name for path in (self.home.data / "repositories" / "local").iterdir()], ["upstream"],
                         "one remote, one clone")
        the_task_is_untouched()
        skill.promote(entry(), ["a", "b"])
        self.assertTrue(origin.commit(skill, "feat(playbook): add plain-commands", "playbook/plain-commands"))
        the_task_is_untouched()
        (source / "later.txt").write_text("upstream moved on")
        said(source, "add", "later.txt")
        said(source, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "later")
        pending = said(clone, "rev-parse", "playbook/plain-commands")
        self.assertEqual(origin.held(skill, "playbook/plain-commands"), "", "the clone's own checkout is no holder")
        origin.sync()  # replays the write-back on the new default branch: that one branch is rewritten
        shared.sync()  # the next task's fetch, with --prune
        the_task_is_untouched()
        self.assertNotEqual(said(clone, "rev-parse", "playbook/plain-commands"), pending)
        self.assertEqual(said(clone, "diff", "--name-only", "origin/trunk", "playbook/plain-commands").split(),
                         ["skills/autopilot/CHANGELOG.md", "skills/autopilot/playbook/INDEX.md",
                          "skills/autopilot/playbook/entries/plain-commands.md"],
                         "the unpushed write-back survived the replay whole")
        self.assertEqual(said(clone, "rev-parse", "--abbrev-ref", "HEAD"), "playbook/plain-commands")
        self.assertEqual(said(clone, "log", "--format=%s", "-2"), "feat(playbook): add plain-commands\nlater")
        self.assertNotIn("later", said(clone, "log", "--format=%s", "autopilot/t1"))
        # a branch that a task's worktree holds is refused as a write-back branch, not taken from it
        self.assertEqual(origin.held(skill, "autopilot/t1"), str(tree))
        self.assertEqual(origin.held(skill, "nobody/has-this"), "")
        with self.assertRaises(CommandError):
            origin.commit(skill, "x", "autopilot/t1")
        the_task_is_untouched()
        self.assertEqual(said(clone, "status", "--porcelain"), "", "the refusal left the shared checkout as it was")
        self.assertEqual(said(clone, "rev-parse", "--abbrev-ref", "HEAD"), "playbook/plain-commands")
        # a task that starts now branches from the default branch, not from the write-back the clone sits on
        second = shared.worktree("t2", "autopilot/t2")
        self.assertEqual(said(second, "rev-parse", "HEAD"), said(clone, "rev-parse", "origin/trunk"))
        shared.remove_worktree("t2")
        the_task_is_untouched()
        self.assertEqual(said(clone, "log", "--format=%s", "-1", "playbook/plain-commands"),
                         "feat(playbook): add plain-commands")
        self.assertEqual(sorted(path.name for path in self.home.data.iterdir()), ["repositories", "worktrees"])
        self.assertEqual([path.name for path in self.home.data.parent.iterdir()], ["autopilot"],
                         "one directory of autopilot's below the data base")

    def test_sync_refuses_a_foreign_clone(self):
        git, source = self.upstream()
        other = self.clone_of(str(source))
        other.mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, r"holds a different repository \(none\)"):
            Origin(self.home, git, str(source)).sync()
        shutil.rmtree(other)
        git.run(["git", "clone", "-q", str(source), str(other)], check=True)
        git.run(["git", "-C", str(other), "remote", "set-url", "origin", "git@github.com:else/where.git"], check=True)
        with self.assertRaisesRegex(RuntimeError, "git@github.com:else/where.git"):
            Origin(self.home, git, str(source)).sync()

    def test_sync_needs_a_repository_and_a_default_branch(self):
        with self.assertRaisesRegex(RuntimeError, "no metadata.repository"):
            Origin(self.home, self.runner, "").sync()
        self.runner.on(["git", "ls-remote"], Result(0, "abc\tHEAD\n"))
        with self.assertRaisesRegex(RuntimeError, "default branch"):
            Origin(self.home, self.runner, "https://x/y").sync()

    def test_remote_urls_compare_by_identity(self):
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/main\tHEAD\n"))
        self.runner.on(["git", "-C"], Result(0, "git@GitHub.com:o/autopilot.git\n"))
        self.home.repository("o", "autopilot").mkdir(parents=True)
        skill = Origin(self.home, self.runner, "https://github.com/o/autopilot").sync()
        self.assertEqual(skill.root, self.home.repository("o", "autopilot") / "skills" / "autopilot")
        self.assertIn("pull", self.runner.calls[-1][0])

    def github(self, push="true"):
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/main\tHEAD\n"))
        self.runner.on(["gh", "api", "repos/o/autopilot"], Result(0, push + "\n"))
        self.runner.on(["gh", "pr", "create"], Result(0, "https://github.com/o/autopilot/pull/9\n"))
        skill = make_skill(self.root)
        return skill, Origin(self.home, self.runner, skill.repository)

    def test_a_write_back_is_contributed_as_a_pull_request_from_its_branch(self):
        skill, origin = self.github()
        self.runner.on(["gh", "pr", "view"], Result(1, "", "no pull requests found"))
        self.assertTrue(origin.can_push())
        outcome = origin.contribute(skill, "playbook/plain", "title", "body")
        self.assertEqual(outcome, Contribution("playbook/plain", "open", "https://github.com/o/autopilot/pull/9"))
        self.assertEqual(outcome.line(), "open https://github.com/o/autopilot/pull/9")
        self.assertEqual(self.runner.argvs("git", "-C", str(self.root), "push")[0][-3:],
                         ["-u", "origin", "playbook/plain"])
        self.assertEqual(self.runner.argvs("gh", "pr", "create")[0][3:5], ["--head", "playbook/plain"])

    def test_without_push_access_the_write_back_stays_local_and_is_never_forked(self):
        skill, origin = self.github(push="false")
        self.assertFalse(origin.can_push())
        outcome = origin.contribute(skill, "playbook/plain", "title", "body")
        self.assertEqual((outcome.state, outcome.line()),
                         ("local", "local no push access to https://github.com/o/autopilot"))
        self.assertEqual(self.runner.argvs("git", "-C", str(self.root), "push"), [])
        self.assertEqual(self.runner.argvs("gh", "repo", "fork"), [])
        self.runner.on(["gh", "api", "repos/o/autopilot"], Result(1, "", "HTTP 404"))
        self.assertFalse(origin.can_push())
        self.assertFalse(Origin(self.home, self.runner, "https://gitlab.example/o/autopilot").can_push())
        self.assertFalse(Origin(self.home, self.runner, str(self.root)).can_push())

    def test_nothing_is_ever_pushed_from_the_default_branch(self):
        skill, origin = self.github()
        with self.assertRaisesRegex(RuntimeError, "through a pull request from its own branch, never from main"):
            origin.contribute(skill, "main", "title", "body")
        self.assertEqual(self.runner.argvs("git", "-C", str(self.root), "push"), [])

    def test_each_step_of_a_contribution_is_its_own_outcome(self):
        skill, origin = self.github()
        self.runner.on(["gh", "pr", "view"], Result(1, "", "no pull requests found"))
        self.runner.on(["git", "-C", str(self.root), "push"], Result(1, "", "denied by a branch rule"))
        refused = origin.contribute(skill, "playbook/plain", "title", "body")
        self.assertEqual((refused.state, refused.detail), ("local", "push failed: denied by a branch rule"))
        self.runner.on(["git", "-C", str(self.root), "push"], Result(0))
        self.runner.on(["gh", "pr", "create"], Result(1, "", "rate limited"))
        half = origin.contribute(skill, "playbook/plain", "title", "body")
        self.assertEqual((half.state, half.detail),
                         ("pushed", "branch published, pull request not opened: rate limited"))
        self.assertEqual(half.line(), "pushed branch published, pull request not opened: rate limited")
        self.assertEqual(Contribution("b", "local").line(), "local b")

    def test_a_retry_reuses_the_pull_request_that_already_exists(self):
        skill, origin = self.github()
        self.runner.on(["gh", "pr", "view"], Result(0, '{"url": "https://github.com/o/autopilot/pull/4", '
                                                       '"state": "MERGED"}'))
        outcome = origin.contribute(skill, "playbook/plain", "title", "body")
        self.assertEqual(outcome, Contribution("playbook/plain", "merged", "https://github.com/o/autopilot/pull/4"))
        self.assertEqual(self.runner.argvs("gh", "pr", "create"), [])

    def test_contributions_are_recorded_per_lesson(self):
        records = Contributions(self.home)
        self.assertEqual(records.all(), {})
        records.record("plain", "feat(playbook): add plain", "body",
                       Contribution("playbook/plain", "pushed", detail="d"))
        records.record("plain", "feat(playbook): add plain", "body", Contribution("playbook/plain", "open", "u"))
        records.record("other", "t", "b", Contribution("playbook/other", "local"))
        self.assertEqual(records.all()["plain"], {"title": "feat(playbook): add plain", "body": "body",
                                                  "branch": "playbook/plain", "state": "open", "url": "u",
                                                  "detail": ""})
        self.assertEqual(sorted(Contributions(self.home).all()), ["other", "plain"])
