"""The raw fallback can propose a business object but cannot invent its calculation or joins."""

import unittest
from pathlib import Path

from reportprep.models import PreprocessRequest
from reportprep.services.original_fallback import build_original_fallback
from reportprep.services.plans import PlanBuilder
from reportprep.services.preprocessor import Preprocessor


class OriginalFallbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.processor = Preprocessor(Path(__file__).resolve().parents[1] / "data" / "knowledge.json", None, default_mode="templates")

    def evaluate(self, text, **kwargs):
        request = PreprocessRequest(text=text, **kwargs)
        builder = PlanBuilder(self.processor.catalog, request)
        usable = build_original_fallback(self.processor, builder)
        return usable, builder

    def test_literal_detail_action_and_catalog_candidate_only(self):
        usable, builder = self.evaluate("请列出水表档案，显示表身号与状态。")
        self.assertTrue(usable)
        plan = self.processor._finish(builder, [], []).model_dump()
        self.assertTrue(plan["semantics"]["partial"])
        self.assertEqual(plan["semantics"]["grain"], "档案")
        step, = plan["semantics"]["steps"]
        args = step["args"]
        self.assertEqual(plan["request"]["text"][args["start_char"]:args["end_char"]], args["requirement_span"])
        self.assertEqual(step["evidence_refs"], ["input"])
        self.assertEqual(step["op"], "project")
        self.assertTrue(plan["graph_hints"]["tables"])
        self.assertEqual(plan["graph_hints"]["joins"], [])
        self.assertTrue(plan["open_items"])
        self.assertTrue(all(not h["column_names"] for h in plan["graph_hints"]["tables"]))
        self.assertTrue(all(e["source_kind"] == "physical_table_catalog" for e in plan["evidence"] if e["id"] != "input"))

    def test_group_is_verbatim_without_guessing_metrics(self):
        usable, builder = self.evaluate("按分公司汇总收费金额。")
        self.assertTrue(usable)
        self.assertEqual(builder.packet["semantics"]["grain"], "分公司")
        step, = builder.packet["semantics"]["steps"]
        self.assertEqual((step["op"], step["args"]["requirement_span"]), ("group", "按分公司汇总"))

    def test_ambiguous_or_unsupported_request_is_not_promoted(self):
        for text in ("帮我看看水表", "列出明细", "按日或按月汇总收费", "按日还是按月汇总收费", "列出水表记录，每笔手续费改为40元。", "列出水表档案，列出收费流水。"):
            with self.subTest(text=text):
                usable, builder = self.evaluate(text)
                self.assertFalse(usable)
                self.assertEqual(builder.packet["graph_hints"]["tables"], [])
        self.assertFalse(self.evaluate("列出收费流水。", parameters={"fee_per_detail": 10})[0])
