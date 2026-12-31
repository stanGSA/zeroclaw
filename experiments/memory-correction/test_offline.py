"""Offline checks of the opt-in boundary and report arithmetic."""

import io
import json
import os
import unittest
from unittest.mock import patch

from grading import ratio, wilson
from run import order

from gateway import endpoint, forward


class BoundaryTests(unittest.TestCase):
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
