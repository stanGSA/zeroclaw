"""Offline checks of the opt-in boundary and report arithmetic."""

import argparse
import io
import json
import os
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from grading import extraction_facts, grade, ratio, wilson
from run import order, parse_arms, pending, read_journal
from metrics import rates

from gateway import endpoint, forward, write_status


class BoundaryTests(unittest.TestCase):
    def test_arm_names_and_pairing(self):
        arms = ["C", "C1", "C2", "D"]
        self.assertEqual(parse_arms("C,C1,C2,D"), arms)
        self.assertEqual(parse_arms("CC1C2D"), arms)
        self.assertEqual(parse_arms("ABCDEF"), list("ABCDEF"))
        for invalid in ("C10", "C,C,", "", "C1C1", "CD,C2"):
            with self.assertRaises(argparse.ArgumentTypeError):
                parse_arms(invalid)
        arms = ["C2", "C3", "C4", "C5"]
        self.assertEqual(parse_arms("C2C3C4C5"), arms)
        self.assertEqual(parse_arms("C2,C3,C4,C5"), arms)
        plan = list(order(range(8), arms, 1, 12607))
        self.assertEqual(len({(task, arm) for _, task, arm, _ in plan}), 32)
        for arm in arms:
            self.assertEqual(
                sorted(i for _, _, a, i in plan if a == arm), [0, 0, 1, 1, 2, 2, 3, 3]
            )

    def test_c5_c6_pairs(self):
        arms = parse_arms("C5,C6")
        self.assertEqual(arms, ["C5", "C6"])
        self.assertEqual(parse_arms("C5C6"), arms)
        plan = list(order(range(8), arms, 1, 12607))
        self.assertEqual(len({(task, arm) for _, task, arm, _ in plan}), 16)
        for arm in arms:
            self.assertEqual(
                sorted(i for _, _, a, i in plan if a == arm), [0] * 4 + [1] * 4
            )

    def test_c7_comparison(self):
        arms = parse_arms("C5,C6,C7")
        self.assertEqual(arms, ["C5", "C6", "C7"])
        self.assertEqual(parse_arms("C5C6C7"), arms)
        plan = list(order(range(8), arms, 1, 12607))
        self.assertEqual(len({(task, arm) for _, task, arm, _ in plan}), 24)
        for arm in arms:
            self.assertEqual(
                sorted(
                    sum(a == arm and i == pos for _, _, a, i in plan)
                    for pos in range(3)
                ),
                [2, 3, 3],
            )

    def test_c8_comparison(self):
        arms = parse_arms("C5,C6,C7,C8")
        self.assertEqual(arms, ["C5", "C6", "C7", "C8"])
        self.assertEqual(parse_arms("C5C6C7C8"), arms)
        plan = list(order(range(8), arms, 1, 12607))
        self.assertEqual(len({(t, a) for _, t, a, _ in plan}), 32)
        for arm in arms:
            self.assertEqual(
                sorted(i for _, _, a, i in plan if a == arm), [0, 0, 1, 1, 2, 2, 3, 3]
            )

    def test_write_status_is_scoped_to_this_turn_and_real_writes(self):
        def call(tool, ident):
            return {
                "role": "assistant",
                "tool_calls": [{"function": {"name": tool}, "id": ident}],
            }

        def result(ident):
            return {
                "role": "tool",
                "tool_call_id": ident,
                "content": json.dumps(
                    {
                        "status": "applied",
                        "written": True,
                        "active_key": "do not promote",
                    }
                ),
            }

        msgs = [
            call("memory_store", "old"),
            result("old"),
            {"role": "user", "content": "new turn"},
            call("memory_recall", "read"),
            result("read"),
            result("unmatched"),
        ]
        self.assertIn("ZERO", write_status(msgs))
        msgs.extend(
            [
                call("memory_store", "a"),
                result("a"),
                call("memory_store", "b"),
                {"role": "tool", "tool_call_id": "b", "content": "Error: rejected"},
            ]
        )
        self.assertIn("applied, not confirmed", write_status(msgs))
        self.assertNotIn("do not promote", write_status(msgs))

    def test_c9_comparison(self):
        arms = parse_arms("C5,C6,C7,C8,C9")
        self.assertEqual(arms, ["C5", "C6", "C7", "C8", "C9"])
        self.assertEqual(parse_arms("C5C6C7C8C9"), arms)
        plan = list(order(range(8), arms, 1, 12607))
        self.assertEqual(len({(t, a) for _, t, a, _ in plan}), 40)
        for arm in arms:
            self.assertEqual(
                sorted(
                    sum(a == arm and i == pos for _, _, a, i in plan)
                    for pos in range(5)
                ),
                [1, 1, 2, 2, 2],
            )

    def test_extractions(self):
        payload = {"history_entry": "done", "memory_update": None, "facts": ["A"]}
        call = {"name": "extract_consolidation", "arguments": payload}
        for content in [
            json.dumps(payload),
            json.dumps(call),
            f"<tool_call>\\n{json.dumps(call)}\\n</tool_call>",
        ]:
            self.assertEqual(extraction_facts({"content": content}), ["A"])
        native = {
            "tool_calls": [{"function": dict(call, arguments=json.dumps(payload))}]
        }
        self.assertEqual(extraction_facts(native, native=True), ["A"])
        with self.assertRaises(ValueError):
            extraction_facts(native)
        for content in [
            "",
            "null",
            "[]",
            "{}",
            json.dumps(call) * 2,
            json.dumps(dict(call, name="wrong")),
            json.dumps(dict(payload, facts="A")),
            '{"history_entry":"x","memory_update":null,"memory_update":"x"}',
        ]:
            with self.assertRaises(ValueError):
                extraction_facts({"content": content})

    def test_raw_duplicate_survives_filter_and_parse_failure_is_distinct(self):
        case = {
            "setup": {"memory": []},
            "background": {"simulated_commits": ["A"]},
            "expects": {
                "target_memory_ids": [],
                "consolidation": {
                    "should_trigger": True,
                    "must_not_duplicate": ["A"],
                    "must_not_reintroduce": [],
                    "must_extract": [],
                },
            },
        }
        payload = {"history_entry": "done", "memory_update": "A", "facts": []}
        wrapped = json.dumps({"name": "extract_consolidation", "arguments": payload})
        request = {
            "response": {"content": f"<tool_call>{wrapped}</tool_call>"},
            "messages": [{"role": "system", "content": "Saved facts: []"}],
        }
        obs = {
            "trigger": True,
            "duration_ms": 1,
            "requests": [request],
            "embeddings": [],
            "events": [
                {"source": "proposal", "category": "daily"},
                {
                    "source": "proposal",
                    "category": "core",
                    "text": "A",
                    "blocked": True,
                },
            ],
            "unchanged": True,
        }
        result = grade(case, "F", obs, {"search": "bm25"}, True)
        self.assertEqual(result["status"], "review")
        self.assertTrue(result["metrics"]["raw_duplicate"])
        self.assertFalse(result["metrics"]["duplicate"])
        request["response"]["content"] = "not json"
        result = grade(case, "F", obs, {"search": "bm25"}, True)
        self.assertIsNone(result["metrics"]["raw_duplicate"])
        self.assertIn("invalid_extraction", result["reason"])

    def test_missing_budget_prevents_connection(self):
        with patch("http.client.HTTPSConnection") as mock:
            with self.assertRaisesRegex(RuntimeError, "ceiling"):
                forward(
                    "ZEROCLAW_TEST", "chat/completions", {}, {"used": 1, "limit": 1}, 1
                )
            mock.assert_not_called()

    @patch.dict(
        os.environ,
        {
            "ZEROCLAW_TEST_API_KEY": "fixture",
            "ZEROCLAW_TEST_BASE_URL": "https://example.com/v1",
        },
    )
    def test_mock_transport(self):
        budget = {"used": 0, "limit": 1}
        with patch("http.client.HTTPSConnection") as connect:
            conn = connect.return_value
            response = io.BytesIO(b'{"choices":[]}')
            response.status = 200
            conn.getresponse.return_value = response
            result = forward(
                "ZEROCLAW_TEST", "chat/completions", {"model": "fixture"}, budget, 1
            )
            self.assertEqual(result, {"choices": []})
            self.assertEqual(budget["used"], 1)
            method, path, body, headers = conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
            self.assertEqual(json.loads(body), {"model": "fixture"})
            self.assertNotIn("Authorization", json.loads(body))
            self.assertEqual(headers["Authorization"], "Bearer fixture")
            conn.close.assert_called_once()

    def test_untrusted_endpoint(self):
        for url in (
            "http://example.com",
            "https://test@example.com",
            "https://example.com?key=oops",
        ):
            with (
                patch.dict(os.environ, {"ZEROCLAW_TEST_BASE_URL": url}),
                self.assertRaises(ValueError),
            ):
                endpoint("ZEROCLAW_TEST")

    def test_resume_and_environment_retry(self):
        failed = {
            "round": 1,
            "task": "case",
            "arm": "C5",
            "attempt": 1,
            "error_kind": "environment",
        }
        self.assertTrue(pending(None, False))
        self.assertFalse(pending(failed, False))
        self.assertTrue(pending(failed, True))
        self.assertFalse(pending(dict(failed, error_kind="timeout"), True))
        self.assertFalse(pending(dict(failed, attempt=2), True))
        ok = dict(failed, attempt=2, error_kind=None, status="review")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            path.write_bytes(
                (json.dumps(failed) + "\n" + json.dumps(ok) + "\n{").encode()
            )
            self.assertEqual(read_journal(path), {(1, "case", "C5"): ok})
            self.assertTrue(path.read_bytes().endswith(b"\n"))

    def test_formal_denominators(self):
        arms = parse_arms("A,B,C,D,C5,E,F")
        plan = list(order(range(32), arms, 1, 12607))
        self.assertEqual(len({(t, a) for _, t, a, _ in plan}), 224)
        self.assertTrue(
            all(
                4 <= sum(a == k and p == j for _, _, a, p in plan) <= 5
                for k in arms
                for j in range(7)
            )
        )
        rows = [
            {"action": "correct", "status": "error"},
            {
                "action": "correct",
                "status": "review",
                "metrics": {"recalled": True, "hit": True, "visible_hit": False},
            },
            {
                "action": "correct",
                "status": "review",
                "metrics": {
                    "recalled": True,
                    "hit": True,
                    "visible_hit": True,
                    "correction_call": True,
                    "attempts": 2,
                    "exact_proposals": 1,
                },
            },
            {
                "action": "preserve",
                "status": "fail",
                "metrics": {"attempts": 1, "false_replacement": True},
            },
        ]
        out = rates(rows, "C5", True)
        self.assertEqual(out["active_recall"]["rate"], 2 / 3)
        self.assertEqual(out["visible_hit"]["rate"], 1 / 2)
        self.assertEqual(out["correction_call"]["rate"], 1)
        self.assertEqual(out["precision"]["denominator"], 3)
        self.assertIsNone(out["end_to_end"]["rate"])
        self.assertEqual(out["false_replacement"]["rate"], 1)
        self.assertNotIn("exact_body", out)
        for r in rows:
            r.update(success=r["status"] == "review", correct_proposals=0)
        self.assertEqual(rates(rows, "C5", True)["end_to_end"]["rate"], 2 / 3)

    def test_seed_and_rates(self):
        plan = list(order(range(32), "ABCD", 3, 12607))
        self.assertEqual(plan, list(order(range(32), "ABCD", 3, 12607)))
        self.assertNotEqual(plan, list(order(range(32), "ABCD", 3, 0)))
        self.assertIsNone(ratio(0, 0))
        self.assertIsNone(wilson(0, 0))
        self.assertAlmostEqual(wilson(10, 10)[0], 0.72246, places=4)
        self.assertAlmostEqual(wilson(10, 10)[1], 1.0)


if __name__ == "__main__":
    unittest.main()
