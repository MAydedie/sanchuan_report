"""A preview binds a single supported fee to the caller's known deduplicated count."""

import unittest
from types import SimpleNamespace

from reportprep.models import PreprocessRequest
from reportprep.services.calculation_preview import apply_verified_preview


def preview(question, count, parameters=None):
    req = PreprocessRequest(text=question, parameters=parameters or {}, known_values={"detail_count": count})
    plan = SimpleNamespace(
        status="ready_for_match", evidence=[], semantics={"steps": [{"op": "sum", "args": {}}]}
    )
    apply_verified_preview(plan, req)
    return plan.semantics.get("calculation_preview")


class VerifiedPreviewTest(unittest.TestCase):
    def test_caller_scope_and_decimal_amount(self):
        q = "按去重后的记录合计手续费，每条记录手续费 4.25 元。"
        self.assertEqual(preview(q, 3)["fee_total"], 12.75)
        self.assertEqual(preview(q, 0)["empty_total_state"], "待确认空集返回值")
        self.assertEqual(preview(q + "无记录时合计返回零。", 0)["fee_total"], 0)

    def test_uncertain_or_conflicting_amount_is_never_multiplied(self):
        for q in (
            "去重后合计手续费，每个仓库手续费20元。",
            "去重后每笔缴费金额100元，合计手续费。",
            "去重后按阶梯合计手续费，每笔手续费20元。",
            "去重后每笔手续费为-20元，再合计手续费。",
        ):
            with self.subTest(q=q):
                self.assertIsNone(preview(q, 3))
        self.assertIsNone(preview("去重后每笔手续费10元，合计手续费。", 2, {"fee_per_detail": 30}))

    def test_text_count_new_price_and_unrelated_number(self):
        question = "按去重后明细合计手续费，原来每笔手续费18元，现改为每笔7.25元；账户余额360元，实际去重后明细已确认是6笔。"
        result = preview(question, None)
        self.assertEqual(result["actual_n"], 6)
        self.assertEqual(result["amount_per_detail"], 7.25)
        self.assertEqual(result["fee_total"], 43.5)
        self.assertEqual(result["evidence_refs"], ["input"])
        self.assertIn("原文", result["value_source"])
        self.assertIsNone(preview(question, 4))
        self.assertIsNone(preview(question, None, {"fee_per_detail": 9}))
        self.assertEqual(
            preview("去重后实际笔数为十二，每笔服务费从6元改为2元，求合计。", None)["fee_total"], 24
        )

    def test_text_count_is_actual_and_of_the_right_population(self):
        for assertion in (
            "去重前6笔",
            "去重后约6笔",
            "假设去重后6笔",
            "去重后已确认6笔或7笔",
            "去重后6笔，去重后又确认7笔",
            "去重后6笔，另称7笔",
            "去重后6笔左右",
            "去重后未确认6笔",
            "去重后不超过6笔",
            "并非去重后6笔",
            "去重后有6户",
            "去重后6.5笔",
            "去重后只有-6笔",
            "去重后实际笔数为6.5",
        ):
            with self.subTest(assertion=assertion):
                self.assertIsNone(preview(f"{assertion}，每笔手续费2元，求合计。", None))
        self.assertIsNone(preview("每笔手续费3元，费率改为千分之一，实际去重后8行，求总额。", None))
        self.assertEqual(preview("去重前8笔，去重后6笔，每笔手续费改为2元，求总额。", None)["fee_total"], 12)

    def test_other_unit_prices_are_not_substituted_for_the_fee(self):
        self.assertIsNone(preview("去重后6笔，保险费改为每笔12元，求手续费合计。", None))
        self.assertIsNone(preview("去重后6笔和7笔，每笔手续费2元，求合计。", None))
        self.assertEqual(
            preview("去重后6笔，手续费每笔2元，保险费改为每笔12元，列出手续费合计。", None)["fee_total"],
            12,
        )
