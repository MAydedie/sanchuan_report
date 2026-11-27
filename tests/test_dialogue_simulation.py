"""Verify two-stage collection and enforce a bounded blind user conversation."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from evaluation.simulate import SimulatedReply, collect, http_error_detail, run

UPSTREAM = "http://127.0.0.1:8000/v1/question-understanding"
PREP = "http://127.0.0.1:8791/v1/preprocess"
ROW = {"text": "按户给我看原始余额和可用余额。", "tenant": "851315"}
QUESTION = {"answer_type": "clarification_question", "content": "要限制片区吗？"}
FINAL = {"answer_type": "rewritten_question", "content": "分户列出原始余额和可用余额，不限片区。"}
REPLY = SimulatedReply(answer="片区不限。", assumptions=["首问未限定片区，选全部。"])


class DialogueCollectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_run_persists_a_blind_prediction_and_redacted_transcript(self):
        redacted_phone = "13912345678"

        def handler(request):
            data = json.loads(request.content)
            if str(request.url) == UPSTREAM:
                self.assertEqual(set(data), {"messages"})
                self.assertNotIn("not-a-prompt", str(data))
                return httpx.Response(200, json=FINAL)
            return httpx.Response(
                200,
                json={
                    "contract_version": "0.1",
                    "request_id": "test",
                    "status": "needs_source",
                    "request": {**data, "text": FINAL["content"]},
                    "graph_hints": {"tables": [], "joins": []},
                    "semantics": {},
                    "evidence": [],
                    "open_items": [],
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with TemporaryDirectory() as work, patch(
            "evaluation.simulate.httpx.AsyncClient", return_value=client
        ):
            root = Path(work)
            file = root / "requests.json"
            file.write_text(
                json.dumps({"not-a-prompt": {**ROW, "text": ROW["text"] + redacted_phone}}), encoding="utf-8"
            )
            args = SimpleNamespace(
                requests=file,
                out_dir=root / "out",
                jobs=1,
                max_questions=2,
                timeout=2,
                upstream=UPSTREAM,
                preprocess=PREP,
            )
            self.assertEqual(await run(args), 1)
            logs = (args.out_dir / "dialogues.json").read_text(encoding="utf-8")
            packets = (args.out_dir / "predictions.json").read_text(encoding="utf-8")
            self.assertNotIn(redacted_phone, logs + packets)
            self.assertEqual(json.loads(logs)["not-a-prompt"]["outcome"], "needs_source")
            self.assertEqual(json.loads(packets)["not-a-prompt"]["status"], "needs_source")

    def test_error_details_keep_reason_without_validation_inputs_or_secrets(self):
        error = httpx.Response(502, json={"detail": "模型调用失败：网关 HTTP 503；api_key=testcredential"})
        detail = http_error_detail(error)
        self.assertIn("503", detail)
        self.assertNotIn("testcredential", detail)
        untrusted = httpx.Response(
            422, json={"detail": [{"type": "string_type", "input": "sensitive input"}]}
        )
        self.assertEqual(http_error_detail(untrusted), "HTTP 422 string_type")

    async def test_real_messages_and_final_pair_are_used(self):
        payloads = []

        def handler(request):
            body = json.loads(request.content)
            payloads.append(body)
            if request.url.path.endswith("question-understanding"):
                result = QUESTION if len(payloads) == 1 else FINAL
            else:
                result = {
                    "status": "needs_clarification",
                    "request_id": "test",
                    "contract_version": "0.1",
                    "request": {**body, "text": FINAL["content"]},
                    "graph_hints": {"tables": [], "joins": []},
                    "semantics": {},
                    "evidence": [],
                    "open_items": ["可用余额的构成仍不明确。"],
                }
            return httpx.Response(200, json=result)

        answerer = AsyncMock(return_value=REPLY)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as api:
            trace, prediction = await collect(ROW, api, UPSTREAM, PREP, 2, answerer)
        self.assertEqual(
            payloads[1]["messages"],
            [
                {"role": "user", "content": ROW["text"]},
                {"role": "assistant", "content": QUESTION["content"]},
                {"role": "user", "content": REPLY.answer},
            ],
        )
        self.assertEqual(
            payloads[2],
            {
                "initial_request": ROW["text"],
                "clarification_result": FINAL,
                "confirmed_answers": [],
                "simulated_answers": [REPLY.model_dump()],
                "tenant": ROW["tenant"],
            },
        )
        self.assertEqual(trace["turns"][0]["simulated_user"]["assumptions"], REPLY.assumptions)
        self.assertEqual(trace["stage"], "preprocess")
        self.assertEqual(trace["outcome"], "needs_clarification")
        self.assertEqual(prediction["request"]["initial_request"], ROW["text"])

    def raw_plan(self, request):
        pair = json.loads(request.content)
        self.assertEqual(pair["initial_request"], ROW["text"])
        if pair["clarification_state"] == "incomplete":
            self.assertEqual(pair["clarification_result"], QUESTION)
        else:
            self.assertIsNone(pair["clarification_result"])
        return httpx.Response(
            200,
            json={
                "status": "ready_for_match",
                "request_id": "test",
                "contract_version": "0.1",
                "request": {**pair, "text": ROW["text"]},
                "graph_hints": {"tables": [], "joins": []},
                "semantics": {},
                "evidence": [],
                "open_items": [],
            },
        )

    async def test_question_limit_still_sends_original_and_actual_answer(self):
        def handler(request):
            if str(request.url) == UPSTREAM:
                return httpx.Response(200, json=QUESTION)
            return self.raw_plan(request)

        answerer = AsyncMock(return_value=REPLY)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as api:
            trace, prediction = await collect(ROW, api, UPSTREAM, PREP, 1, answerer)
        answerer.assert_awaited_once()
        self.assertEqual(prediction["request"]["text"], ROW["text"])
        self.assertEqual(trace["paired_input"]["confirmed_answers"], [])
        self.assertEqual(trace["paired_input"]["simulated_answers"], [REPLY.model_dump()])
        self.assertEqual(trace["paired_input"]["clarification_state"], "incomplete")
        self.assertEqual(len(trace["turns"]), 2)

    async def test_upstream_failure_retains_raw_plan(self):
        def handler(request):
            if str(request.url) == UPSTREAM:
                return httpx.Response(502)
            return self.raw_plan(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as api:
            trace, prediction = await collect(ROW, api, UPSTREAM, PREP, 3, AsyncMock())
        self.assertEqual(trace["stage"], "preprocess")
        self.assertEqual(trace["turns"][0]["upstream_error"]["http_status"], 502)
        self.assertEqual(trace["paired_input"]["confirmed_answers"], [])
        self.assertEqual(trace["paired_input"]["clarification_state"], "unavailable")
        self.assertEqual(prediction["status"], "ready_for_match")
