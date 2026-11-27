"""Rule assembly contracts with a standalone synthetic warehouse schema."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from reportprep.models import PreprocessRequest
from reportprep.llm.client import DeepSeekError
from reportprep.services.plans import PlanBuilder
from reportprep.services.rule_engine import Choice, EdgeChoice, RuleEngine, distinct_edges, verify_expression
from reportprep.services.rule_library import RuleLibrary
from reportprep.services.rule_retrieval import candidates


class RuleEngineContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = "db_yzl2_tenant_851315"
        self.fact = self.db + ".scale_log"
        self.dim = self.db + ".employee"
        ddl = {
            "tables": {
                self.fact: {
                    "kind": "table",
                    "description": "过磅业务记录",
                    "columns": {
                        "id": "主键",
                        "operator": "操作人",
                        "reviewer": "审核人",
                        "weight": "净重",
                        "tenant_id": "租户",
                        "amount": "金额",
                    },
                },
                self.dim: {
                    "kind": "table",
                    "description": "员工",
                    "columns": {"id": "主键", "tenant_id": "租户", "title": "姓名"},
                },
            }
        }
        (self.root / "schema_catalog.json").write_text(json.dumps(ddl, ensure_ascii=False), encoding="utf-8")
        self.llm = AsyncMock()
        self.engine = RuleEngine(self.root, self.llm, use_rules=False)
        self.req = PreprocessRequest(text="列出每笔过磅的净重、操作人和审核人，每吨130元。")
        self.tables = {
            "t1": ddl["tables"][self.fact] | {"table": self.fact},
            "t2": ddl["tables"][self.dim] | {"table": self.dim},
        }

    def assemble(self, choice, edges=None):
        p = PlanBuilder.base_packet(self.req, self.db)
        p["match_trace"] = {"case_ids": [], "rule_ids": []}
        return self.engine._materialize(
            self.req, p, self.tables, edges or {}, {}, Choice.model_validate(choice)
        )

    def test_scoped_literals_and_hallucinated_fields_are_rejected(self):
        step = {
            "op": "derive",
            "quote": "每吨130元",
            "detail": "按30元收费",
            "fields": ["t1.weight"],
            "expression": "30 * t1.weight",
        }
        plan = self.assemble({"grain": "每笔过磅", "tables": {"t1": ["weight"]}, "steps": [step]})
        args = plan.semantics["steps"][0]["args"]
        self.assertEqual(args["detail"], step["quote"])
        self.assertNotIn("expression", args)
        self.assertTrue(plan.open_items)
        self.assertTrue(verify_expression("130 * t1.weight", {"t1.weight"}, step["quote"]))
        self.assertFalse(verify_expression("COALESCE(t1.weight,None)", {"t1.weight"}, step["quote"]))
        self.assertFalse(verify_expression("t1.hidden", {"t1.weight"}, step["quote"]))

    def test_fabricated_pair_is_only_an_unbound_intent(self):
        plan = self.assemble(
            {
                "grain": "每笔过磅",
                "tables": {"t1": ["amount"], "t2": ["title"]},
                "joins": [
                    {"left": "t1.amount", "right": "t2.title", "purpose": "取操作人", "quote": "操作人"}
                ],
                "steps": [{"op": "project", "quote": "净重", "detail": "净重", "fields": ["t1.weight"]}],
            }
        )
        edge = plan.graph_hints["joins"][0]
        self.assertNotIn("selector", edge)
        self.assertNotIn("candidate_keys", edge["expression_hint"])
        self.assertEqual(edge["binding_state"], "awaiting_graph")

    async def test_provider_denial_has_no_retry_and_recovers_grounded_original(self):
        for status in (401, 402):
            with self.subTest(status=status):
                self.llm.generate_json.reset_mock()
                self.llm.generate_json.side_effect = DeepSeekError(
                    "credential-placeholder", provider_status=status
                )
                result = await self.engine.prepare_one(PreprocessRequest(text="列出每笔过磅业务记录。"))
                self.assertEqual(self.llm.generate_json.await_count, 1)
                self.assertTrue(result.semantics["partial"])
                self.assertEqual(result.status, "ready_for_match")
                self.assertEqual(result.match_trace["degradation_reason"], "provider_failure")
                diagnostic = result.match_trace["diagnostics"][0]
                self.assertEqual((diagnostic["stage"], diagnostic["http_status"]), ("intent", status))
                self.assertNotIn("credential-placeholder", result.model_dump_json())
                self.assertEqual(result.graph_hints["joins"], [])

    async def test_planner_http_error_does_not_ask_user_to_fix_model_service(self):
        self.llm.generate_json.side_effect = [{"facets": []}, DeepSeekError("HTTP 402", provider_status=402)]
        result = await self.engine.prepare_one(PreprocessRequest(text="过磅业务"))
        self.assertEqual(result.status, "needs_clarification")
        self.assertEqual(result.match_trace["retry_stage"], "model_preprocessing")
        self.assertEqual(result.match_trace["diagnostics"][0]["stage"], "planner")
        self.assertEqual(self.llm.generate_json.await_count, 2)
        self.assertEqual(result.semantics["steps"], [])
        self.assertEqual(result.graph_hints["joins"], [])

    async def test_planner_repairs_one_schema_or_identifier_error(self):
        req = PreprocessRequest(text="列出每笔过磅业务记录。")
        self.llm.generate_json.side_effect = [
            {"facets": []},
            {"tables": ["not a mapping"]},
            {"grain": "每条", "tables": {"invented": []}, "steps": []},
        ]
        result = await self.engine.prepare_one(req)
        self.assertTrue(result.semantics["partial"])
        self.assertEqual(
            [x["kind"] for x in result.match_trace["diagnostics"]], ["invalid_structure", "invalid_candidate"]
        )
        self.assertEqual(result.match_trace["degradation_reason"], "model_output_failure")
        self.assertEqual(self.llm.generate_json.await_count, 3)
        self.assertNotIn("invented", str(result.graph_hints))

    def test_reverse_duplicates_prefer_reviewed_scope_key_without_combining_roles(self):
        choice = EdgeChoice(purpose="取操作人", quote="操作人")
        a = {"left": "t1", "right": "t2", "keys": [["operator", "id"]], "historical": False}
        b = {
            "left": "t2",
            "right": "t1",
            "keys": [["id", "operator"], ["tenant_id", "tenant_id"]],
            "historical": True,
        }
        c = {**a, "keys": [["reviewer", "id"]]}
        chosen = distinct_edges(
            [(choice, a), (choice, b), (EdgeChoice(purpose="取审核人", quote="审核人"), c)]
        )
        self.assertEqual([e for _, e in chosen], [b, c])

    async def test_no_templates_or_rules_are_needed_for_directory_control(self):
        req = PreprocessRequest(text="查看过磅业务记录，逐笔展示净重。")

        async def reply(msgs):
            body = json.loads(msgs[1]["content"])
            if "entity_directory" in body:
                self.assertNotIn("operation_rules", body)
                return {
                    "entity_ids": [self.engine.entities.index(self.fact)],
                    "facets": [{"quote": "过磅", "terms": ["称重"]}],
                }
            self.assertFalse(body["operation_rules"])
            tag = next(i for i, t in body["table_candidates"].items() if t["table"] == self.fact)
            return {
                "grain": "每笔过磅",
                "tables": {tag: ["weight"]},
                "steps": [
                    {"op": "project", "quote": "净重", "detail": "输出净重", "fields": [tag + ".weight"]}
                ],
            }

        self.llm.generate_json.side_effect = reply
        result = await self.engine.prepare_one(req)
        self.assertEqual(result.status, "ready_for_match")
        self.assertEqual(result.match_trace["planning_mode"], "schema_only")
        self.assertEqual(result.match_trace["case_ids"], [])
        self.assertEqual(result.semantics["steps"][0]["args"]["fields"], [self.fact + ".weight"])

    async def test_planner_gets_optional_role_evidence_per_table_and_can_adopt_one(self):
        def atom(table, role, token):
            return {
                "id": token,
                "tables": [table],
                "kind": "anchor",
                "role": role,
                "guard": "同一业务事件",
                "requirements": [["scale"]],
                "excludes": [],
                "evidence": [{"source": "warehouse.md", "lines": [8, 9]}],
            }

        bundle = {
            "default_database": self.db,
            "allowed_databases": [self.db],
            "guards": [],
            "concept_patterns": {"scale": "过磅"},
            "rules": [
                atom(self.fact, "过磅主流水", "scale-role"),
                atom(self.dim, "过磅审核人", "staff-role"),
            ],
        }
        path = self.root / "portable_rules.json"
        path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        engine = RuleEngine(self.root, self.llm)
        req = PreprocessRequest(text="列出每笔过磅业务记录的净重。")

        async def reply(msg):
            p = json.loads(msg[1]["content"])
            if "entity_directory" in p:
                return {"facets": []}
            ts = p["table_candidates"]
            tag = next(i for i, t in ts.items() if t["table"] == self.fact)
            role = ts[tag]["anchor_candidates"][0]
            self.assertEqual(
                (role["role"], role["request_quotes"], role["guard"]),
                ("过磅主流水", ["过磅"], "同一业务事件"),
            )
            self.assertNotIn("warehouse.md", str(p))
            self.assertIn("staff-role", str(ts))
            return {
                "grain": "每笔过磅",
                "tables": {tag: ["weight"]},
                "anchors": {tag: role["id"]},
                "steps": [
                    {"quote": "净重", "detail": "输出净重", "op": "project", "fields": [tag + ".weight"]}
                ],
            }

        self.llm.generate_json.side_effect = reply
        result = await engine.prepare_one(req)
        (hint,) = result.graph_hints["tables"]
        self.assertEqual(hint["role"], "过磅主流水")
        self.assertIn("scale-role-0", hint["evidence_refs"])
        self.assertEqual(result.match_trace["rule_ids"], ["scale-role"])
        self.assertTrue(any(r["source"] == "warehouse.md" for r in result.evidence))

        # A quoted alias may suggest a table role. It cannot authorize an operation,
        # or override a negation in the original.
        lib = RuleLibrary(path)
        facets = [{"quote": "称一下重量", "terms": ["过磅"]}]
        tables, rules = candidates(engine.schema, lib, "称一下重量", facets)
        roles = next(t["anchor_candidates"] for t in tables.values() if t["table"] == self.fact)
        self.assertEqual(roles[0]["basis"], "paraphrase_with_catalog_support")
        self.assertEqual(roles[0]["request_quotes"], ["称一下重量"])
        self.assertFalse(rules)
        tables, rules = candidates(engine.schema, lib, "不要称一下重量", facets)
        self.assertFalse(any(t["anchor_candidates"] for t in tables.values()))

    def test_reviewed_columns_survive_field_limit_and_aspect_cues_only_supply_anchor(self):
        # Unrelated warehouse vocabulary; both important fields are beyond the normal first 28.
        directory = json.loads((self.root / "schema_catalog.json").read_text(encoding="utf-8"))
        directory["tables"][self.fact]["columns"] = {
            **{f"x{i}": "数据" for i in range(75)},
            "created_by": "",
            "actual_weight": "",
            "weigh_owner": "",
            "scope_key": "",
        }
        (self.root / "schema_catalog.json").write_text(
            json.dumps(directory, ensure_ascii=False), encoding="utf-8"
        )
        baserule = {
            "tables": [self.fact],
            "requirements": [["material"]],
            "excludes": [],
            "guard": "仅在领料业务中核定",
            "evidence": [{"source": "warehouse.md", "lines": [10, 11]}],
        }
        atoms = [
            {**baserule, "kind": "anchor", "role": "领料记录", "id": "a"},
            {
                **baserule,
                "kind": "operation",
                "op": "sum",
                "detail": "汇总 actual_weight，不包含不存在的 weight_hint",
                "id": "o",
            },
            {
                **baserule,
                "kind": "relation",
                "tables": [self.fact, self.dim],
                "id": "j",
                "left": {"table": self.fact, "column_or_key": "weigh_owner+scope_key"},
                "right": {"table": self.dim, "column_or_key": "id+tenant_id"},
            },
        ]
        bundle = {
            "default_database": self.db,
            "allowed_databases": [self.db],
            "guards": [],
            "concept_patterns": {"material": "领料"},
            "rules": atoms,
        }
        path = self.root / "portable_rules.json"
        path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        engine = RuleEngine(self.root, self.llm)
        literal, rules = candidates(engine.schema, engine.library, "逐笔展示领料", [])
        cols = next(t["columns"] for t in literal.values() if t["table"] == self.fact)
        self.assertTrue({"created_by", "weigh_owner", "scope_key", "actual_weight"} <= cols.keys())
        self.assertNotIn("weight_hint", cols)
        self.assertLessEqual(len(cols), 40)
        for text, quote in (("逐笔展示领过料的办理记录", "领过料"), ("哪些人领了料", "领了料")):
            hints, rules = candidates(engine.schema, engine.library, text, [])
            h = next(t["anchor_candidates"] for t in hints.values() if t["table"] == self.fact)
            self.assertEqual(
                [(a["basis"], a["request_quotes"]) for a in h], [("reviewed_term_aspect_variant", [quote])]
            )
            self.assertFalse(rules)
        hints, rules = candidates(engine.schema, engine.library, "不要领过料的记录，只看入库", [])
        self.assertFalse(rules)
        self.assertFalse(any(t["anchor_candidates"] for t in hints.values()))
