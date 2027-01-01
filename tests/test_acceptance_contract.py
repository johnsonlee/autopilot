import json

from tests.support import Case
from autopilot.acceptance import check_receipt, contract, digest


class AcceptanceContractTest(Case):
    def setUp(self):
        super().setUp()
        self.benchmark = {"kind": "benchmark", "reference": "Comparable product, release 2",
                          "observation": "Open a task without losing the current selection",
                          "adoption": "Deployment data for the target audience",
                          "comparable_because": "The same audience switches active tasks repeatedly"}
        self.floor = {"minimum": "Switch tasks without losing the selection",
                      "comparison": "Repeat task switching with the same long conversations",
                      "deliverable": "reviewed console build", "sources": [self.benchmark]}
        self.raw = json.dumps(self.floor).encode()
        self.review = {"minimum": self.floor["minimum"], "observed": "Selection and draft survived",
                       "exceeds_because": "The user can immediately resume an unfinished reply"}
        self.evidence = "Reviewed the task transition and inspected the draft."
        self.version = digest(b"delivered version")
        self.receipt = {**self.review, "verdict": "exceeds", "contract_sha256": digest(self.raw),
                        "deliverable_sha256": self.version, "evidence_sha256": digest(self.evidence.encode())}

    def test_supervisor_goal_and_dispatched_worker_policy_share_the_review_methods(self):
        from autopilot.prompt import GoalPrompt
        from autopilot.shared_supervisor import GOAL
        prompt = GoalPrompt.compose("deliver", journal="journal", scripts="scripts", autopilot="ap",
                                    acceptance=["the user can complete the workflow"]).render()
        for brief in (prompt, GOAL):
            for method in ("Benchmark", "coverage model", "counterexamples", "SBI", "AAR", "next check",
                           "Always simplify first", "Prune false assumptions",
                           "Solve problems directly", "Never hide an unresolved problem"):
                self.assertIn(method, brief)

    def test_decision_policy_survives_a_file_backed_worker_goal(self):
        from autopilot.prompt import GoalPrompt, file_backed_goal, validate_goal_brief
        body = GoalPrompt.compose("deliver", journal="journal", scripts="scripts", autopilot="ap",
                                  tips=["long background " * 400], pull_request=True,
                                  acceptance=["check the result"]).render()
        goal, sections = validate_goal_brief(body)
        inline = file_backed_goal(goal, sections, "brief.md", 4000)
        self.assertNotIn("long background", inline)
        for brief in (body, inline):
            policy = validate_goal_brief(brief)[1][0]
            for requirement in ("criterion", "observed evidence", "gaps", "recommendation",
                                "Keep working", "only the user"):
                self.assertIn(requirement, policy)

    def test_floor_distinguishes_user_evidence_from_an_industry_benchmark(self):
        self.assertEqual(contract(self.raw), self.floor)
        for missing in ("adoption", "comparable_because", "observation", "reference"):
            source = {k: v for k, v in self.benchmark.items() if k != missing}
            with self.assertRaisesRegex(ValueError, missing):
                contract(json.dumps({**self.floor, "sources": [source]}).encode())
        user = {"kind": "user", "reference": "original instruction", "observation": "Explicit preference"}
        self.assertEqual(contract(json.dumps({**self.floor, "sources": [user]}).encode())["sources"], [user])
        for value in ([], {**self.floor, "sources": []}, {**self.floor, "sources": [{"kind": "guess"}]}):
            with self.assertRaises(ValueError):
                contract(json.dumps(value).encode())

    def test_review_is_bound_to_verified_observation_bar_and_current_revision(self):
        def check(receipt, review=None, version=None):
            check_receipt(self.floor, digest(self.raw), receipt, review or self.review,
                          self.evidence, version or self.version)
        check(self.receipt)
        for field, value in (("contract_sha256", "old"), ("verdict", "meets"), ("observed", "other"),
                             ("evidence_sha256", "wrong")):
            with self.assertRaises(ValueError):
                check({**self.receipt, field: value})
        with self.assertRaisesRegex(ValueError, "revision"):
            check(self.receipt, version=digest(b"new delivery"))
        with self.assertRaisesRegex(ValueError, "quality bar"):
            check(self.receipt, review={**self.review, "minimum": "File exists"})

    def test_operator_adapter_checks_permissions_and_replies(self):
        import stat
        import subprocess
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from autopilot.acceptance import authority, check_adapter

        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_uid=501, st_mode=stat.S_IFREG)):
            with self.assertRaisesRegex(ValueError, "protected"):
                check_adapter(Path("/untrusted"))
        task = SimpleNamespace(id="t", data={"created": 1}, home=self.home)
        with self.assertRaisesRegex(ValueError, "no dispatched quality bar"):
            authority("verify", task, 2)
        task.data["quality_bars"] = {"2": "legacy fingerprint"}
        request = {"operation": "verify", "task": "t", "created": 1, "round": 2,
                   "workspace": str(self.home.root.resolve())}
        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG)), \
                patch("autopilot.acceptance.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps({"request": request}))
            self.assertEqual(authority("verify", task, 2)["request"], request)
            run.return_value.stdout = "{}"
            with self.assertRaisesRegex(ValueError, "match"):
                authority("verify", task, 2)
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, "refused"):
                authority("verify", task, 2)
            run.side_effect = subprocess.TimeoutExpired("verifier", 30)
            with self.assertRaisesRegex(ValueError, "timed out"):
                authority("verify", task, 2)
