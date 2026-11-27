"""Verify the public dual-input workflow with an installation that has no historical case files."""

import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient
from reportprep.api.app import app, get_processor
from reportprep.models import PreprocessRequest
from reportprep.services.preprocessor import Preprocessor
from reportprep.services.relationship_evidence import structural_join_hints
from reportprep.services.rule_retrieval import bare_document_name
from reportprep.storage.schema_catalog import SchemaCatalog

DATA = Path(__file__).resolve().parents[1] / "data"


class IsolatedDeploymentTest(unittest.TestCase):
    def test_runtime_without_cases_or_templates_and_without_any_historical_rules(self):
        for mode in ("rules_only", "schema_only"):
            with self.subTest(mode=mode), TemporaryDirectory() as temp:
                directory = Path(temp)
                (directory / "contracts").mkdir()
                files = ["schema_catalog.json", "schema_keys.json", "contracts/match-request.schema.json"]
                if mode == "rules_only":
                    files.append("portable_rules.json")
                for name in files:
                    shutil.copyfile(DATA / name, directory / name)
                model = Mock()
                model.generate_json = AsyncMock(
                    side_effect=[
                        {"facets": [{"quote": "水表库存", "terms": ["水表库存"]}]},
                        {"grain": "", "tables": {}, "steps": [], "open_items": ["请明确库存盘点的单位。"]},
                    ]
                )
                proc = Preprocessor(directory / "absent-knowledge.json", model)
                q = {
                    "initial_request": "想了解水表库存。",
                    "clarification_result": "??",
                    "planning_mode": mode,
                }
                with patch.dict(app.dependency_overrides, {get_processor: lambda: proc}), TestClient(
                    app
                ) as api:
                    out = api.post("/v1/preprocess/compare", json=q)
                    self.assertEqual(out.status_code, 200, out.text)
                    for branch in out.json().values():
                        self.assertEqual(branch["match_trace"]["planning_mode"], mode)
                        self.assertEqual(branch["match_trace"]["case_ids"], [])
                    self.assertEqual(out.json()["with"]["channels"]["clarified"]["status"], "invalid")
                self.assertNotIn("catalog", proc.__dict__)
                payload = json.loads(model.generate_json.await_args.args[0][1]["content"])
                self.assertTrue(payload["table_candidates"])
                self.assertNotIn("cases", payload)
                if mode == "schema_only":
                    self.assertFalse(payload["operation_rules"])

    def test_default_dispatch_uses_rules_on_new_requests_and_keeps_the_explicit_off_switch(self):
        proc = Preprocessor(DATA / "knowledge.json", None)
        exact = next(iter(proc.catalog.cases.values()))["request"]
        self.assertEqual(proc._mode(PreprocessRequest(text=exact)), "templates")
        self.assertEqual(proc._mode(PreprocessRequest(text=exact, planning_mode="rules_only")), "rules_only")
        self.assertEqual(
            proc._mode(PreprocessRequest(text="按周分析仓库的调拨明细，只看已入库记录。")), "rules_only"
        )
        self.assertEqual(proc._mode(PreprocessRequest(text="请按补卡报表原口径复现。")), "templates")
        self.assertEqual(
            proc._mode(PreprocessRequest(text="按补卡报表原口径，手续费每笔五元。")), "rules_only"
        )
        self.assertEqual(proc._mode(PreprocessRequest(text=exact, parameters={"日期": "本周"})), "rules_only")

    def test_title_without_a_measure_or_source_asks_before_searching(self):
        model = Mock()
        model.generate_json = AsyncMock()
        proc = Preprocessor(DATA / "knowledge.json", model)
        with patch.dict(app.dependency_overrides, {get_processor: lambda: proc}), TestClient(app) as api:
            result = api.post("/v1/preprocess", json={"text": "营业交接凭证", "planning_mode": "rules_only"})
            self.assertEqual(result.status_code, 200, result.text)
            packet = result.json()
            self.assertEqual(packet["status"], "needs_clarification")
            self.assertFalse(packet["graph_hints"]["tables"])
            self.assertTrue(packet["open_items"])
        model.generate_json.assert_not_awaited()
        self.assertFalse(bare_document_name(PreprocessRequest(text="按日统计凭证张数。")))

    def test_graph_candidates_keep_role_and_composite_keys_without_joining_incidental_ids(self):
        schema = Mock(spec=SchemaCatalog)
        schema.tables = {
            "example.tb_order": {
                "columns": {
                    "id": "",
                    "review_user_id": "审批人",
                    "request_user_id": "申请人",
                    "device_no": "设备编号",
                    "tenant_id": "",
                }
            },
            "example.tb_user": {"columns": {"id": "", "real_name": "", "tenant_id": ""}},
            "example.tb_device": {"columns": {"device_no": "设备编号", "tenant_id": ""}},
        }
        schema.keys = {
            t: {
                "primary": ["id"] if "id" in v["columns"] else ["device_no", "tenant_id"],
                "types": {col: "bigint" for col in v["columns"]},
            }
            for t, v in schema.tables.items()
        }
        found = structural_join_hints(schema, schema.tables.keys(), "按设备看申请人、审批人")
        pairs = [f["keys"] for f in found]
        self.assertIn([["device_no", "device_no"], ["tenant_id", "tenant_id"]], pairs)
        self.assertIn([["review_user_id", "id"]], pairs)
        self.assertIn([["request_user_id", "id"]], pairs)
        self.assertNotIn([["id", "id"]], pairs)
        self.assertTrue(all(f["binding"] == "awaiting_graph" for f in found))
