from tests.support import ROOT, Case

from autopilot.pr_template import LOCATIONS, PullRequestTemplate
from autopilot.playbook import Case as LessonCase
from autopilot.playbook import Entry

TEMPLATE = """<!-- intro: every section is required -->

## Problem

<!-- What problem does this solve? -->

## Evidence

- [ ] attach a measurement

## Leverage

<!-- check: number -->
<!-- Quantify it. -->
"""

GOOD = """## Problem

Approval prompts stop the inner agent.

## Evidence

Two tasks, no prompt.

## Leverage

About 20 seconds per task.
"""


class PullRequestTemplateTest(Case):
    def test_headings_are_the_required_sections(self):
        template = PullRequestTemplate(TEMPLATE)
        self.assertEqual([(heading, checks) for heading, _, checks in template.sections],
                         [("Problem", []), ("Evidence", []), ("Leverage", ["number"])])
        self.assertEqual(template.problems(GOOD), [])
        self.assertEqual(template.problems(GOOD.replace("## Problem", "##   problem  ") + "\n## Extra\n\nfine"), [])

    def test_every_shortfall_is_named(self):
        template = PullRequestTemplate(TEMPLATE)
        self.assertEqual(template.problems(TEMPLATE), [
            "section `## Problem` says nothing",
            "section `## Evidence` still holds the template's placeholder",
            "section `## Leverage` says nothing"])
        self.assertEqual(template.problems("## Problem\n\nN/A\n\n## Evidence\n\nTBD\n"), [
            "section `## Problem` says nothing", "section `## Evidence` says nothing",
            "section `## Leverage` is missing"])
        self.assertEqual(template.problems(GOOD.replace("About 20 seconds per task.", "It saves a lot of time.")),
                         ["section `## Leverage` needs a number: quantify it"])
        self.assertEqual(template.problems("just a paragraph"), [
            "section `## Problem` is missing", "section `## Evidence` is missing", "section `## Leverage` is missing"])

    def test_the_first_of_two_sections_with_one_heading_counts(self):
        template = PullRequestTemplate("## Problem\n")
        self.assertEqual(template.problems("## Problem\n\nReal.\n\n## Problem\n\n"), [])

    def test_a_template_cannot_ask_for_a_check_that_does_not_exist(self):
        with self.assertRaisesRegex(ValueError, "section `Leverage` asks for unknown check\\(s\\): money"):
            PullRequestTemplate("## Leverage\n<!-- check: money -->\n")

    def test_find_looks_where_github_looks(self):
        self.assertIsNone(PullRequestTemplate.find(self.root))
        for location in reversed(LOCATIONS):
            path = self.root / location
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("## %s\n" % location.replace("/", " "))
        found = PullRequestTemplate.find(self.root)
        self.assertEqual(found.sections[0][0], LOCATIONS[0].replace("/", " "))


class RepositoryTemplateTest(Case):
    """The template this repository ships, and the pull requests the skill writes against it."""

    def setUp(self):
        super().setUp()
        self.template = PullRequestTemplate.find(ROOT)

    def test_it_asks_for_the_case_a_change_has_to_make(self):
        self.assertEqual([heading for heading, _, _ in self.template.sections],
                         ["Problem", "Evidence", "Verification", "Generality", "Compounding leverage", "Produced by"])
        self.assertEqual(dict((heading, checks) for heading, _, checks in self.template.sections)
                         ["Compounding leverage"], ["number"])
        self.assertEqual(len(self.template.problems((ROOT / LOCATIONS[0]).read_text())), 6)

    def lesson(self, **changes):
        values = dict(id="plain-commands", title="Run plain commands", tags=["always"], agents=["claude"],
                      applies="Ran [0-9]+ shell command", detect="requires approval", body="Use plain commands.")
        values.update(changes)
        return Entry(**values)

    AUTHORS = {"a": "claude (model haiku, effort medium)", "b": "claude (model fable, effort medium)",
               "c": "claude (model fable, effort medium)", "d": "claude (model fable, effort medium)"}

    @staticmethod
    def sighting(task, status, revision, cost=0.0):
        return {"task": task, "status": status, "revision": revision, "cost": cost}

    def test_a_lesson_contribution_fills_in_every_section(self):
        sightings = (self.sighting("a", "blocked", "", 20.0), self.sighting("a", "blocked", "", 15.0),
                     self.sighting("b", "avoided", "rev-2"), self.sighting("c", "avoided", "rev-2"))
        body = LessonCase(self.lesson(), "rev-2", sightings).pull_request_body(self.AUTHORS, "", "0.4.0")
        self.assertEqual(self.template.problems(body), [])
        for expected in ("Run plain commands (`plain-commands`). Use plain commands. Before this revision of the "
                         "lesson the obstacle was hit 2 time(s), in `a`: that is the problem it addresses, not "
                         "evidence that it works.",
                         "Counted for revision `rev-2` of the lesson only.",
                         "- Hit with this revision applied: 0 time(s).",
                         "- Avoided with this revision applied: 2 task(s): `b`, `c`.",
                         "recognised by `requires approval` and its situation by `Ran [0-9]+ shell command`",
                         "Applies to claude, for the inner agent, in every task.",
                         "- Measured: 2 hit(s) on record cost 35 seconds in total, about 17 seconds each.",
                         "- Recorded: 2 task(s) avoided it with this revision applied.",
                         "- Estimate: a later task saves about 17 seconds for each hit it avoids, if it meets the "
                         "same situation and the lesson holds there.",
                         "- Not measured: net savings across tasks",
                         "- `b` by claude (model fable, effort medium)", "- Contributed by autopilot 0.4.0."):
            self.assertIn(expected, body)
        self.assertNotIn("without cross-task validation", body)
        self.assertNotIn("- `a` by", body)

    def test_an_earlier_revision_s_avoidances_are_not_evidence_for_the_current_one(self):
        """Revision A was avoided in two tasks; the key now holds revision B, never exercised."""
        sightings = (self.sighting("a", "blocked", "rev-A", 30.0), self.sighting("b", "avoided", "rev-A"),
                     self.sighting("c", "avoided", "rev-A"), self.sighting("d", "blocked", "rev-B", 10.0))
        case = LessonCase(self.lesson(), "rev-B", sightings)
        self.assertEqual(([s["task"] for s in case.evidence], [s["task"] for s in case.history]),
                         (["d"], ["a", "b", "c"]))
        body = case.pull_request_body(self.AUTHORS, "trying the reworded lesson", "0.4.0")
        self.assertEqual(self.template.problems(body), [])
        for expected in ("- Hit with this revision applied: 1 time(s), in `d`.",
                         "- Avoided with this revision applied: 0 task(s).",
                         "- Recorded: 0 task(s) avoided it with this revision applied.",
                         "Before this revision of the lesson the obstacle was hit 1 time(s), in `a`",
                         "- Promoted without cross-task validation: trying the reworded lesson",
                         "- `d` by claude (model fable, effort medium)"):
            self.assertIn(expected, body)
        for stale in ("`b`", "`c`", "saves that again", "every later task"):
            self.assertNotIn(stale, body)

    def test_a_forced_lesson_with_no_history_still_makes_a_complete_case(self):
        forced = LessonCase(self.lesson(agents=[], tags=["pr", "gradle"], detect="", applies=""), "rev-1", ())
        body = forced.pull_request_body({}, "reviewed by hand", "0.4.0")
        self.assertEqual(self.template.problems(body), [])
        for expected in ("- Hit with this revision applied: 0 time(s).",
                         "- Avoided with this revision applied: 0 task(s).",
                         "- Promoted without cross-task validation: reviewed by hand",
                         "It has no screen pattern, so its sightings were reported by supervisors",
                         "Applies to any agent CLI, for the inner agent, in tasks tagged pr, gradle.",
                         "- Measured: 0 hits with a cost are on record.",
                         "- No task has exercised this revision yet."):
            self.assertIn(expected, body)
        self.assertNotIn("Estimate", body)
        self.assertNotIn("Before this revision", body)
        detect_only = LessonCase(self.lesson(applies=""), "rev-1", ()).pull_request_body({}, "", "0.4.0")
        self.assertIn("recognised by `requires approval`. `autopilot lesson list`", detect_only)
