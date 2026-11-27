"""Business-role evidence and scope validation in a complete graph packet."""

import unittest
from types import SimpleNamespace

from reportprep.models import PreprocessRequest
from reportprep.services.plans import PlanBuilder
from reportprep.services.rule_engine import Choice, RuleEngine
from reportprep.services.role_handoff import entity_group_keys, requested_lookups


class HandoffTest(unittest.TestCase):
    def test_same_label_distinct_entities_and_explicit_label_grouping(self):
        lookup = {
            "source_table_ref": "orders",
            "target_table_ref": "agents",
            "display_column": "label",
            "requirement_span": "代理人",
            "ambiguous_source": False,
            "source_columns": ["agent_code"],
            "key_pairs": [],
        }
        step = SimpleNamespace(op="group", fields=["agents.label", "orders.month"])
        ddl = {"orders": {"agent_code": "代理人编号", "month": "月份"}}
        self.assertEqual(
            entity_group_keys("每位代理人出一行，表头显示代理人姓名。", step, [lookup], ddl),
            {"agents.label": ("orders.agent_code",)},
        )
        for text in ("每位代理人显示名字，按代理人姓名汇总。", "同名代理人合并成一行。"):
            self.assertFalse(entity_group_keys(text, step, [lookup], ddl))
        dedup = SimpleNamespace(op="distinct", fields=["agents.label", "orders.unit_no"])
        self.assertEqual(
            entity_group_keys("每位代理人一行，同一货件仅计一次。", dedup, [lookup], ddl),
            {"agents.label": ("orders.agent_code",)},
        )
        self.assertFalse(entity_group_keys("每位代理人一行，展示列整行去重。", dedup, [lookup], ddl))

    def assemble(self, text, choice, *, hint=None):
        req = PreprocessRequest(text=text)
        records = {
            "created_date": "创建日期",
            "posted_date": "过账日期",
            "amount": "金额",
            "approver": "审批人编号",
        }
        schema = {"x.ledger": {"columns": records}, "y.person": {"columns": {"name": "姓名", "id": "编号"}}}
        tables = {
            "t1": {"table": "x.ledger", "description": "凭证", "role_candidates": [hint] if hint else []},
            "t2": {"table": "y.person", "description": "人员"},
        }
        engine = RuleEngine.__new__(RuleEngine)
        engine.schema = SimpleNamespace(tables=schema)
        packet = PlanBuilder.base_packet(req, "x")
        packet["match_trace"] = {"case_ids": [], "rule_ids": []}
        return engine._materialize(req, packet, tables, {}, {}, Choice.model_validate(choice))

    def test_display_name_adds_directory_but_no_unproven_key_or_join_kind(self):
        hint = {
            "target": "y.person",
            "target_unique": True,
            "needs_lookup": True,
            "role": "审批人",
            "quote": "审批人",
            "basis": "ddl_role_column",
            "display_column": "name",
            "source_columns": ["approver"],
            "key_pairs": [],
            "unresolved": ["编号是否对应主键待核。"],
        }
        plan = self.assemble(
            "列出每张凭证的审批人姓名。",
            {
                "tables": {"t1": ["amount"]},
                "grain": "每张凭证",
                "steps": [{"op": "project", "quote": "审批人姓名", "detail": "显示审批人姓名"}],
            },
            hint=hint,
        )
        self.assertEqual(plan.request["result_databases"], ["x", "y"])
        self.assertEqual(plan.graph_hints["role_lookups"][0]["source_columns"], ["approver"])
        self.assertEqual(len(plan.graph_hints["joins"]), 1)
        self.assertNotIn("selector", plan.graph_hints["joins"][0])
        self.assertNotIn("join_kind", plan.graph_hints["joins"][0])
        for override in ({"needs_lookup": False}, {"target_unique": False}):
            self.assertEqual(
                requested_lookups(
                    "审批人",
                    ["t1"],
                    {
                        "t1": {"table": "x.ledger", "role_candidates": [{**hint, **override}]},
                        "t2": {"table": "y.person"},
                    },
                ),
                [],
            )

    def test_date_mismatch_and_dependent_total_are_deferred_but_projection_survives(self):
        text = "按过账日期筛选，不按创建日期；输出金额和合计。"
        plan = self.assemble(
            text,
            {
                "grain": "逐张",
                "tables": {"t1": ["amount"]},
                "steps": [
                    {
                        "op": "time_window",
                        "quote": "按过账日期筛选",
                        "detail": "限制日期",
                        "fields": ["t1.created_date"],
                    },
                    {
                        "op": "sum",
                        "quote": "合计",
                        "detail": "按区间合计",
                        "inputs": [0],
                        "fields": ["t1.amount"],
                    },
                    {"op": "project", "quote": "金额", "detail": "金额", "fields": ["t1.amount"]},
                ],
            },
        )
        self.assertEqual(plan.status, "ready_for_match")
        self.assertEqual([s["op"] for s in plan.semantics["steps"]], ["project"])
        self.assertEqual([s["op"] for s in plan.semantics["pending_steps"]], ["time_window", "sum"])
        self.assertTrue(plan.semantics["partial"])
        self.assertTrue(plan.semantics["requested_scope"]["date_windows"])

    def test_disguised_zero_amount_cannot_pass_as_a_null_preserving_total(self):
        plan = self.assemble(
            "空集金额合计保留NULL。",
            {
                "grain": "全期",
                "tables": {"t1": ["amount"]},
                "steps": [
                    {
                        "op": "total",
                        "quote": "空集金额合计保留NULL",
                        "detail": "空集金额合计保留NULL",
                        "fields": ["t1.amount"],
                        "expression": "COALESCE(SUM(t1.amount), 0)",
                    }
                ],
            },
        )
        self.assertEqual(plan.status, "needs_clarification")
        self.assertFalse(plan.semantics["steps"])
        self.assertEqual(plan.semantics["pending_steps"][0]["op"], "total")
