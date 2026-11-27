"""Exercise the public API with local evidence and a controlled model transport."""

import json
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from reportprep.api.app import app, get_processor
from reportprep.config import Settings
from reportprep.llm.client import DeepSeekClient
from reportprep.services import Preprocessor

DATA = Path(__file__).resolve().parents[1] / "data"
REQUEST = "按原版赤峰补卡明细报表口径，列出补卡记录、操作员、手续费和合计。"


class HandoffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.selection = {}
        cls.calls = []

        def reply(request):
            body = json.loads(request.content)
            cls.calls.append((body["model"], body["response_format"]))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": json.dumps(cls.selection, ensure_ascii=False)},
                        }
                    ]
                },
            )

        cls.upstream = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        client = DeepSeekClient(Settings(api_key="local-test-only"), http_client=cls.upstream)
        cls.processor = Preprocessor(DATA / "knowledge.json", client, default_mode="templates")

    @classmethod
    def tearDownClass(cls):
        import asyncio

        asyncio.run(cls.upstream.aclose())

    def setUp(self):
        app.dependency_overrides[get_processor] = lambda: self.processor
        self.addCleanup(app.dependency_overrides.pop, get_processor)
        self.api = TestClient(app)
        self.addCleanup(self.api.close)

    def test_card_fee_and_empty_sum(self):
        type(self).selection = {"mode": "replay", "case_ids": ["17"]}
        for count, fee in ((2, 60), (0, None)):
            with self.subTest(count=count):
                response = self.api.post(
                    "/v1/preprocess", json={"text": REQUEST, "known_values": {"detail_count": count}}
                )
                self.assertEqual(response.status_code, 200, response.text)
                plan = response.json()
                self.assertEqual(
                    set(plan["request"]["result_databases"]), {"db_yzl2_tenant_851315", "db_user_center"}
                )
                self.assertEqual(len(plan["graph_hints"]["tables"]), 5)
                self.assertEqual(len(plan["graph_hints"]["joins"]), 4)
                preview = plan["semantics"]["calculation_preview"]
                self.assertEqual(preview["fee_total"], fee)
                self.assertEqual(preview["actual_n"], count)
                self.assertEqual(plan["semantics"]["presentation"]["count_display_column"], "操作员")
        self.assertEqual(self.calls[-1], ("deepseek-flash", {"type": "json_object"}))

    def test_table_search_without_api_key(self):
        known_table = "tb_cpd_change_meter"
        count = len(self.calls)
        response = self.api.post("/v1/retrieve", json={"text": known_table})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["schema_candidates"][0]["table"], "db_yzl2_tenant_851315." + known_table
        )
        self.assertEqual(len(self.calls), count)

    def test_no_source_and_invalid_model_selection(self):
        count = len(self.calls)
        response = self.api.post("/v1/preprocess", json={"text": "CF赤峰普票"})
        self.assertEqual(response.json()["status"], "needs_source")
        self.assertEqual(response.json()["graph_hints"]["tables"], [])
        self.assertEqual(len(self.calls), count)
        type(self).selection = {"mode": "replay", "case_ids": ["99"]}
        response = self.api.post("/v1/preprocess", json={"text": REQUEST})
        self.assertEqual(response.status_code, 502)

    def test_unbound_relationship_uses_only_request_evidence(self):
        left = "db_yzl2_tenant_851315.tb_card_record"
        right = "db_user_center.tb_sys_user"
        quote = "每条记录对应的操作员"
        text = f"查看 {left} 和 {right}，列出{quote}。"
        type(self).selection = {
            "mode": "compose",
            "tables": [left, right],
            "grain": "每条记录",
            "relationship_intents": [{"left_table": left, "right_table": right, "quote": quote}],
            "steps": [{"source": "request", "op": "project", "quote": quote}],
        }
        response = self.api.post("/v1/preprocess", json={"text": text})
        self.assertEqual(response.status_code, 200, response.text)
        (hint,) = response.json()["graph_hints"]["joins"]
        self.assertEqual(hint["purpose"], quote)
        self.assertEqual(hint["expression_hint"]["binding"], "awaiting_graph")
        self.assertNotIn("selector", hint)

    def test_changed_fee_cannot_replay_original_template(self):
        type(self).selection = {"mode": "replay", "case_ids": ["17"]}
        response = self.api.post(
            "/v1/preprocess",
            json={
                "text": "按照补卡报表原口径列出明细，但是每笔手续费改为45元。",
                "known_values": {"detail_count": 2},
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertNotIn("calculation_preview", plan["semantics"])

    def test_model_key_required_for_live_selection(self):
        app.dependency_overrides[get_processor] = lambda: Preprocessor(
            DATA / "knowledge.json", DeepSeekClient(Settings()), default_mode="templates"
        )
        response = self.api.post("/v1/preprocess", json={"text": REQUEST})
        self.assertEqual(response.status_code, 503)
        self.assertIn("reportprep.credentials set", response.json()["detail"])
