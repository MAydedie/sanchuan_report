"""Check the API boundary between question clarification and report preparation."""

import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from reportprep.api.app import app, get_processor
from reportprep.services import Preprocessor


DATA = Path(__file__).resolve().parents[1] / "data"
INITIAL = "想看补卡明细，手续费是每笔45元吗？"
RESOLVED = {
    "answer_type": "rewritten_question",
    "content": "按赤峰原版补卡报表口径列出每一次补卡明细、操作员、手续费和合计。",
}
FOLLOW_UP = {
    "answer_type": "clarification_question",
    "content": "手续费要采用原补卡报表的口径，还是每笔45元？",
}


class ClarificationInputTest(unittest.TestCase):
    def setUp(self):
        self.model = Mock()
        self.model.generate_json = AsyncMock(return_value={"mode": "replay", "case_ids": ["17"]})
        processor = Preprocessor(DATA / "knowledge.json", self.model, default_mode="templates")
        override = patch.dict(app.dependency_overrides, {get_processor: lambda: processor})
        override.start()
        self.addCleanup(override.stop)
        self.api = TestClient(app)
        self.addCleanup(self.api.close)

    def test_resolved_input_reaches_model_and_handoff(self):
        payload = {
            "initial_request": INITIAL,
            "clarification_result": RESOLVED,
            "known_values": {"detail_count": 2},
        }
        response = self.api.post("/v1/preprocess", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertEqual(plan["status"], "ready_for_match")
        self.assertEqual(plan["request"]["text"], RESOLVED["content"])
        self.assertEqual(plan["request"]["initial_request"], INITIAL)
        self.assertEqual(plan["request"]["clarification_result"], RESOLVED)
        self.assertEqual(plan["semantics"]["calculation_preview"]["fee_total"], 60)

        self.assertEqual(self.model.generate_json.await_count, 2)
        (raw_messages,) = self.model.generate_json.await_args_list[0].args
        raw_prompt = json.loads(raw_messages[1]["content"])
        self.assertEqual(raw_prompt["text"], INITIAL)
        self.assertNotIn("clarification_result", raw_prompt)
        self.assertEqual(plan["channel_trace"]["selected"], "clarified")
        self.assertEqual(plan["channels"]["original"]["plan"]["request"]["text"], INITIAL)
        (messages,) = self.model.generate_json.await_args.args
        prompt = next(json.loads(msg["content"]) for msg in messages if msg["role"] == "user")
        self.assertEqual(prompt["initial_request"], INITIAL)
        self.assertEqual(prompt["clarification_result"], RESOLVED)
        self.assertEqual(prompt["text"], RESOLVED["content"])

    def test_model_can_repair_ungrounded_composition_once(self):
        table = "db_yzl2_tenant_851315.tb_card_record"
        projection = {"source": "request", "op": "project", "quote": "列出每笔补卡流水"}
        final = {
            "mode": "compose",
            "grain": "每笔补卡流水",
            "tables": [table],
            "steps": [projection],
        }
        unsupported_step = {"source": "request", "op": "sum", "quote": "累计所有金额"}
        invalid_plans = {
            "unquoted grain": {**final, "grain": "每张工单对应一笔交易"},
            "unquoted second step": {**final, "steps": [projection, unsupported_step]},
        }
        payload = {
            "initial_request": "我要看补卡记录。",
            "clarification_result": {
                "answer_type": "rewritten_question",
                "content": "从 tb_card_record 列出每笔补卡流水。",
            },
        }
        for reason, invalid in invalid_plans.items():
            with self.subTest(reason=reason):
                self.model.generate_json.reset_mock()
                self.model.generate_json.side_effect = [{"mode": "clarify"}, invalid, final]
                response = self.api.post("/v1/preprocess", json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.model.generate_json.await_count, 3)
                plan = response.json()
                self.assertEqual(plan["status"], "ready_for_match")
                self.assertEqual(plan["open_items"], [])
                self.assertEqual(plan["semantics"]["grain"], final["grain"])
                (step,) = plan["semantics"]["steps"]
                self.assertEqual(step["args"]["requirement_span"], projection["quote"])
                (table_hint,) = plan["graph_hints"]["tables"]
                self.assertEqual(table_hint["selector"]["properties"]["table"], "tb_card_record")
                evidence_ids = [source["id"] for source in plan["evidence"]]
                self.assertEqual(len(set(evidence_ids)), len(evidence_ids))

    def test_retrieval_keeps_clarified_table_first_and_initial_table_as_context(self):
        payload = {
            "initial_request": "查看 tb_cpd_change_meter 的记录。",
            "clarification_result": {
                "answer_type": "rewritten_question",
                "content": "查看 tb_card_record 的记录。",
            },
        }
        response = self.api.post("/v1/retrieve", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["schema_candidates"][0]["table"], "db_yzl2_tenant_851315.tb_card_record")
        self.assertIn("db_yzl2_tenant_851315.tb_cpd_change_meter", result["initial_context_only"]["tables"])
        self.model.generate_json.assert_not_awaited()

    def test_pending_followup_keeps_original_candidates_and_question(self):
        payload = {"initial_request": INITIAL, "clarification_result": FOLLOW_UP}
        response = self.api.post("/v1/preprocess", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertEqual(plan["request"]["initial_request"], INITIAL)
        self.assertEqual(plan["request"]["clarification_result"], FOLLOW_UP)
        self.assertIn(FOLLOW_UP["content"], plan["open_items"])
        self.assertTrue(plan["graph_hints"]["tables"])
        self.assertEqual(plan["channels"]["clarified"]["status"], "incomplete")
        self.assertEqual(plan["semantics"]["steps"], [])

        response = self.api.post("/v1/retrieve", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertTrue(result["cases"])
        self.model.generate_json.assert_awaited_once()

    def test_invalid_pair_does_not_run_model(self):
        invalid = [
            {"clarification_result": RESOLVED},
            {"text": INITIAL, "clarification_result": RESOLVED},
            {"text": INITIAL, "initial_request": INITIAL, "clarification_result": RESOLVED},
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                response = self.api.post("/v1/preprocess", json=payload)
                self.assertEqual(response.status_code, 422, response.text)
        self.model.generate_json.assert_not_awaited()

    def test_damaged_rewrite_preserves_valid_input_on_each_channel(self):
        for bad in (
            "{broken",
            [],
            {"answer_type": "wrong", "content": "文本"},
            {"answer_type": "rewritten_question", "content": "�??"},
        ):
            with self.subTest(bad=bad):
                payload = {"initial_request": INITIAL, "clarification_result": bad}
                plan = self.api.post("/v1/preprocess", json=payload).json()
                self.assertEqual(plan["channel_trace"]["selected"], "original")
                self.assertEqual(plan["request"]["text"], INITIAL)
                self.assertEqual(plan["channels"]["clarified"]["status"], "invalid")
                payload["last_valid_rewrite"] = RESOLVED
                saved = self.api.post("/v1/preprocess", json=payload).json()
                self.assertEqual(saved["request"]["text"], RESOLVED["content"])
                self.assertEqual(saved["channel_trace"]["clarification_source"], "last_valid")
                self.assertEqual(
                    next(e for e in saved["evidence"] if e["id"] == "input")["source"],
                    "request.last_valid_rewrite.content",
                )

    def test_dropped_reply_does_not_confirm_new_business_condition(self):
        payload = {
            "initial_request": RESOLVED["content"],
            "clarification_result": None,
            "confirmed_answers": ["改按每笔45元收费。"],
        }
        packet = self.api.post("/v1/preprocess", json=payload).json()
        self.assertTrue(packet["channel_trace"]["provisional"])
        self.assertEqual(packet["status"], "needs_clarification")
        self.assertTrue(packet["graph_hints"]["tables"])

    def test_paired_sample_reuses_original_and_keeps_ai_and_human_answers_distinct(self):
        case = json.loads((DATA / "knowledge.json").read_text(encoding="utf-8"))["cases"][0]
        first = case["request"]
        incoming = {
            "initial_request": first,
            "clarification_result": RESOLVED,
            "confirmed_answers": [],
            "simulated_answers": [{"answer": "用补卡原报表", "assumptions": ["改看补卡"]}],
        }
        response = self.api.post("/v1/preprocess/compare", json=incoming)
        self.assertEqual(response.status_code, 200, response.text)
        a, b = (response.json()[k] for k in ("without", "with"))
        self.assertEqual(a["request_id"], b["request_id"])
        self.assertEqual(a["graph_hints"], b["graph_hints"])
        self.assertEqual(a["request"]["text"], first)
        self.assertNotIn("simulated_answers", a["request"])
        self.assertEqual(b["channels"]["clarified"]["plan"]["request"]["text"], RESOLVED["content"])
        self.assertEqual(b["request"]["simulated_answers"], incoming["simulated_answers"])
        incoming["confirmed_answers"] = ["我现在确认改看补卡原报表。"]
        actual = self.api.post("/v1/preprocess", json=incoming).json()
        self.assertEqual(actual["channel_trace"]["selected"], "clarified")

    def test_last_checkpoint_can_already_cover_confirmed_answers(self):
        payload = {
            "initial_request": INITIAL,
            "clarification_state": "invalid",
            "last_valid_rewrite": RESOLVED,
            "last_valid_answer_count": 1,
            "confirmed_answers": ["按补卡原报表口径。"],
        }
        plan = self.api.post("/v1/preprocess", json=payload).json()
        self.assertEqual(plan["status"], "ready_for_match")
        self.assertEqual(plan["request"]["text"], RESOLVED["content"])
        self.assertFalse(plan["channel_trace"]["provisional"])

    def test_case_columns_are_checked_against_the_full_catalog(self):
        table = "db_yzl2_tenant_851315.tb_arc_customer_info"
        self.model.generate_json.return_value = {
            "mode": "compose",
            "case_ids": ["03"],
            "tables": [table],
            "columns": {table: ["balance"]},
            "steps": [{"source": "request", "op": "filter", "quote": "账户余额小于零"}],
            "grain": "用户清单",
        }
        payload = {
            "initial_request": "把欠费户拉出来",
            "clarification_result": {
                "answer_type": "rewritten_question",
                "content": "列出账户余额小于零的用户清单",
            },
        }
        plan = self.api.post("/v1/preprocess", json=payload).json()
        self.assertEqual(plan["status"], "ready_for_match")
        (hint,) = plan["graph_hints"]["tables"]
        self.assertIn("balance", hint["column_names"])
        self.assertTrue(
            any(e.get("section") == table and e["id"] in hint["evidence_refs"] for e in plan["evidence"])
        )
        self.model.generate_json.return_value["columns"][table] = ["unknown_field_example_4816"]
        rejected = self.api.post("/v1/preprocess", json=payload).json()
        self.assertEqual(rejected["status"], "needs_clarification")
        self.assertTrue(all(channel["status"] == "error" for channel in rejected["channels"].values()))
        self.assertFalse(rejected["graph_hints"]["tables"])

    def test_existing_text_only_call_keeps_its_question(self):
        response = self.api.post("/v1/preprocess", json={"text": RESOLVED["content"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["request"]["text"], RESOLVED["content"])
        self.assertEqual(response.json()["status"], "ready_for_match")
