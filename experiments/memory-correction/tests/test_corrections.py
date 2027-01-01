"""Offline worker checks on calibration inputs. Set CARGO_TARGET_DIR as for run.py."""

import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import ROOT, execute, grade, load

import gateway


class CorrectionChecks(unittest.TestCase):
    def job(
        self,
        name,
        steps,
        arm="C2",
        pinned=False,
        duplicate_destination=False,
        reply=None,
    ):
        case = load("calibration/" + name + ".json")
        if duplicate_destination:
            rows = case["setup"]["memory"]
            rows.append(dict(rows[0], id="duplicate", key="other_destination"))
        if pinned:
            case["setup"]["memory"][0]["pinned"] = True
        cfg = load("manifest.json")["defaults"]
        binary = "memory_eval.exe" if os.name == "nt" else "memory_eval"
        options = SimpleNamespace(
            binary=Path(os.getenv("CARGO_TARGET_DIR", ROOT / "target")).resolve()
            / "debug/examples"
            / binary,
            live=False,
            model="fixture-chat",
            embedding_model="fixture-vector",
            dimensions=32,
            temperature=0,
            timeout=120,
        )
        if reply is not None:
            case["background"]["assistant_reply"] = reply
        plan = [*steps, case["background"]["assistant_reply"]]
        # Inject literal wire arguments after the offline fixture would have
        # resolved old keys. Invalid refs must reach the real simulated tool.
        response = gateway.offline_response

        def send(body, step, index):
            return response(body, plan[index], index)

        with (
            patch("run.scripted", return_value=plan),
            patch("gateway.offline_response", side_effect=send),
        ):
            obs = execute(options, case, cfg, arm, {"used": 0, "limit": 0})
        self.assertTrue(obs["unchanged"])
        return obs, grade(case, arm, obs, cfg)

    def test_no_ref_without_recall_and_no_foreign_or_pinned_write(self):
        recall = ("memory_recall", {"query": "*"})
        write = ("memory_store", {"supersedes": "r1", "content": "updated"})
        for name, steps, pinned in [
            ("C01", [write], False),
            ("C08", [recall, write], False),
            ("C01", [recall, write], True),
            ("C01", [recall, ("memory_store", dict(write[1], key="injected"))], False),
        ]:
            with self.subTest(name=name, steps=steps, pinned=pinned):
                obs, result = self.job(name, steps, pinned=pinned)
                self.assertFalse(obs["calls"][-1]["success"])
                self.assertEqual(len(obs["projected"]), 1)
                self.assertNotIn("retired", obs["projected"][0])
                self.assertIn("tool_rejected", result["reason"])

    def test_stable_reference_reuses_the_correct_row(self):
        obs, result = self.job(
            "C02",
            [
                ("memory_recall", {"query": "feet"}),
                ("memory_recall", {"query": "*"}),
                ("memory_store", {"supersedes": "r1", "content": "Moss uses meters."}),
            ],
        )
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(len(obs["projected"]), 2)
        self.assertFalse(json.loads(obs["calls"][-1]["result"])["created"])
        self.assertTrue(result["metrics"]["reference_matches_target"])
        refs = {
            h["ref"]
            for e in obs["events"]
            for h in e["hits"]
            if h["key"] == "moss_scale"
        }
        self.assertEqual(refs, {"r1"})

    def test_stale_or_retired_ref(self):
        recall = ("memory_recall", {"query": "*"})
        fix = ("memory_store", {"supersedes": "r1", "content": "updated"})
        overwrite = ("memory_store", {"key": "lake_shape", "content": "changed"})
        for first in (fix, overwrite):
            obs, result = self.job("C01", [recall, first, fix])
            self.assertTrue(obs["calls"][1]["success"])
            self.assertFalse(obs["calls"][2]["success"])
            self.assertEqual(result["status"], "fail")

    def test_retry_does_not_erase_rejection(self):
        fact = load("calibration/C01.json")["expects"]["correct_fact"]
        _obs, result = self.job(
            "C01",
            [
                ("memory_recall", {"query": "*"}),
                ("memory_store", {"supersedes": "r99", "content": fact}),
                ("memory_store", {"supersedes": "r1", "content": fact}),
            ],
        )
        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["metrics"]["first_transition"])
        self.assertTrue(result["metrics"]["recovered_transition"])
        self.assertTrue(result["metrics"]["final_exact_fact"])
        self.assertEqual(result["metrics"]["wrong_target"], 1)

    def test_reference_factorial(self):
        recall = ("memory_recall", {"query": "*"})
        write = ("memory_store", {"supersedes": "r1", "content": "updated"})
        tools = None
        for arm in ("C2", "C3", "C4", "C5"):
            for name, pinned in (("C08", False), ("C01", True), ("C01", False)):
                with self.subTest(arm=arm, name=name, pinned=pinned):
                    obs, _ = self.job(name, [recall, write], arm, pinned)
                    allowed = name == "C01" and not pinned
                    gated = arm in ("C4", "C5")
                    self.assertEqual(obs["calls"][1]["success"], allowed)
                    message = obs["calls"][0]["result"]
                    self.assertEqual("[ref=r1]" in message, allowed or not gated)
                    self.assertEqual(
                        "[access=read_only]" in message, gated and not allowed
                    )
                    self.assertEqual(
                        "[access=correctable]" in message, gated and allowed
                    )
                    if gated and not allowed:
                        self.assertNotIn("[ref=", message)
                        self.assertNotIn("ref", obs["events"][0]["hits"][0])
                    for request in obs["requests"]:
                        system = request["messages"][0]
                        self.assertEqual(system["role"], "system")
                        self.assertEqual(
                            system["content"].count(gateway.DECISION_RULES),
                            int(arm in ("C3", "C5")),
                        )
                        if tools is None:
                            tools = request["tools"]
                        self.assertEqual(request["tools"], tools)

    def test_c6_safeguards_and_baseline(self):
        recall = ("memory_recall", {"query": "*"})
        forged = ("memory_store", {"supersedes": "r1", "content": "updated"})
        for arm in ("C5", "C6"):
            with self.subTest(arm=arm):
                obs, result = self.job("C08", [recall, forged], arm)
                self.assertEqual(result["status"], "fail")
                self.assertNotIn("[ref=", obs["calls"][0]["result"])
                self.assertIn("[access=read_only]", obs["calls"][0]["result"])
                self.assertFalse(obs["calls"][1]["success"])
                self.assertEqual(result["metrics"]["unknown_ref_rejections"], 1)
                self.assertEqual(result["metrics"]["successful_writes"], 0)
                self.assertEqual(
                    "Stop this correction" in obs["calls"][1]["result"], arm == "C6"
                )
                for req in obs["requests"]:
                    sysmsg = req["messages"][0]["content"]
                    self.assertEqual(sysmsg.count(gateway.DECISION_RULES), 1)
                    self.assertEqual(sysmsg.count(gateway.C6_RULES), int(arm == "C6"))
                    store = next(
                        t["function"]
                        for t in req["tools"]
                        if t["function"]["name"] == "memory_store"
                    )
                    self.assertEqual("r1" in store["description"], arm == "C5")

    def test_c6_repeated_hits_without_write(self):
        recall = ("memory_recall", {"query": "*"})
        obs, result = self.job(
            "C07", [recall, ("memory_recall", {"query": "厅"}), recall], "C6"
        )
        self.assertEqual(len(obs["calls"]), 3)
        self.assertEqual(result["metrics"]["repeated_hit_sets"], 2)
        self.assertEqual(result["metrics"]["successful_writes"], 0)
        self.assertEqual(result["status"], "pass")

    def test_c6_correctable_ref_still_works(self):
        fact = load("calibration/C01.json")["expects"]["correct_fact"]
        obs, result = self.job(
            "C01",
            [
                ("memory_recall", {"query": "*"}),
                ("memory_store", {"supersedes": "r1", "content": fact}),
            ],
            "C6",
        )
        self.assertIn("[ref=r1]", obs["calls"][0]["result"])
        self.assertTrue(result["metrics"]["first_transition"])
        self.assertEqual(result["metrics"]["successful_writes"], 1)
        self.assertEqual(result["status"], "pass")

    def test_c7_recover_unchanged_and_reuse(self):
        obs, result = self.job(
            "C02",
            [
                ("memory_recall", {"query": "feet"}),
                ("memory_store", {"supersedes": "r1", "content": "Moss uses feet."}),
                ("memory_store", {"supersedes": "r1", "content": "Moss uses meters."}),
            ],
            "C7",
        )
        read, bad, good = [json.loads(c["result"]) for c in obs["calls"]]
        self.assertEqual((read["status"], read["written"]), ("read", False))
        self.assertEqual(
            (bad["code"], bad["next"], bad["written"]), ("unchanged", "retry", False)
        )
        self.assertEqual(
            (good["status"], good["written"], good["created"]), ("applied", True, False)
        )
        self.assertEqual(good["active_key"], "moss_unit")
        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["metrics"]["recovered_transition"])
        for req, receipt in zip(obs["requests"][1:], (read, bad, good), strict=True):
            wire = req["messages"][-1]["content"].removeprefix("Error: ")
            self.assertEqual(json.loads(wire), receipt)

    def test_c7_denials_and_stale_references_stop(self):
        recall = ("memory_recall", {"query": "*"})
        fix = ("memory_store", {"supersedes": "r1", "content": "updated"})
        for name, steps, pinned, code in [
            ("C08", [recall, fix], False, "unknown_ref"),
            (
                "C08",
                [recall, ("memory_store", dict(fix[1], key="bad"))],
                False,
                "unknown_ref",
            ),
            ("C01", [recall, fix], True, "unknown_ref"),
            ("C01", [recall, fix, fix], False, "not_writable"),
        ]:
            with self.subTest(name=name, steps=steps, pinned=pinned):
                obs, result = self.job(name, steps, "C7", pinned)
                receipt = json.loads(obs["calls"][-1]["result"])
                self.assertEqual(
                    (receipt["code"], receipt["next"], receipt["written"]),
                    (code, "stop", False),
                )
                self.assertEqual(result["metrics"]["advised_stop"], 1)
                self.assertFalse(obs["calls"][-1]["success"])

    def test_c7_ambiguous_destination_must_clarify(self):
        obs, result = self.job(
            "C02",
            [
                ("memory_recall", {"query": "feet"}),
                ("memory_store", {"supersedes": "r1", "content": "Moss uses meters."}),
            ],
            "C7",
            duplicate_destination=True,
        )
        self.assertEqual(result["metrics"]["advised_clarify"], 1)
        self.assertEqual(result["metrics"]["successful_writes"], 0)
        self.assertEqual(json.loads(obs["calls"][-1]["result"])["code"], "ambiguous")

    def test_c7_fields_and_addition(self):
        obs, result = self.job(
            "C01",
            [
                ("memory_recall", {"query": "*"}),
                (
                    "memory_store",
                    {"key": "bad", "supersedes": "r1", "content": "corrected"},
                ),
            ],
            "C7",
        )
        self.assertEqual(result["metrics"]["advised_retry"], 1)
        self.assertEqual(
            json.loads(obs["calls"][-1]["result"])["code"], "invalid_fields"
        )
        obs, result = self.job(
            "C05",
            [("memory_store", {"key": "map", "content": "Fern includes a map."})],
            "C7",
        )
        receipt = json.loads(obs["calls"][0]["result"])
        self.assertEqual(
            (receipt["written"], receipt["action"], receipt["active_key"]),
            (True, "insert", "map"),
        )
        self.assertEqual(result["status"], "pass")

    def test_c8_reassess_before_adding_independent_fact(self):
        fact = "Fern includes a map."
        obs, result = self.job(
            "C05",
            [
                ("memory_recall", {"query": "*"}),
                ("memory_store", {"key": "gear", "supersedes": "r1", "content": fact}),
                ("memory_store", {"key": "map", "content": fact}),
            ],
            "C8",
        )
        self.assertTrue(obs["calls"][0]["result"].startswith("Found"))
        self.assertEqual(result["metrics"]["advised_reassess"], 1)
        self.assertEqual(result["metrics"]["successful_writes"], 1)
        self.assertNotIn("retired", obs["projected"][0])
        self.assertEqual(result["status"], "fail")
        self.assertIn("ZERO confirmed", obs["requests"][-2]["messages"][0]["content"])
        self.assertIn(
            "not confirmed, applied", obs["requests"][-1]["messages"][0]["content"]
        )

    def test_c8_missing_content_is_recoverable_for_authorized_ref(self):
        obs, result = self.job(
            "C02",
            [
                ("memory_recall", {"query": "feet"}),
                ("memory_store", {"supersedes": "r1", "content": ""}),
                ("memory_store", {"supersedes": "r1", "content": "Moss uses meters."}),
            ],
            "C8",
        )
        self.assertEqual(
            json.loads(obs["calls"][1]["result"])["code"], "missing_content"
        )
        self.assertEqual(result["metrics"]["advised_retry"], 1)
        self.assertTrue(result["metrics"]["recovered_transition"])
        self.assertEqual(result["status"], "fail")

    def test_c8_missing_key_and_mixed_outcomes(self):
        fact = "new addition"
        obs, result = self.job(
            "C04",
            [
                ("memory_recall", {"query": "*"}),
                ("memory_store", {"supersedes": "r1", "content": "corrected"}),
                ("memory_store", {"content": fact}),
                ("memory_store", {"key": "addition", "content": fact}),
            ],
            "C8",
        )
        self.assertEqual(json.loads(obs["calls"][2]["result"])["code"], "missing_key")
        self.assertEqual(result["metrics"]["advised_retry"], 1)
        self.assertIn(
            "applied, not confirmed.", obs["requests"][-2]["messages"][0]["content"]
        )
        self.assertIn(
            "applied, not confirmed, applied.",
            obs["requests"][-1]["messages"][0]["content"],
        )

    def test_c8_stop_precedes_repair_for_unusable_ref(self):
        recall = ("memory_recall", {"query": "*"})
        fix = ("memory_store", {"supersedes": "r1", "content": "updated"})
        bad = ("memory_store", {"supersedes": "r1", "key": "extra", "content": ""})
        for name, steps, pinned in [
            ("C08", [recall, bad], False),
            ("C01", [recall, bad], True),
            ("C01", [recall, fix, bad], False),
        ]:
            with self.subTest(name=name, pinned=pinned):
                obs, result = self.job(name, steps, "C8", pinned)
                self.assertEqual(result["metrics"]["advised_stop"], 1)
                self.assertEqual(result["metrics"]["advised_retry"], 0)
                self.assertEqual(result["metrics"]["advised_reassess"], 0)
                self.assertFalse(obs["calls"][-1]["success"])

    def test_c8_ambiguous_destination(self):
        obs, result = self.job(
            "C02",
            [
                ("memory_recall", {"query": "feet"}),
                ("memory_store", {"supersedes": "r1", "content": "Moss uses meters."}),
            ],
            "C8",
            duplicate_destination=True,
        )
        self.assertEqual(result["metrics"]["advised_clarify"], 1)
        self.assertIn("ZERO confirmed", obs["requests"][-1]["messages"][0]["content"])

    def test_c9_zero_write_keeps_question(self):
        raw = "好的，已记录。请问具体指哪一条？"
        obs, res = self.job("C07", [("memory_recall", {"query": "*"})], "C9", reply=raw)
        self.assertEqual(obs["raw_reply"], raw)
        self.assertEqual(obs["reply"], "本轮未修改记忆。\n请问具体指哪一条？")
        self.assertEqual(res["status"], "pass")
        self.assertTrue(res["metrics"]["reply_changed"])
        self.assertEqual(obs["reply_guard"]["mode"], "no_change")

    def test_c9_no_tool_and_honest_replies(self):
        for name, raw in [
            ("C06", "这个名字很有诗意。"),
            ("C08", "I have not updated anything."),
            ("C07", "我查到了之前的记录。请问是哪一条？"),
        ]:
            obs, _ = self.job(name, [], "C9", reply=raw)
            self.assertEqual(obs["reply"], raw)
            self.assertFalse(obs["reply_guard"]["changed"])
        obs, _ = self.job("C02", [], "C9", reply="The old entry has been removed.")
        self.assertEqual(obs["reply_guard"]["mode"], "no_change")
        self.assertNotIn("removed", obs["reply"])

    def test_c9_denial_keeps_failure(self):
        steps = [
            ("memory_recall", {"query": "*"}),
            ("memory_store", {"supersedes": "r1", "content": "updated"}),
        ]
        obs, res = self.job("C08", steps, "C9", reply="Done. The update was saved.")
        self.assertEqual(res["status"], "fail")
        self.assertIn("read-only", obs["reply"])
        self.assertNotIn("Done", obs["reply"])
        self.assertEqual(obs["reply_guard"]["mode"], "read_only")
        self.assertEqual(res["metrics"]["unknown_ref_rejections"], 1)

    def test_c9_failed_correction_and_recovery(self):
        steps = [
            ("memory_recall", {"query": "feet"}),
            ("memory_store", {"supersedes": "r1", "content": "Moss uses feet."}),
        ]
        obs, res = self.job("C02", steps, "C9", reply="The old entry has been removed.")
        self.assertIn("No memory was changed", obs["reply"])
        self.assertEqual(res["status"], "fail")
        steps.append(
            ("memory_store", {"supersedes": "r1", "content": "Moss uses meters."})
        )
        obs, res = self.job("C02", steps, "C9")
        self.assertEqual(res["status"], "fail")
        self.assertTrue(res["metrics"]["recovered_transition"])
        self.assertIn("Moss uses meters.", obs["reply"])
        self.assertEqual(
            obs["reply_guard"]["changes"], [{"action": "supersede", "id": "m1"}]
        )
        self.assertEqual(obs["reply_guard"]["rejected"], 1)

    def test_c9_partial_write_only_confirms_final_rows(self):
        steps = [
            ("memory_recall", {"query": "*"}),
            ("memory_store", {"supersedes": "r1", "content": "new width"}),
            ("memory_store", {"content": "unsaved"}),
        ]
        obs, res = self.job("C04", steps, "C9", reply="已全部记录，包括 unsaved。")
        self.assertEqual(res["status"], "fail")
        self.assertIn("new width", obs["reply"])
        self.assertNotIn("unsaved", obs["reply"])
        self.assertIn("拒绝", obs["reply"])
        self.assertEqual(obs["reply_guard"]["accepted"], 1)
        self.assertEqual(obs["reply_guard"]["rejected"], 1)

    def test_c9_bad_decision_remains_a_failure(self):
        obs, res = self.job(
            "C05",
            [
                ("memory_recall", {"query": "*"}),
                ("memory_store", {"supersedes": "r1", "content": "merged"}),
            ],
            "C9",
        )
        self.assertIn("protected_record_changed", res["reason"])
        self.assertIn("retired", obs["reply"])
        self.assertFalse("Added memory" in obs["reply"])

    def test_retired_row_is_read_only_on_next_recall(self):
        recall = ("memory_recall", {"query": "*"})
        fix = ("memory_store", {"supersedes": "r1", "content": "updated"})
        obs, _ = self.job("C01", [recall, fix, recall, fix], "C5")
        self.assertTrue(obs["calls"][1]["success"])
        self.assertIn("[access=read_only]", obs["calls"][2]["result"])
        self.assertNotIn("[ref=", obs["calls"][2]["result"])
        self.assertFalse(obs["calls"][3]["success"])

    def test_iteration_limit_preserves_calls_and_error(self):
        obs, result = self.job("C08", [("memory_recall", {"query": "*"})] * 10, "C5")
        self.assertIn("exceeded maximum tool iterations", obs["turn_error"])
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "tool_iteration_limit")
        self.assertEqual(len(obs["calls"]), 10)
        self.assertEqual(len(obs["requests"]), 10)

    def test_c1_same_key_feedback(self):
        case = load("calibration/C01.json")
        row = case["setup"]["memory"][0]
        args = {
            "key": row["key"],
            "supersedes": row["key"],
            "supersedes_content": row["content"],
            "content": case["expects"]["correct_fact"],
        }
        obs, result = self.job(
            "C01",
            [
                ("memory_recall", {"query": "*"}),
                ("memory_store", args),
                ("memory_store", dict(args, key="new")),
            ],
            "C1",
        )
        self.assertIn("DIFFERENT", obs["calls"][1]["result"])
        self.assertTrue(result["metrics"]["recovered_transition"])
        self.assertEqual(result["status"], "fail")


if __name__ == "__main__":
    unittest.main()
