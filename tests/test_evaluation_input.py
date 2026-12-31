from tests.support import Case
from autopilot.evaluation_input import validate


class EvaluationInputTest(Case):
    def test_labels_are_normalized_but_golden_whitespace_matters(self):
        failure = {"approach": "split", "conditions": "quoted comma", "reason": "extra field",
                   "evidence": "fixture-1"}
        golden = {"input": '"a,b",c\n', "expected": "2\n", "evidence": "fixture-1", "reviewer": "QA"}
        data = {"family": " csv ", "difficulty": "simple", "rubric": "fields-v1", "approach": "parse",
                "tools": ["diff", "cut ", " cut"], "failures": [failure], "goldens": [golden]}
        self.assertEqual(validate(data), {**data, "family": "csv", "tools": ["cut", "diff"]})
        self.assertEqual(data["tools"], ["diff", "cut ", " cut"])

    def test_missing_differs_from_zero(self):
        for data in ({"tools": []}, {"cost_usd": 0, "tokens": 0, "usage_source": "local"},
                     {"cost_usd": 0.012, "usage_source": "provider bill"}):
            self.assertEqual(validate(data), data)

    def test_fields_cannot_forge_results_or_invent_a_comparison(self):
        for data in ([], {}, {"first_pass": True}, {"difficulty": "small"}, {"cost_usd": 0},
                     {"tokens": 3, "usage_source": " "}, {"tools": "git"}, {"tools": [1]},
                     {"approach": None}, {"failures": []}, {"failures": ["guess"]},
                     {"goldens": {}}, {"goldens": [{"input": "x", "expected": "y", "evidence": "z"}]},
                     {"failures": [{"approach": "a", "conditions": "b", "reason": "c", "evidence": " "}]}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                validate(data)

    def test_only_measured_finite_nonnegative_numbers(self):
        for key, invalid in (("tokens", (1.0, False, -1, "1")),
                             ("cost_usd", (True, -0.01, None, float("nan"), float("inf"), 10**400))):
            for value in invalid:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    validate({key: value, "usage_source": "bill-1"})

    def test_neither_accept_nor_echo_private_values(self):
        private = "person@example.invalid"
        for data in ({private: 1}, {"tools": [private]},
                     {"goldens": [{"input": "x", "expected": "y", "evidence": "z", "reviewer": private}]}):
            with self.assertRaises(ValueError) as error:
                validate(data)
            self.assertNotIn(private, str(error.exception))
