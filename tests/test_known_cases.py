"""Regression coverage for replaying a reviewed requirement with its full extraction evidence."""

import unittest
from pathlib import Path

from reportprep.models import PreprocessRequest
from reportprep.services.catalog import Catalog
from reportprep.services.known_cases import index_reviewed_requests, reviewed_request_key
from reportprep.services.plans import PlanBuilder
from reportprep.services.preprocessor import Preprocessor


class ReviewedRequirementsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog(Path(__file__).resolve().parents[1] / "data" / "knowledge.json")

    def test_only_complete_unique_requirements_match(self):
        for cid, case in self.catalog.cases.items():
            with self.subTest(cid=cid):
                request = case["request"]
                self.assertEqual(self.catalog.exact_case(request), cid)
                self.assertEqual(self.catalog.exact_case("\n" + request.removesuffix("。") + "\t"), cid)
                self.assertEqual(self.catalog.exact_case(request.replace("，", "，\n")), cid)
                self.assertIsNone(self.catalog.exact_case(cid))
                self.assertIsNone(self.catalog.exact_case(case["title"]))
                self.assertIsNone(self.catalog.exact_case(request + "只按月汇总。"))
        duplicate = {"a": {"request": "统计用水量"}, "b": {"request": "统计用水量。"}}
        self.assertIsNone(index_reviewed_requests(duplicate)["统计用水量"])

    def test_layout_never_removes_signs_identifiers_or_quoted_spaces(self):
        key = reviewed_request_key
        self.assertEqual(key("按日统\n计"), key("按日统计。"))
        for changed in (
            "金额>=1 且编号`A B`", "金额>-1 且编号`A B`", "金额>=-1 且编号`AB`", "金额>=-1 且编号`a B`",
        ):
            self.assertNotEqual(key(changed), key("金额>=-1 且编号`A B`"))
        self.assertNotEqual(key("按 A B 分组"), key("按 AB 分组"))

    def test_auto_accepts_documented_bindings_without_changing_the_historical_rate(self):
        processor = Preprocessor(self.catalog.directory / "knowledge.json", None)
        text = self.catalog.cases["17"]["request"]
        self.assertEqual(processor._mode(PreprocessRequest(text=text, parameters={"hh": "sample", "st_date": "2024-01-01"})), "templates")
        self.assertEqual(processor._mode(PreprocessRequest(text=text, parameters={"fee_per_detail": 15})), "rules_only")

    def test_every_replay_includes_all_active_sql_blocks_and_physical_tables(self):
        for cid, case in self.catalog.cases.items():
            with self.subTest(cid=cid):
                builder = PlanBuilder(self.catalog, PreprocessRequest(text=case["request"]))
                builder.replay(cid)
                builder.add_case_analysis(cid)
                plan = builder.finish([cid], [])
                source = [b for b in self.catalog.extracted[cid]["sql_blocks"] if b["role"] != "unused"]
                parsed = plan["semantics"]["parsed_sql_blocks"]
                self.assertEqual(len(parsed), len(source))
                dictionary = self.catalog.extracted[cid].get("output_dictionary")
                if dictionary:
                    self.assertEqual(plan["semantics"]["output_dictionary"]["fields"], dictionary["fields"])
                evidence = {item["id"]: item for item in plan["evidence"]}
                for block, expected in zip(parsed, source):
                    for field in (
                        "role", "tables", "joins", "scopes", "operations", "projections",
                        "optional_conditions", "bound_parameters",
                    ):
                        self.assertEqual(block[field], expected[field])
                    reference = evidence[block["evidence_refs"][0]]
                    self.assertEqual(reference["lines"], [expected["start_line"], expected["end_line"]])
                hints = [hint["selector"]["properties"] for hint in plan["graph_hints"]["tables"]]
                actual = {item["database"] + "." + item["table"] for item in hints}
                self.assertEqual(actual, {name for block in source for name in block["tables"]})
