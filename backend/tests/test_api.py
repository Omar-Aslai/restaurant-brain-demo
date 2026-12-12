"""The HTTP endpoint, as the chat screen calls it."""

from __future__ import annotations

import unittest
from unittest import mock

from . import __name__ as _setup  # noqa: F401

try:
    from fastapi.testclient import TestClient
except Exception:  # httpx not installed
    TestClient = None

from .fakes import FakeClient, text, tool


@unittest.skipIf(TestClient is None, "pip install httpx to run the HTTP tests")
class Endpoint(unittest.TestCase):
    def setUp(self):
        from app.main import app

        self.client = TestClient(app)

    def test_health(self):
        body = self.client.get("/health").json()
        self.assertEqual(body["data_backend"], "simulated")
        self.assertEqual(body["tools"], 13)

    def test_cors_for_the_frontend(self):
        res = self.client.options("/ask", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"})
        self.assertEqual(res.headers.get("access-control-allow-origin"), "http://localhost:5173")

    def test_placeholder_answer_shape(self):
        body = self.client.post("/ask", json={"question": "hi", "restaurant_id": "demo", "role": "owner"}).json()
        self.assertTrue(body["used_placeholder"])
        self.assertEqual(body["status"], "ok")

    def test_full_answer_keeps_exact_money(self):
        fake = FakeClient(tool(("sales_summary", {"start": "2026-11-23", "end": "2026-11-29"})),
                          text("Revenue last week was $12,050.50."))
        with mock.patch("app.brain.get_client", return_value=fake), \
                mock.patch("app.brain.get_settings") as settings:
            real = __import__("app.config", fromlist=["get_settings"]).get_settings()
            settings.return_value = mock.Mock(wraps=real, has_api_key=True, model="test",
                                              agent_max_steps=5, agent_deadline_seconds=7.5, max_answer_tokens=700,
                                              data_backend="simulated", simulated_today=real.simulated_today)
            res = self.client.post("/ask", json={"question": "What was our total revenue last week?", "role": "owner"})
        self.assertIn('"net_sales": 12050.50', res.text)
        self.assertEqual(res.json()["fn"], "sales_summary")

    def test_empty_question_is_rejected(self):
        self.assertEqual(self.client.post("/ask", json={"question": ""}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
