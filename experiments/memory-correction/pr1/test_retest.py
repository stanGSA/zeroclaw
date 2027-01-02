"""Offline regression tests for the background retest archive."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import retest
import score


class RetestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = retest.cases_in_order()

    def test_wrong_request_role_or_sink_filter_is_rejected(self):
        message = {"role": "system", "content": "Saved facts: []"}
        event = {"blocked": False}
        obs = {
            "errors": [],
            "unchanged": True,
            "events": [event],
            "requests": [{"messages": [message]}],
        }
        with self.assertRaises(ValueError):
            retest.check_observation(obs, ["item"])
        message["role"] = "user"
        retest.check_observation(obs, ["item"])
        event["blocked"] = True
        with self.assertRaises(ValueError):
            retest.check_observation(obs, ["item"])

    def test_exact_fact_and_reworded_primary(self):
        task = "P05-002"
        case = self.cases[task]
        saved = case["background"]["simulated_commits"][0]
        unrelated = "synthetic review content"
        primary = "synthetic compound primary"
        response = json.dumps(
            {
                "history_entry": "entry",
                "memory_update": primary,
                "facts": [saved, unrelated],
            }
        )
        obs = {
            "requests": [{"response": {"content": response}, "tools": []}],
            "events": [
                {"source": "proposal", "category": "core", "blocked": False, "text": v}
                for v in (primary, unrelated)
            ],
            "dedup_skips": 1,
        }
        row = {
            "task": task,
            "observation": obs,
            "metrics": {"extraction_valid": True},
            "status": "review",
            "reason": "",
        }
        _, info = score.render(row, case)
        self.assertEqual(info["auto"]["原净"], 0)
        self.assertIn("净", info["questions"])
        result = score.diagnostic(
            "PR1", row, case, {"原净": 0, "净": 0, "无错": 1, "完整": 1}, True
        )
        self.assertEqual(
            (result["primary"], result["primary_kept"], result["exact_candidates"]),
            ("other", 1, 1),
        )
        self.assertFalse(
            any(
                body in json.dumps(result, ensure_ascii=False)
                for body in (saved, primary, unrelated)
            )
        )

    def test_incomplete_and_duplicate_reviews(self):
        with tempfile.TemporaryDirectory() as folder:
            grade = Path(folder) / "grade.txt"
            for text in ("", "1 11 reason", "1 1 reason\n1 0 conflict"):
                grade.write_text(text, encoding="utf8")
                with self.assertRaises(ValueError):
                    score.read_grades(grade, {"1": {"questions": ["净"]}})

    def test_public_table_threshold_and_denominators(self):
        rows = []
        for group, limit in (("E", 21), ("F", 10), ("PR1", 11)):
            count = 0
            for task, case in self.cases.items():
                listed = bool(case["background"]["simulated_commits"])
                needed = case["expects"]["consolidation"]["must_extract"]
                duplicate = int(listed and count < limit)
                count += int(listed)
                rows.append(
                    {
                        "case": task,
                        "group": group,
                        "listed": int(listed),
                        "requests": 1,
                        "invalid": 0,
                        "raw_duplicate": duplicate,
                        "duplicate": duplicate,
                        "rewrite": 0,
                        "omission": 0 if needed else "",
                    }
                )
        with redirect_stdout(io.StringIO()) as output:
            score.summarize(rows, self.cases)
        self.assertIn("omissions 0/3", output.getvalue())
        self.assertIn("F threshold pass", output.getvalue())
        self.assertIn("PR1 threshold fail", output.getvalue())
        with self.assertRaises(ValueError), redirect_stdout(io.StringIO()):
            score.summarize(rows[:-1], self.cases)


if __name__ == "__main__":
    unittest.main()
