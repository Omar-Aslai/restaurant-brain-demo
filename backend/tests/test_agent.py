"""The agent loop and the response the chat screen receives, with a scripted fake Claude."""

from __future__ import annotations

import asyncio
import json
import unittest

from . import __name__ as _setup  # noqa: F401
from app import brain
from app.agent import HISTORY_MAX_CHARS, HISTORY_MAX_TURNS, INTERRUPTED, NO_ANSWER, history_messages, run_agent
from app.config import get_settings
from app.contracts import AskRequest, ChatTurn

from .fakes import FakeClient, text, tool

LAST_WEEK = {"start": "2026-11-23", "end": "2026-11-29"}


def ask(client, question="How many orders did we get last week?", role="owner"):
    return asyncio.run(brain.answer(AskRequest(question=question, role=role), client=client))


class Loop(unittest.TestCase):
    def test_tool_then_answer(self):
        client = FakeClient(tool(("sales_summary", LAST_WEEK)), text("You had 786 orders last week (Nov 23 to 29)."))
        res = ask(client)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.answer, "You had 786 orders last week (Nov 23 to 29).")
        self.assertEqual(res.fn, "sales_summary")
        self.assertEqual(res.functions_called, ["sales_summary"])
        self.assertEqual(res.group, "sales")
        self.assertEqual(res.data[0]["orders"], 786)
        self.assertEqual(res.meta.period, "Nov 23 to Nov 29")

        # The second Claude call received the tool result, linked to the tool_use id.
        result_block = client.requests[1]["messages"][-1]["content"][0]
        self.assertEqual(result_block["type"], "tool_result")
        self.assertEqual(result_block["tool_use_id"], "toolu_0")
        self.assertFalse(result_block["is_error"])
        self.assertEqual(json.loads(result_block["content"])["data"][0]["orders"], 786)

    def test_system_prompt_has_concrete_dates(self):
        client = FakeClient(text("Hi!"))
        ask(client, "hello")
        system = client.requests[0]["system"][0]["text"]
        self.assertIn("Thursday, December 3, 2026", system)
        self.assertIn('"last week": 2026-11-23 to 2026-11-29', system)
        self.assertIn("Demo Taqueria", system)
        self.assertEqual(len(client.requests[0]["tools"]), 13)

    def test_parallel_tool_calls(self):
        client = FakeClient(
            tool(("review_summary", {**LAST_WEEK, "source": "google", "keyword": "a", "group_by": "none"}),
                 ("review_summary", {**LAST_WEEK, "source": "yelp", "keyword": "a", "group_by": "none"})),
            text("One 5-star review praised the tacos; one 3-star review mentioned a long Saturday wait."),
        )
        res = ask(client, "What are customers saying in recent reviews?")
        self.assertEqual(res.functions_called, ["review_summary", "review_summary"])
        self.assertEqual(len(client.requests[1]["messages"][-1]["content"]), 2)
        self.assertEqual(res.group, "guests")

    def test_bad_input_is_retried_by_claude(self):
        client = FakeClient(tool(("sales_summary", {"start": "last week"})), tool(("sales_summary", LAST_WEEK)),
                            text("786 orders."))
        res = ask(client)
        self.assertEqual(res.status, "ok")
        self.assertEqual(len(client.requests), 3)
        self.assertTrue(client.requests[1]["messages"][-1]["content"][0]["is_error"])

    def test_max_steps(self):
        client = FakeClient(*[tool(("data_coverage", {}))] * 10)
        res = ask(client)
        self.assertEqual(res.status, "error")
        self.assertEqual(res.code, "TIMEOUT")
        self.assertEqual(len(client.requests), get_settings().agent_max_steps)

    def test_deadline(self):
        ctx = brain.build_context("owner")
        run = asyncio.run(run_agent(ctx, "hi", client=FakeClient(text("late"), delay=2.0), model="m", deadline_seconds=1.5))
        self.assertEqual(run.stop, "deadline")

    def test_cancelled_by_client(self):
        ctx = brain.build_context("owner")

        async def gone():
            return True

        client = FakeClient(text("never sent"))
        run = asyncio.run(run_agent(ctx, "hi", client=client, model="m", is_cancelled=gone))
        self.assertEqual(run.stop, "cancelled")
        self.assertEqual(client.requests, [])

    def test_api_error_becomes_clean_answer(self):
        res = ask(FakeClient(error=RuntimeError("overloaded")))
        self.assertEqual(res.status, "error")
        self.assertEqual(res.code, "ERROR")
        self.assertNotIn("overloaded", res.answer)


class FollowUps(unittest.TestCase):
    """Earlier chat messages reach Claude, so corrections and follow-ups make sense."""

    def test_history_comes_before_the_new_question(self):
        client = FakeClient(tool(("item_sales", {**LAST_WEEK, "sort_by": "quantity"})), text("You sold 412 burritos."))
        history = [ChatTurn(role="user", content="how many tacos did i sell last weak"),
                   ChatTurn(role="assistant", content="You sold 1,464 tacos last week (Nov 23 to 29).")]
        res = asyncio.run(brain.answer(AskRequest(question="sorry, I meant burritos", history=history), client=client))
        self.assertEqual(res.status, "ok")
        self.assertEqual(client.requests[0]["messages"], [
            {"role": "user", "content": "how many tacos did i sell last weak"},
            {"role": "assistant", "content": "You sold 1,464 tacos last week (Nov 23 to 29)."},
            {"role": "user", "content": "sorry, I meant burritos"},
        ])
        # The tool round trip is appended after the new question, not mixed into the history.
        self.assertEqual(client.requests[1]["messages"][2]["content"], "sorry, I meant burritos")
        self.assertEqual(client.requests[1]["messages"][-1]["content"][0]["type"], "tool_result")

    def test_no_history_is_a_fresh_question(self):
        client = FakeClient(text("Hi!"))
        ask(client, "hello")
        self.assertEqual(client.requests[0]["messages"], [{"role": "user", "content": "hello"}])

    def test_prompt_explains_earlier_messages(self):
        client = FakeClient(text("Hi!"))
        ask(client, "hello")
        self.assertIn("Earlier answers are not function results", client.requests[0]["system"][0]["text"])

    def test_only_recent_turns_are_kept(self):
        history = []
        for i in range(10):
            history += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
        turns = history_messages(history)
        self.assertEqual(len(turns), HISTORY_MAX_TURNS)
        self.assertEqual(turns[0], {"role": "user", "content": "q7"})
        self.assertEqual(turns[-1], {"role": "assistant", "content": "a9"})

    def test_unanswered_question_gets_a_placeholder_answer(self):
        # The request for "q1" failed, so the screen has two questions in a row.
        turns = history_messages([{"role": "user", "content": "q1"}, {"role": "user", "content": "q2"},
                                  {"role": "assistant", "content": "a2"}, {"role": "user", "content": "q3"}])
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"] * 3)
        self.assertEqual(turns[1]["content"], NO_ANSWER)
        self.assertEqual(turns[-1]["content"], NO_ANSWER)

    def test_interrupted_question_is_marked(self):
        # "tacos last week" was interrupted by "sorry, burritos" before it was answered.
        turns = history_messages([{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
                                  {"role": "user", "content": "tacos last week", "interrupted": True}])
        self.assertEqual(turns[-2], {"role": "user", "content": "tacos last week"})
        self.assertEqual(turns[-1], {"role": "assistant", "content": INTERRUPTED})

    def test_interrupted_twice_in_a_row(self):
        turns = history_messages([{"role": "user", "content": "q1", "interrupted": True},
                                  {"role": "user", "content": "q2", "interrupted": True}])
        self.assertEqual([t["content"] for t in turns], ["q1", INTERRUPTED, "q2", INTERRUPTED])

    def test_failed_question_is_not_marked_interrupted(self):
        turns = history_messages([{"role": "user", "content": "q1", "interrupted": True},
                                  {"role": "user", "content": "q2"}])
        self.assertEqual([t["content"] for t in turns], ["q1", INTERRUPTED, "q2", NO_ANSWER])

    def test_interrupted_flag_reaches_claude_through_the_api_model(self):
        client = FakeClient(text("You sold 284 burritos."))
        history = [ChatTurn(role="user", content="how many tacos did i sell last week", interrupted=True)]
        asyncio.run(brain.answer(AskRequest(question="sorry, burritos", history=history), client=client))
        self.assertEqual(client.requests[0]["messages"], [
            {"role": "user", "content": "how many tacos did i sell last week"},
            {"role": "assistant", "content": INTERRUPTED},
            {"role": "user", "content": "sorry, burritos"},
        ])
        self.assertIn("Don't answer the interrupted question separately", client.requests[0]["system"][0]["text"])

    def test_history_is_repaired_into_alternating_turns(self):
        turns = history_messages([{"role": "assistant", "content": "Welcome!"}, {"role": "user", "content": "  "},
                                  {"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
                                  {"role": "assistant", "content": "more"}, {"role": "system", "content": "x"}])
        self.assertEqual(turns, [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1\n\nmore"}])

    def test_long_messages_are_cut(self):
        turns = history_messages([{"role": "user", "content": "x" * 5000}, {"role": "assistant", "content": "a"}])
        self.assertLess(len(turns[0]["content"]), HISTORY_MAX_CHARS + 10)

    def test_history_turns_are_logged(self):
        client = FakeClient(text("Hi!"))
        asyncio.run(brain.answer(AskRequest(question="and last month?", history=[
            ChatTurn(role="user", content="sales last week?"), ChatTurn(role="assistant", content="$12,050.50")]),
            client=client))
        last = json.loads(get_settings().qa_log_path.read_text().splitlines()[-1])
        self.assertEqual(last["history_turns"], 2)


class ResponseShapes(unittest.TestCase):
    def test_closed_monday_is_an_ok_answer(self):
        client = FakeClient(tool(("hours_and_closures", {"date": "2026-11-30"})),
                            text("No, you're closed on Mondays according to your recorded schedule."))
        res = ask(client, "Are we open on Mondays?")
        self.assertEqual((res.status, res.code, res.fn), ("ok", None, "hours_and_closures"))
        self.assertTrue(res.data[0]["hours"].startswith("Closed"))

    def test_no_data(self):
        client = FakeClient(tool(("sales_summary", {"start": "2026-11-23", "end": "2026-11-23"})),
                            text("No orders were recorded on Monday, Nov 23. The restaurant was closed."))
        res = ask(client, "How many orders did we get last Monday?")
        self.assertEqual((res.status, res.code), ("no_data", "NO_DATA"))

    def test_out_of_coverage(self):
        client = FakeClient(tool(("sales_summary", {"start": "2025-01-01", "end": "2025-01-31"})),
                            text("I only have orders from Sep 1 to Dec 2, 2026."))
        res = ask(client, "What were sales in January 2025?")
        self.assertEqual((res.status, res.code), ("no_data", "OUT_OF_COVERAGE"))

    def test_not_allowed_for_manager(self):
        client = FakeClient(tool(("staff_hours", {**LAST_WEEK, "group_by": "staff"})),
                            text("That information isn't available to you."))
        res = ask(client, "Who worked the most overtime?", role="manager")
        self.assertEqual((res.status, res.code), ("error", "NOT_ALLOWED"))

    def test_out_of_scope_question(self):
        res = ask(FakeClient(text("That's outside what I can help with.")), "Should I open a second location?")
        self.assertEqual((res.status, res.code), ("no_data", "UNKNOWN"))

    def test_hours_view_for_the_chart(self):
        client = FakeClient(tool(("get_sales_by_hour", {"date": "2026-11-27"})), text("12 to 1pm was busiest."))
        res = ask(client, "What were my busiest hours last Friday?")
        self.assertEqual(res.view, "hours")
        hours = [row["hour"] for row in res.data]
        self.assertEqual(hours, sorted(hours))

    def test_stale_reviews_are_flagged(self):
        client = FakeClient(tool(("review_summary", {**LAST_WEEK, "source": "yelp", "keyword": "wait", "group_by": "none"})),
                            text("One review mentioned a long wait."))
        res = ask(client, "Any complaints about waiting?")
        self.assertEqual(res.meta.stale, "This data may be out of date.")

    def test_cut_off_answer_is_not_shown_as_complete(self):
        client = FakeClient(tool(("sales_summary", LAST_WEEK)), text("Sales last week were $12,050.50 and", "max_tokens"))
        res = ask(client)
        self.assertEqual((res.status, res.code), ("error", "ERROR"))
        self.assertNotIn("$12,050.50 and", res.answer)

    def test_same_function_twice_shows_both_results(self):
        client = FakeClient(tool(("hours_and_closures", {"date": "2026-12-05"}), ("hours_and_closures", {"date": "2026-12-06"})),
                            text("Open Saturday and Sunday."))
        res = ask(client, "Are we open this weekend?")
        self.assertGreater(len(res.data), 1)

    def test_day_rows_name_the_weekday(self):
        client = FakeClient(tool(("sales_summary", {**LAST_WEEK, "group_by": "day"})), text("Saturday was busiest."))
        res = ask(client, "What was our busiest day last week?")
        sent = json.loads(client.requests[1]["messages"][-1]["content"][0]["content"])
        from datetime import date
        for row in sent["data"]:
            self.assertEqual(row["weekday"], date.fromisoformat(row["group_value"]).strftime("%A"))
        self.assertIn("average_order_value", sent["data"][0])
        self.assertEqual(res.status, "ok")

    def test_placeholder_without_api_key(self):
        res = asyncio.run(brain.answer(AskRequest(question="hi")))
        self.assertTrue(res.used_placeholder)


if __name__ == "__main__":
    unittest.main()
