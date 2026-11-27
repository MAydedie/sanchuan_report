"""Regression checks for the distinction between unobserved rows and a present all-NULL group."""

import copy
import unittest
from types import SimpleNamespace

from reportprep.services.calculation_scope import calculation_scope_hints, preserve_empty_groups

WEIGHT = "plant.inspections.net_weight"
LINE = "plant.inspections.line_id"
TEXT = "每条产线一行，求合格样本的净重平均值；没有填净重的样本跳过，全部没填就显示空。"


def step(sid, op, fields, quote, inputs=(), expression=""):
    return {
        "id": sid,
        "op": op,
        "inputs": list(inputs),
        "evidence_refs": ["input", "ddl-r"],
        "args": {"fields": fields, "requirement_span": quote, "detail": quote, "expression": expression},
    }


def packet():
    return SimpleNamespace(
        status="ready_for_match",
        semantics={
            "steps": [
                step("w", "filter", ["plant.inspections.accepted"], "合格样本"),
                step("f", "filter", [WEIGHT], "没有填净重的样本跳过"),
                step("g", "group", [LINE], "每条产线一行"),
                step("a", "average", [WEIGHT], "求合格样本的净重平均值"),
            ]
        },
        graph_hints={
            "tables": [
                {
                    "ref": "r",
                    "column_names": ["net_weight", "line_id", "accepted"],
                    "selector": {"properties": {"database": "plant", "table": "inspections"}},
                }
            ]
        },
        open_items=[],
    )


class GroupNullPolicyTest(unittest.TestCase):
    def test_missing_values_stay_inside_avg_and_other_filters_survive(self):
        p = packet()
        before = copy.deepcopy(p.semantics["steps"][0])
        preserve_empty_groups(p, TEXT)
        condition, group, avg = p.semantics["steps"]
        self.assertEqual(condition, before)
        self.assertEqual(group["inputs"], ["w"])
        self.assertEqual(avg["inputs"], ["g"])
        policy = avg["args"]["null_policy"]
        self.assertTrue(policy["keep_group"])
        self.assertEqual(policy["aggregate_input"], "skip_null")
        self.assertIsNone(policy["all_null_result"])
        self.assertTrue(all(q in TEXT for q in policy["requirement_spans"]))
        self.assertEqual(preserve_empty_groups(p, TEXT).semantics["steps"], [condition, group, avg])
        self.assertIn("all_null_group", [s["axis"] for s in calculation_scope_hints(TEXT)["null_policies"]])

    def test_rewire_bound_not_null_predicate_without_orphaning_upstream_conditions(self):
        p = packet()
        _, filt, group, avg = p.semantics["steps"]
        filt["args"]["expression"] = "NOT_NULL(r.net_weight)"
        filt["inputs"] = ["w"]
        group["inputs"] = ["f"]
        avg["inputs"] = ["g"]
        preserve_empty_groups(p, TEXT)
        self.assertEqual([s["id"] for s in p.semantics["steps"]], ["w", "g", "a"])
        self.assertEqual(group["inputs"], ["w"])
        self.assertEqual(avg["inputs"], ["g"])

    def test_uncertain_dependencies_or_predicates_remain_for_review(self):
        for change in ("mixed", "missing", "branch", "amount", "another_metric"):
            with self.subTest(change=change):
                p = packet()
                _, filt, group, avg = p.semantics["steps"]
                if change == "mixed":
                    filt["args"]["expression"] = "NOT_NULL(r.net_weight) and r.accepted == 1"
                elif change == "missing":
                    filt["args"]["fields"] = []
                elif change == "branch":
                    p.semantics["steps"].append(step("other", "count", [LINE], "样本", ("f",)))
                elif change == "another_metric":
                    avg["args"]["expression"] = "AVG(r.line_id)"
                else:
                    filt["args"]["detail"] += "，且净重必须大于零"
                before = copy.deepcopy(p.semantics["steps"])
                preserve_empty_groups(p, TEXT)
                self.assertEqual(p.semantics["steps"], before)
                self.assertTrue(p.open_items)

    def test_value_zero_and_absent_group_have_independent_semantics(self):
        for question in (
            "只要有读数的产线，栏位为0也参与平均。",
            "合格样本净重求平均，无记录时返回空。",
            "按产线平均，全部没填不要显示空。",
        ):
            p = packet()
            before = copy.deepcopy(p.semantics)
            preserve_empty_groups(p, question)
            self.assertEqual(p.semantics, before)
