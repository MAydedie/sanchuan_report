"""Connections must be attributable to an actual question and a unique, reviewed path."""

import unittest

from reportprep.services.plan_connections import reviewed_connectors


def reviewed(left, right, purpose):
    return {
        "left": left,
        "right": right,
        "historical": True,
        "purpose": purpose,
        "match_quotes": ["入库"],
        "operands": {"left_columns": ["number"], "right_columns": ["number"]},
    }


class ReviewedConnectorTests(unittest.TestCase):
    def test_chain_uses_only_requested_tables_and_never_adds_a_duplicate(self):
        chain = {"a": reviewed("f", "b", "入库单至货品"), "b": reviewed("b", "d", "货品至类别")}
        chain["unused"] = reviewed("f", "unselected", "操作人")
        found = reviewed_connectors("按货品类别列出入库量", {"f", "b", "d"}, [("b", "f")], chain)
        self.assertEqual(found, [chain["b"]])

    def test_triangle_competing_roles_unscoped_evidence_and_independent_branches(self):
        edges = {
            "a": reviewed("a", "b", "申请"),
            "b": reviewed("b", "c", "商品"),
            "c": reviewed("c", "a", "经手"),
        }
        self.assertFalse(reviewed_connectors("入库", set("abc"), [], edges))
        edges.pop("b")
        edges["d"] = reviewed("a", "b", "审核")
        edges["c"]["match_quotes"] = []
        self.assertFalse(reviewed_connectors("入库", set("abc"), [], edges))
        self.assertFalse(reviewed_connectors("各自独立统计入库", set("ab"), [], {"a": edges["a"]}))
