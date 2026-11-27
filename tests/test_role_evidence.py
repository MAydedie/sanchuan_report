"""Person and organization guesses must retain the requesting role and the kind of evidence."""

from pathlib import Path
from unittest import TestCase

from reportprep.services.role_evidence import identity_targets, requested_roles, role_candidates
from reportprep.services.rule_engine import DirectoryOnly
from reportprep.services.rule_library import RuleLibrary
from reportprep.services.rule_retrieval import candidates, literal_facets
from reportprep.storage.schema_catalog import SchemaCatalog

DATA = Path(__file__).resolve().parents[1] / "data"


class TestRoleEvidence(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = SchemaCatalog(DATA / "schema_catalog.json")
        cls.library = RuleLibrary(DATA / "portable_rules.json")

    def test_scoped_staff_alias_preserves_event_evidence_and_actual_phrase(self):
        q = "取补卡流水上的经手者姓名，以及业务发生日期。"
        tables, rules = candidates(self.schema, self.library, q, literal_facets(q))
        facts = next(t for t in tables.values() if t["table"].endswith(".tb_card_record"))
        (role,) = facts["role_candidates"]
        self.assertEqual(role["role"], "经办人")
        self.assertEqual(role["quote"], "经手者")
        self.assertEqual(role["key_pairs"], [["created_by", "id"]])
        self.assertEqual(role["target"], "db_user_center.tb_sys_user")
        self.assertTrue(role["target_unique"] and role["needs_lookup"])
        self.assertEqual(role["basis"], "reviewed_role_relation")
        self.assertIn(role["rule_id"], {r["id"] for r in rules if r["kind"] == "relation"})
        self.assertIn("created_by", facts["columns"])
        other = "看非水务系统新建的派车流水，列出经手者姓名。"
        _, unrelated = candidates(self.schema, self.library, other, literal_facets(other))
        self.assertFalse(any(r.get("role") == "经办人" for r in unrelated))
        ddl, _ = candidates(self.schema, DirectoryOnly(), q, literal_facets(q))
        self.assertFalse(
            any(r["basis"] == "reviewed_role_relation" for t in ddl.values() for r in t["role_candidates"])
        )

    def test_named_roles_stay_separate_and_code_only_carries_no_name_lookup(self):
        class Schema:
            event = "local.material_event"
            person = "directory.employee"
            tables = {
                event: {
                    "columns": {
                        "operator_id": "经办人",
                        "request_worker": "申请人",
                        "approve_id": "审批人",
                        "onsite_worker": "施工员",
                        "created_by": "创建人",
                    }
                },
                person: {"columns": {"id": "", "employee_name": "员工姓名"}},
            }
            keys = {event: {"foreign": [{"target": person, "keys": [["request_worker", "id"]]}]}}

        mentions = requested_roles("不查经办人，列申请人员的姓名、施工者姓名和审批人编号。")
        self.assertEqual([m["role"] for m in mentions], ["申请人", "审批人", "施工人"])
        t = identity_targets(Schema, {"local", "directory"}, mentions)
        candidates = {r["role"]: r for r in role_candidates(Schema.event, Schema, mentions, t, [])}
        self.assertEqual(candidates["施工人"]["source_columns"], ["onsite_worker"])
        self.assertEqual(candidates["施工人"]["key_pairs"], [])
        self.assertEqual(candidates["申请人"]["key_pairs"], [["request_worker", "id"]])
        self.assertFalse(candidates["审批人"]["needs_lookup"])

    def test_organization_level_remains_a_graph_question(self):
        q = "按所属水厂名称列出每条制水记录。"
        mentions = requested_roles(q)
        t = identity_targets(self.schema, self.library.allowed, mentions)
        self.assertEqual(t["organization"], {"db_user_center.tb_sys_org": "name"})
        source = next(n for n, d in self.schema.tables.items() if d["columns"].get("ltdno") == "分公司编号")
        (row,) = role_candidates(source, self.schema, mentions, t, [])
        self.assertTrue(row["target_unique"] and row["needs_lookup"])
        self.assertIn("ltdno", row["source_columns"])
        self.assertEqual(row["key_pairs"], [])
        self.assertTrue(any("层级" in s for s in row["unresolved"]))
        self.assertFalse(identity_targets(self.schema, {"other"}, mentions)["organization"])

    def test_existing_local_name_and_ambiguous_directory(self):
        class Schema:
            tables = {
                "events.record": {"columns": {"apply_user_name": "申请人名", "apply_user": "申请人"}},
                "dir.staff": {"columns": {"id": "", "staff_name": ""}},
                "dir.employee": {"columns": {"id": "", "employee_name": ""}},
            }
            keys = {}

        mentions = requested_roles("列出申请人姓名。")
        targets = identity_targets(Schema, {"events", "dir"}, mentions)
        rows = role_candidates("events.record", Schema, mentions, targets, [])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(not r["target_unique"] and not r["needs_lookup"] for r in rows))

    def test_two_named_organization_levels_require_distinct_display_evidence(self):
        class Schema:
            tables = {
                "events.reading": {
                    "columns": {
                        "plant": "所属水厂名称",
                        "dept_name": "部门名称",
                        "org_name": "组织名称",
                        "ltdno": "分公司编号",
                    }
                },
                "center.org": {"columns": {"id": "", "name": "", "parent_id": ""}},
            }
            keys = {}

        roles = requested_roles("按水厂和营业所分别列名称，同时给出所属机构、组织机构名称。")
        self.assertEqual([r["role"] for r in roles], ["水厂", "营业所", "组织"])
        targets = identity_targets(Schema, {"events", "center"}, roles)
        rows = {r["role"]: r for r in role_candidates("events.reading", Schema, roles, targets, [])}
        self.assertEqual(rows["水厂"]["local_display_columns"], ["plant"])
        self.assertFalse(rows["水厂"]["needs_lookup"])
        self.assertTrue(rows["营业所"]["needs_lookup"])
        self.assertEqual(rows["营业所"]["local_display_columns"], [])
        self.assertIn("org_name", rows["组织"]["local_display_columns"])
        self.assertFalse(rows["组织"]["needs_lookup"])

    def test_ddl_job_titles_with_shared_name_request_and_separate_identifier_list(self):
        class Schema:
            tables = {
                "lab.batch": {
                    "columns": {
                        "handoff_worker": "交接员ID",
                        "seal_worker": "封存人编号",
                        "delivery_user": "移交人",
                        "box_user": "装箱员",
                    }
                },
                "center.employee": {"columns": {"id": "", "employee_name": "员工姓名"}},
            }
            keys = {}

        text = "交接签字人和最终封存签字人都要显示真实姓名，移交人和装箱员只保留工号。"
        mentions = requested_roles(text, Schema.tables.values())
        targets = identity_targets(Schema, {"center", "lab"}, mentions)
        rows = role_candidates("lab.batch", Schema, mentions, targets, [])
        by_quote = {r["quote"]: r for r in rows}
        self.assertEqual(set(by_quote), {"交接签字人", "最终封存签字人", "移交人", "装箱员"})
        self.assertEqual(by_quote["交接签字人"]["source_columns"], ["handoff_worker"])
        self.assertEqual(by_quote["最终封存签字人"]["source_columns"], ["seal_worker"])
        self.assertTrue(any("最终" in issue for issue in by_quote["最终封存签字人"]["unresolved"]))
        self.assertEqual(
            [q for q in sorted(by_quote) if by_quote[q]["needs_lookup"]], ["交接签字人", "最终封存签字人"]
        )
        self.assertTrue(all(r["key_pairs"] == [] for r in rows))
        self.assertEqual(requested_roles("查看封存签字日期。", Schema.tables.values()), [])
