"""wkb 预填行为契约：缺省关零影响；开启后命中即零模型调用，未命中走原路径。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from reportprep.models import PreprocessRequest
from reportprep.services.rule_engine import RuleEngine

from wkb.prefill import 启用, 载入判据

HIT_TEXT = "按仓库分组汇总补卡流水。"
CONFLICT_TEXT = "按仓库还是按门店分组汇总补卡流水。"


class WkbPrefillContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = "db_yzl2_tenant_851315"
        self.fact = self.db + ".scale_log"
        ddl = {
            "tables": {
                self.fact: {
                    "kind": "table",
                    "description": "补卡流水",
                    "columns": {"id": "主键", "warehouse": "仓库", "tenant_id": "租户"},
                }
            }
        }
        (self.root / "schema_catalog.json").write_text(json.dumps(ddl, ensure_ascii=False), encoding="utf-8")
        self.llm = AsyncMock()
        self.engine = RuleEngine(self.root, self.llm, use_rules=False)
        self.addCleanup(os.environ.pop, "WKB_REPORT_PREFILL", None)

    def test_switch_parsing(self):
        os.environ.pop("WKB_REPORT_PREFILL", None)
        self.assertFalse(启用())
        for off in ("off", "", "0", "false", "whatever"):
            os.environ["WKB_REPORT_PREFILL"] = off
            self.assertFalse(启用())
        for on in ("on", "ON", "1", "true"):
            os.environ["WKB_REPORT_PREFILL"] = on
            self.assertTrue(启用())

    def test_rules_file_integrity(self):
        spec = 载入判据()
        self.assertIsNotNone(spec)
        ids = {r["id"] for r in spec["规则"]}
        self.assertEqual(ids, {"P1", "P2", "P3", "P4"})
        self.assertIn("终审核对单", spec["来源"])
        self.assertIn("缺省", spec["开关"])

    async def test_switch_default_off_keeps_model_calls(self):
        os.environ.pop("WKB_REPORT_PREFILL", None)
        await self.engine.prepare_one(PreprocessRequest(text=HIT_TEXT))
        self.llm.generate_json.assert_awaited()

    async def test_switch_on_prefill_hit_skips_models(self):
        os.environ["WKB_REPORT_PREFILL"] = "on"
        result = await self.engine.prepare_one(PreprocessRequest(text=HIT_TEXT))
        self.llm.generate_json.assert_not_awaited()
        self.assertEqual(result.match_trace["selection"], "wkb_prefill")
        self.assertEqual(result.match_trace["wkb"]["rule_id"], "P1")
        self.assertEqual(result.match_trace["candidate_count"], 1)
        self.assertTrue(result.match_trace["wkb"]["prefill"])

    async def test_switch_on_intent_conflict_still_uses_models(self):
        os.environ["WKB_REPORT_PREFILL"] = "on"
        await self.engine.prepare_one(PreprocessRequest(text=CONFLICT_TEXT))
        self.llm.generate_json.assert_awaited()

    async def test_switch_on_unanchored_table_still_uses_models(self):
        os.environ["WKB_REPORT_PREFILL"] = "on"
        # 描述与表名都不在原文中：无锚定候选，不得预填。
        ddl = json.loads((self.root / "schema_catalog.json").read_text(encoding="utf-8"))
        ddl["tables"][self.fact]["description"] = "过磅业务记录"
        (self.root / "schema_catalog.json").write_text(json.dumps(ddl, ensure_ascii=False), encoding="utf-8")
        self.engine = RuleEngine(self.root, self.llm, use_rules=False)
        await self.engine.prepare_one(PreprocessRequest(text=HIT_TEXT))
        self.llm.generate_json.assert_awaited()


if __name__ == "__main__":
    unittest.main()
