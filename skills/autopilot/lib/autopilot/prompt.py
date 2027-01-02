"""The goal prompt handed to the inner agent.

    <goal definition and task description>

    ## Policy
    ## Tips
    ## Acceptance criteria

The agent's goal command (``/goal``) is not part of the rendered text: it is
typed separately at dispatch, because a pasted ``/goal`` is treated as text
rather than as a command.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Sequence, Tuple

GOAL_SECTIONS = ("Policy", "Tips", "Acceptance criteria")


def validate_goal_brief(body: str) -> Tuple[str, Tuple[str, ...]]:
    """Check the dispatched brief against the same headings used by the renderer."""
    headings = "|".join(re.escape(heading) for heading in GOAL_SECTIONS)
    parts = re.split(r"^## (" + headings + r")[ \t]*$", body, flags=re.MULTILINE)
    names = tuple(parts[1::2])
    if names != GOAL_SECTIONS:
        raise ValueError("expected ## Policy, ## Tips, then ## Acceptance criteria")
    objective, *sections = (part.strip() for part in parts[::2])
    for name, content in zip(("objective",) + names, (objective, *sections)):
        if name != "Tips" and not content:
            raise ValueError("empty goal section: " + name)
    return objective, tuple(sections)


def file_backed_goal(objective: str, sections: Sequence[str], path: str, limit: int) -> str:
    """Keep the goal template inline while the full brief lives in a file."""
    reference = f"Read the full task brief at `{path}` before starting."
    policy, tips, acceptance = sections
    outline = "\n\n".join((reference, f"## Policy\n{policy}", f"## Tips\n{tips}".rstrip(),
                            f"## Acceptance criteria\n{acceptance}"))
    if len(outline) > limit:
        outline = "\n\n".join((reference, f"## Policy\n{policy}",
                                "## Tips\n- See Tips in the full brief.",
                                f"## Acceptance criteria\n{acceptance}"))
    if len(outline) > limit:
        raise ValueError("inline Policy and Acceptance criteria cannot fit the configured goal limit; "
                         "move supporting detail to files and reference them in the brief")
    if len(objective) + 2 + len(outline) <= limit:
        return objective + "\n\n" + outline
    return outline


NO_SUBAGENTS = "Do not start native subagents."
SIMPLIFY = ("Always simplify first. Test the premise against the user's goal. Prune false assumptions, "
            "irrelevant work and needless dependencies before tackling the remaining core problem.")
DECISION_POLICY = (
    "For each decision cite the criterion, its source and observed evidence. Show gaps, impact, "
    "recommendation and next action. Keep working to close gaps. Separate readiness from permission. "
    "Promptly raise choices only the user can make, with options and tradeoffs."
)
REVIEW_METHODS = (
    "Solve problems directly. Diagnose and fix in-scope blockers, then verify. Never hide an unresolved problem "
    "behind infrastructure, paperwork or handoffs. Prefer the simplest fix that meets the criteria. "
    "Benchmark widely adopted alternatives when the bar is unclear and derive criteria from observations. "
    "Use a task-specific coverage model throughout. Seek counterexamples in the integrated result and "
    "narrow unsupported claims. Use context and reversible defaults for routine choices. Give actionable SBI feedback "
    "(situation, behavior, impact). After material events use AAR to compare expected and actual results, "
    "explain what to keep or change and name the next check."
)
BASE_POLICIES = (
    SIMPLIFY, REVIEW_METHODS, DECISION_POLICY,
    "Prefer an MCP tool when one fits; when MCP is unavailable fall back to scripts or "
    "direct API calls.",
    "Install missing tools with Homebrew first; ask before using any other installer.",
    "Never print, store, commit or send credentials or PII. Log in only through tools that are "
    "already authenticated; if a secret is needed, stop and write `NEEDS-SECRET: <what for>` "
    "instead of asking for it. Mask PII in any screenshot before saving or sharing it.",
    "Opaque system identifiers the task depends on (UUIDs, device and advertising ids such as "
    "ADID/IDFA, member, account, user, session, order and record ids) are not PII: use them "
    "complete and unmodified wherever the system needs them.",
    "Do not add a `Co-Authored-By` trailer or a session link to a commit message or a pull "
    "request body: neither of the two, in either place. Your CLI may add one by itself, so read "
    "back each commit message and each pull request body you wrote and remove any you find.",
)
JOURNAL_POLICY = ("Keep a journal in {journal}: append one line per milestone, obstacle "
                  "(`OBSTACLE: ...`) and workaround as they happen.")
SCRIPT_POLICY = ("Before writing a script, search for reusable tools with "
                 "`{autopilot} playbook search --dir {work} <keywords>`. Review a match before use. "
                 "Keep new reusable scripts in {scripts}/ with tests. Run them through "
                 "`python3 {scripts}/<name>.py` and record the tool used and result in the journal.")
MEASURE_POLICY = ("Judge a measurement by its effect on a criterion or on actual use, never by the size of a "
                  "number. Run a repeated one through `{autopilot} observe` (`--help` says how) and stop "
                  "repeating one that cannot change a decision.")
# What `observe --help` says: the usage detail stays out of every brief.
OBSERVE_HELP = ("Keep every measurement in a log and print only those that need attention. Let the measuring "
                "script print one JSON object per line with topic, metric, impact, decision and value, and run "
                "it as `observe <log> --task <task> -- <command>` (or give the lines on stdin). impact is none, "
                "material, limit, failure, unknown, recovery or user, judged against the task's criteria; leave "
                "it out when it is not judged, and add priority high or urgent to what must be seen regardless. "
                "Not printed: impact none with decision unchanged, and a repeated material line with the same "
                "decision. Read the log only when a detail is asked for.")
WATCH_CRITERION = ("Keep watching the deliverable until every criterion above holds; "
                   "prove each one with evidence, and demonstrate how the result in actual use exceeds the user's minimum quality bar.")
PR_CRITERION = ("The pull request is a deliverable: keep watching it until it is merged, and "
                "until then keep it clean, up to date with its base, free of conflicts and "
                "unresolved review comments, with every check green, mergeable/deployable. "
                "Check with `{autopilot} pr status <pr>`. An open PR is pending even when ready "
                "and green. Do not merge it yourself unless the "
                "goal says so, and do not enable auto-merge either (`gh pr merge --auto` is "
                "merging): the merge is not your step.")
PR_AUTHOR = ("The pull request description says what produced it: `{author}`, supervised by "
             "autopilot.")
PR_TEMPLATE = ("The pull request description fills in every section of the repository's pull "
               "request template, when it has one: `{autopilot} pr body --file <body>` run in the "
               "repository reports what is missing.")
PR_TIP = "`{autopilot} pr status <pr>` says whether a pull request is clean and, if not, why."
CHECKPOINT_POLICY = (
    "Review checkpoint: your supervisor reviews the deliverable before it is released, and you "
    "wait for that review in one command, not in turns. When the deliverable is ready for review "
    "(a pull request: opened as a draft), write what to review into a file and run "
    "`{autopilot} checkpoint enter --dir {directory} --note-file <file>`, then run "
    "`{autopilot} checkpoint wait --dir {directory}` with the longest timeout your shell tool "
    "allows: the wait ends by itself after 540 seconds, and `--timeout <seconds>` shortens it for "
    "a tool that allows less. If it answers `waiting`, run the same command again and do nothing "
    "else meanwhile: no status message, no polling of your own, no ending of your turn. When it "
    "prints a review, append the acknowledgement line it gives you to the journal, then act on "
    "it: `revise` means make the changes, enter the checkpoint again and wait again; only "
    "`release` lets you take the step the review held back (a pull request: marking it ready). "
    "A timeout, a message that is not a review and your own judgement never release a checkpoint.")
LOAD_TIP = ("This machine is under load ({reasons}): run heavy steps one at a time and cap "
            "parallel workers.")


@dataclass
class GoalPrompt:
    goal: str
    policies: List[str] = field(default_factory=list)
    tips: List[str] = field(default_factory=list)
    acceptance: List[str] = field(default_factory=list)

    @classmethod
    def compose(cls, goal: str, *, journal: str, scripts: str, autopilot: str,
                policies: Sequence[str] = (), tips: Sequence[str] = (),
                acceptance: Sequence[str] = (), pull_request: bool = False,
                allow_subagents: bool = False, load_reasons: Sequence[str] = (),
                author: str = "", checkpoint: str = "") -> "GoalPrompt":
        """Merge the caller's lists with the rules every inner agent gets.

        ``author`` names the CLI, model and effort doing the work, so that a
        pull request it opens can say what produced it.  ``checkpoint`` is
        the task directory of a task whose deliverable waits for the
        supervisor's review before it is released; it adds the protocol for
        that wait.
        """
        if not goal.strip():
            raise ValueError("the goal is empty")
        if not acceptance:
            raise ValueError("at least one quantifiable acceptance criterion is required")
        all_policies = list(policies)
        if not allow_subagents:
            all_policies.append(NO_SUBAGENTS)
        all_policies.extend(BASE_POLICIES)
        if checkpoint:
            all_policies.append(CHECKPOINT_POLICY.format(autopilot=autopilot, directory=checkpoint))
        all_policies.append(SCRIPT_POLICY.format(scripts=scripts, autopilot=autopilot,
                                                 work=shlex.quote(str(Path(scripts).parent))))
        all_policies.append(MEASURE_POLICY.format(autopilot=autopilot))
        all_policies.append(JOURNAL_POLICY.format(journal=journal))
        all_tips = list(tips)
        all_acceptance = list(acceptance) + [WATCH_CRITERION]
        if pull_request:
            all_tips.append(PR_TIP.format(autopilot=autopilot))
            all_acceptance.append(PR_CRITERION.format(autopilot=autopilot))
            all_acceptance.append(PR_TEMPLATE.format(autopilot=autopilot))
            if author:
                all_acceptance.append(PR_AUTHOR.format(author=author))
        if load_reasons:
            all_tips.append(LOAD_TIP.format(reasons="; ".join(load_reasons)))
        return cls(goal.strip(), _unique(all_policies), _unique(all_tips), _unique(all_acceptance))

    def render(self) -> str:
        parts = [self.goal]
        for heading, items in zip(GOAL_SECTIONS, (self.policies, self.tips, self.acceptance)):
            section = "\n".join(["## " + heading, *("- " + item for item in items)])
            parts.append(section)
        return "\n\n".join(parts) + "\n"


def _unique(items: Sequence[str]) -> List[str]:
    seen, result = set(), []
    for item in items:
        text = " ".join(item.split())
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result
