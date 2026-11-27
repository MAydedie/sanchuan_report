"""Rule retrieval and its guard boundaries in a deployment without case materials."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from reportprep.extraction.portable_rules import compile_rules
from reportprep.services.rule_library import RuleLibrary

DATA = Path(__file__).resolve().parents[1] / "data"


class PortableRulesTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = RuleLibrary(DATA / "portable_rules.json")

    def test_artifact_rebuilds_and_loads_without_source_documents(self):
        compiled = compile_rules(DATA)
        self.assertEqual(compiled, json.loads((DATA / "portable_rules.json").read_text(encoding="utf-8")))
        with TemporaryDirectory() as folder:
            file = Path(folder) / "rules.json"
            file.write_text(json.dumps(compiled), encoding="utf-8")
            standalone = RuleLibrary(file)
            self.assertEqual(
                standalone.search("办理补卡要展示经办人员"), self.lib.search("办理补卡要展示经办人员")
            )
            self.assertEqual(standalone.search("17号"), [])
        for fact in self.lib.rules.values():
            self.assertTrue(fact["evidence"])
            self.assertFalse({"request", "case_ids", "sql_blocks", "grain", "steps"} & fact.keys())

    def test_same_user_entity_can_have_distinct_role_endpoints(self):
        card = self.lib.search("补发水卡要显示经办人员姓名。")
        payments = self.lib.search("按用水性质和收费员统计水量。")
        self.assertTrue(any(r.get("left", {}).get("column_or_key") == "created_by" for r in card))
        self.assertTrue(any(r.get("left", {}).get("column_or_key") == "bill_charge_worker" for r in payments))
        self.assertFalse(any(r.get("left", {}).get("column_or_key") == "created_by" for r in payments))

    def test_no_fixed_fee_guess_for_unknown_or_overridden_rates(self):
        def fixed(text):
            return [r for r in self.lib.search(text) if r.get("historical_rate")]

        self.assertTrue(fixed("补卡手续费沿用原版。"))
        self.assertFalse(fixed("请计算手续费。"))
        self.assertFalse(fixed("补卡沿用原版，但手续费改成每笔 45 元。"))
        self.assertFalse(fixed("卡表充值的提现手续费改为千分之五。"))
        self.assertFalse(fixed("不要补卡手续费，只看开票。"))

    def test_grain_or_date_changes_leave_independent_measures_available(self):
        rows = self.lib.search("本月各张账单的分档水量和小计，按账单汇总，不按片区和表册。")
        self.assertIn("conditional_sum", [r.get("op") for r in rows])
        self.assertFalse(any(r.get("op") == "group" or "结束日加" in r["label"] for r in rows))
        custom = self.lib.search("按户号去重后汇总补卡原口径的手续费总计。")
        self.assertFalse(any(r.get("op") in ("aggregate_append", "distinct") for r in custom))
        changed_time = self.lib.search("卡表更换水表按实际发生日统计，列出申请人。")
        self.assertFalse(any("created_date" in r["label"] for r in changed_time))
        self.assertTrue(any(r.get("left", {}).get("column_or_key") == "created_by" for r in changed_time))

    def test_excluding_one_source_suppresses_its_evidence_and_specialized_facts(self):
        reduced = compile_rules(DATA, ["17"])
        self.assertFalse(any(r.get("op") == "literal" for r in reduced["rules"]))
        for r in [*reduced["guards"], *reduced["rules"]]:
            self.assertFalse(any(e["source"] == "sources/17.md" for e in r["evidence"]))
