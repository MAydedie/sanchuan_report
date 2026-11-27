"""Check scope changes against an unrelated warehouse schema, without a provider or case catalog."""

import unittest
from types import SimpleNamespace

from reportprep.services.calculation_scope import calculation_scope_hints, check_calculation_scope


class CalculationScopeTest(unittest.TestCase):
    columns = {
        "r": {
            "created_date": "创建日期",
            "ship_date": "出库日期",
            "received_at": "签收时间",
            "dept_id": "部门编号",
            "team_no": "班组编号",
            "qty": "件数",
            "amount": "金额",
            "weight": "净重",
        }
    }
    tables = {"r": {"table": "warehouse.shipments"}}

    def issue(self, text, op, fields, *, rule="", rule_op=None, guard="", quote=None, detail="", expr=""):
        step = SimpleNamespace(
            op=op, fields=["r." + x for x in fields], quote=quote or text, expression=expr, detail=detail
        )
        atom = {"detail": rule, "tables": ["warehouse.shipments"], "op": rule_op or op, "guard": guard}
        return check_calculation_scope(
            atom if rule else None,
            step,
            text=text,
            grain="模型描述为逐笔",
            physical=self.columns,
            tables=self.tables,
        )

    def test_changing_date_rejects_an_overlapping_rule_with_other_valid_fields(self):
        text = "按出库日期筛选；照常展示创建日期和金额。"
        self.assertTrue(
            self.issue(
                text,
                "time_window",
                ["ship_date", "amount"],
                rule="按 created_date 限定时间并要求 ship_date 非空。",
            )
        )
        self.assertIsNone(self.issue(text, "time_window", ["ship_date"]))
        self.assertIsNone(self.issue(text, "time_window", ["ship_date"], rule="按照 ship_date 限定。"))
        self.assertTrue(self.issue(text, "time_window", ["created_date"]))
        self.assertTrue(
            self.issue(
                text,
                "time_window",
                ["created_date", "ship_date"],
                expr="BETWEEN(r.created_date, PARAM('开始'), PARAM('结束')) and NOT_NULL(r.ship_date)",
            )
        )
        self.assertIsNone(self.issue(text, "project", ["created_date"]))
        self.assertIsNone(self.issue("显示出库日期，按创建日期排序。", "time_window", ["received_at"]))
        self.assertTrue(self.issue("原来按创建日期；改按出库日期筛选。", "time_window", ["created_date"]))

    def test_scoped_branches_and_required_boundary(self):
        text = "甲分支按签收日期筛选；乙分支按出库日期筛选。"
        self.assertIsNone(self.issue(text, "time_window", ["received_at"], quote="甲分支按签收日期筛选"))
        self.assertTrue(self.issue(text, "time_window", ["received_at"], quote="乙分支按出库日期筛选"))
        rule = "包含两端，从开始日到结束日加 1 天。"
        self.assertTrue(
            self.issue(text, "time_window", ["ship_date"], rule=rule, guard="仅需求明确该边界时可采用。")
        )
        self.assertIsNone(
            self.issue(
                "按出库日期筛选，结束日加1天，区间包含两端。",
                "time_window",
                ["ship_date"],
                rule=rule,
                guard="仅需求明确该边界时可采用。",
            )
        )

    def test_group_keys_and_intermediate_grain(self):
        self.assertTrue(
            self.issue("每个部门一行。", "group", ["dept_id"], rule="按 dept_id 和 team_no 分组。")
        )
        self.assertIsNone(self.issue("每个部门一行。", "group", ["dept_id"], rule="按 dept_id 分组。"))
        self.assertTrue(self.issue("按部门和班组分组。", "group", ["dept_id"]))
        self.assertIsNone(self.issue("按部门和班组分组。", "group", ["dept_id", "team_no"]))

    def test_row_phrasing_keeps_only_the_business_axis(self):
        for wording in (
            "每个部门出一行",
            "每个部门各占一行",
            "每个部门列一行",
            "每个部门显示一行",
            "每个部门各自汇总成一行",
            "每个部门只输出一行并展示金额",
            "每一位班组长列出一行",
        ):
            with self.subTest(wording=wording):
                hints = calculation_scope_hints(wording)["row_grains"]
                self.assertEqual([h["axes"] for h in hints], [["班组长" if "班组长" in wording else "部门"]])
                if "部门" in wording:
                    self.assertIsNone(self.issue(wording, "group", ["dept_id"]))
                    self.assertTrue(self.issue(wording, "group", ["team_no"]))
        self.assertEqual(calculation_scope_hints("每个部门展示所有第一行业的信息。")["row_grains"], [])

    def test_filter_window_and_non_null_checks_are_distinct(self):
        text = "按出库日期筛选；创建日期必须非空。"
        self.assertTrue(self.issue(text, "filter", ["created_date"], expr="r.created_date >= PARAM('开始')"))
        self.assertIsNone(self.issue(text, "filter", ["ship_date"], expr="r.ship_date >= PARAM('开始')"))
        self.assertTrue(self.issue(text, "filter", ["created_date"], detail="按创建日期筛选。"))
        self.assertIsNone(self.issue(text, "filter", ["created_date"], detail="要求创建日期非空。"))
        self.assertIsNone(self.issue(text, "filter", ["created_date"], expr="NOT_NULL(r.created_date)"))
        self.assertIsNone(self.issue(text, "filter", ["created_date"], expr="r.created_date != None"))
        self.assertIsNone(self.issue(text, "filter", ["created_date", "amount"], expr="r.amount > 0"))

    def test_scoped_subquery_and_historical_detail_grain(self):
        self.assertIsNone(
            self.issue(
                "每个部门一行。", "group", ["team_no"], quote="部门", rule="先按 team_no 分组，再向上汇总。"
            )
        )
        self.assertTrue(self.issue("按部门去重。", "distinct", ["dept_id"], rule="历史去重为整行 DISTINCT。"))
        self.assertTrue(
            self.issue(
                "每个部门一行。",
                "total",
                ["amount"],
                rule_op="aggregate_append",
                rule="从去重明细计算金额后追加总计。",
            )
        )

    def test_explicit_empty_sum_and_count_are_distinct(self):
        rule = "追加总计；空集 SUM 为 NULL、计数为 0。"
        self.assertTrue(self.issue("无记录时金额合计为0。", "total", ["amount"], rule=rule))
        self.assertIsNone(self.issue("无记录时计数为零。", "total", ["amount"], rule=rule))
        self.assertIsNone(self.issue("无记录时金额合计保留空值。", "total", ["amount"], rule=rule))

    def test_period_grouping_needs_a_time_bucket(self):
        self.assertTrue(self.issue("按月汇总。", "group", ["ship_date"], detail="按出库日期原值分组。"))
        self.assertIsNone(self.issue("按月汇总。", "group", ["ship_date"], detail="按出库日期的年月分组。"))

    def test_expression_cannot_overrule_null_prose_or_cross_scopes(self):
        text = "金额为空时保留NULL。"
        self.assertTrue(
            self.issue(
                text, "derive", ["amount"], detail=text, expr="WHEN(NOT_NULL((r.amount)), r.amount, 0)"
            )
        )
        self.assertTrue(self.issue(text, "derive", ["amount"], detail=text, expr="COALESCE(r.amount,0)"))
        self.assertIsNone(
            self.issue(text, "derive", ["weight"], detail="计算净重", expr="COALESCE(r.weight,0)")
        )
        self.assertIsNone(
            self.issue("没有记录时计数为0。", "derive", ["amount"], expr="COALESCE(r.amount,0)")
        )
        self.assertTrue(
            self.issue("空集金额合计保留NULL。", "total", ["amount"], expr="COALESCE(SUM(r.amount), 0)")
        )

    def test_scope_hints_cite_actual_source(self):
        text = "不按创建日期，改按出库日期筛选；每个班组一行，金额为空时不要补零。"
        hints = calculation_scope_hints(text)
        self.assertTrue(all(hints.values()))
        self.assertEqual(
            [(d["role"], d["use"]) for d in hints["date_windows"]], [("创建", "excluded"), ("出库", "window")]
        )
        self.assertTrue(all(row["quote"] in text for rows in hints.values() for row in rows))
