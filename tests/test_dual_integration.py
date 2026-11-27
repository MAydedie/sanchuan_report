"""Guard independent raw handoff, recovery and evidence of who answered."""

import json
import unittest
from unittest.mock import AsyncMock

import httpx

from evaluation.dual_run import paired_prediction, restore_frozen
from evaluation.simulate import SimulatedReply, collect_dialogue
from reportprep.integrations.clarification import ClarificationSession, readable_text


TEXT = "按月汇总用户的用水量。"
REWRITE = {"answer_type": "rewritten_question", "content": "按自然月汇总所有用户的用水量。"}
QUESTION = {"answer_type": "clarification_question", "content": "按自然月吗？"}
URL = "http://127.0.0.1/api"
TENANT = "851315"


class DualIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def test_content_rejects_clear_damage_and_error_bodies(self):
        for bad in (
            "",
            "??!!",
            "锟斤拷",
            "ï¿½",
            "\ufffd",
            "用户\x00水量",
            "null",
            "HTTP 502 Bad Gateway",
            "<!DOCTYPE html><html>网关异常</html>",
            "<h1>Service Unavailable</h1>",
            "504 Gateway Timeout\nnginx/1.20",
            "用户用户".encode().decode("gbk"),
            "表格".encode().decode("cp1252"),
        ):
            with self.subTest(bad=bad):
                self.assertFalse(readable_text(bad))
        for good in (
            TEXT,
            "2025 年按户统计 HTTP 502 错误次数。",
            "统计网关超时次数",
            "客户欠费 < 0",
            "Montée 01",
        ):
            self.assertTrue(readable_text(good))

    async def test_failing_later_round_retains_checkpoint_and_real_human_response(self):
        first = {"role": "user", "content": TEXT}
        messages = [
            first,
            {"role": "assistant", "content": QUESTION["content"]},
            {"role": "user", "content": "是，按自然月。"},
        ]
        replies = iter(
            [
                httpx.Response(200, json=QUESTION),
                httpx.Response(502, json={"detail": "模型返回不是合法 JSON"}),
            ]
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: next(replies))) as client:
            session = ClarificationSession(TEXT, last_valid_rewrite=REWRITE)
            self.assertIsNone(await session.ask(client, URL, [first]))
            self.assertEqual((await session.ask(client, URL, messages))["reason"], "upstream_invalid_reply")
        self.assertEqual(
            session.payload(TENANT),
            {
                "initial_request": TEXT,
                "tenant": TENANT,
                "clarification_result": None,
                "clarification_state": "invalid",
                "last_valid_rewrite": REWRITE,
                "confirmed_answers": ["是，按自然月。"],
            },
        )

    async def test_bad_body_with_http_200_cannot_become_a_rewrite(self):
        for bad in (
            httpx.Response(200, content=b"{"),
            httpx.Response(200, content=(b"[" * 2000) + (b"]" * 2000)),
            httpx.Response(200, json=[]),
            httpx.Response(200, json={**REWRITE, "content": "502 Bad Gateway"}),
        ):
            with self.subTest(bad=bad):
                async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: bad)) as client:
                    trace = await collect_dialogue(TEXT, TENANT, client, URL, 0)
                pair = trace["payload"]
                self.assertEqual(pair["initial_request"], TEXT)
                self.assertIsNone(pair["clarification_result"])
                self.assertEqual(pair["clarification_state"], "invalid")
                self.assertEqual(pair["confirmed_answers"], [])

    async def test_retain_prior_answers_and_track_count_at_rewrite(self):
        session = ClarificationSession(
            TEXT, last_valid_rewrite={"answer_type": "unknown", "content": "坏版本"}
        )
        self.assertIsNone(session.last_valid_rewrite)
        first = {"role": "user", "content": TEXT}
        answer = {"role": "user", "content": "赤峰全部片区"}
        inputs = [first, {"role": "assistant", "content": "哪些片区？"}, answer]
        replies = iter([httpx.Response(200, json=REWRITE), httpx.Response(502)])
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: next(replies))) as client:
            self.assertIsNone(await session.ask(client, URL, inputs))
            await session.ask(client, URL, [first])  # transport retry with a shortened transcript
        self.assertEqual(session.payload()["last_valid_answer_count"], 1)
        self.assertEqual(session.payload()["confirmed_answers"], [answer["content"]])
        self.assertEqual(session.payload()["last_valid_rewrite"], REWRITE)

    async def test_frozen_simulation_replays_answer_and_assumptions_on_upstream_failure(self):
        reply = SimulatedReply(answer="按自然月。", assumptions=["我按自然月理解。"])
        replies = iter([httpx.Response(200, json=QUESTION), httpx.Response(502)])
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: next(replies))) as client:
            trace = await collect_dialogue(TEXT, TENANT, client, URL, 2, AsyncMock(return_value=reply))
        frozen = restore_frozen(trace, TEXT, TENANT)
        self.assertEqual(frozen["turns"], trace["turns"])
        self.assertEqual(frozen["payload"], trace["payload"])
        self.assertEqual(frozen["payload"]["confirmed_answers"], [])
        self.assertEqual(frozen["payload"]["simulated_answers"], [reply.model_dump()])
        self.assertIsNone(frozen["payload"]["clarification_result"])
        legacy = {
            **trace,
            "payload": {**trace["payload"], "confirmed_answers": [reply.answer, "这是人工补充。"]},
        }
        legacy["payload"].pop("simulated_answers")
        restored = restore_frozen(legacy, TEXT, TENANT)["payload"]
        self.assertEqual(restored["confirmed_answers"], ["这是人工补充。"])
        self.assertEqual(restored["simulated_answers"], [reply.model_dump()])
        with self.assertRaises(ValueError):
            restore_frozen(trace, "另一个问题", TENANT)

    async def test_compare_validates_source_tenant_and_origin_of_each_prediction(self):
        raw = {"text": TEXT, "tenant": TENANT}
        pair = ClarificationSession(TEXT).payload(TENANT)
        template = {
            "request_id": "t",
            "contract_version": "0.1",
            "graph_hints": {"tables": [], "joins": []},
            "semantics": {},
            "evidence": [],
            "open_items": [],
            "status": "ready_for_match",
        }

        def valid_packet(request):
            self.assertEqual(str(request.url), URL + "/compare")
            self.assertEqual(json.loads(request.content), pair)
            return httpx.Response(
                200,
                json={
                    "without": {**template, "request": raw},
                    "with": {**template, "request": {**pair, "text": TEXT}},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(valid_packet)) as client:
            result = await paired_prediction(client, URL, raw, pair)
            self.assertEqual([r[1]["status"] for r in result.values()], ["ready_for_match"] * 2)

        def swapped(request):
            return httpx.Response(
                200,
                json={
                    "without": {**template, "request": {**raw, "initial_request": TEXT}},
                    "with": {**template, "request": {**pair, "tenant": "wrong"}},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(swapped)) as client:
            result = await paired_prediction(client, URL, raw, pair)
            self.assertEqual([r[1]["error"] for r in result.values()], ["mismatched_handoff"] * 2)
