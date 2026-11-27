import copy
import unittest

from evaluation.judge import valid_handoff_source
from evaluation.score_training import HERE, grade
from reportprep.models import PreprocessRequest
from reportprep.services.catalog import Catalog
from reportprep.services.plans import PlanBuilder


class TrainingOracleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = Catalog(HERE.parent / "data/knowledge.json")
        cls.packets = {}
        for case_id in ("04", "17"):
            text = catalog.cases[case_id]["request"]
            builder = PlanBuilder(catalog, PreprocessRequest(text=text, tenant="851315"))
            builder.replay(case_id)
            builder.add_case_analysis(case_id)
            cls.packets[case_id] = builder.finish([case_id], [])

    def test_source_oracle_detects_missing_side_query_and_wrong_fee(self):
        initial = grade(self.packets)["cases"]
        self.assertTrue(all(all(v == 100 for v in initial[k]["scores"].values()) for k in self.packets))
        tampered = copy.deepcopy(self.packets)
        del tampered["04"]["semantics"]["parsed_sql_blocks"][-1]
        steps = tampered["17"]["semantics"]["steps"]
        project = next(s["args"] for s in steps if s["op"] == "project")
        project["ordered_columns"][5]["literal"] = 31
        rows = grade(tampered)["cases"]
        self.assertLess(rows["04"]["scores"]["relations"], 100)
        self.assertLess(rows["04"]["scores"]["calculations"], 100)
        self.assertLess(rows["17"]["scores"]["calculations"], 100)
        self.assertEqual(rows["17"]["scores"]["tables"], 100)

    def test_source_oracle_detects_table_and_join_misdirection(self):
        tampered = copy.deepcopy(self.packets)
        graphs = tampered["17"]["graph_hints"]
        graphs["tables"][0]["selector"]["properties"]["table"] = "tb_wrong"
        graphs["joins"][0]["join_kind"] = "left"
        scores = grade(tampered)["cases"]["17"]["scores"]
        self.assertLess(scores["tables"], 100)
        self.assertLess(scores["relations"], 100)

    def test_selected_input_requires_the_exact_corresponding_text(self):
        packet = {"request":{"text":"首问","initial_request":"首问",
                             "clarification_result":{"answer_type":"clarification_question","content":"问项"},
                             "last_valid_rewrite":{"answer_type":"rewritten_question","content":"旧有效改写"}},
                  "channel_trace":{"selected":"original","clarification_source":"last_valid"}}
        self.assertTrue(valid_handoff_source(packet))
        packet["channel_trace"]["selected"] = "clarified"
        self.assertFalse(valid_handoff_source(packet))
        packet["request"]["text"] = "旧有效改写"
        self.assertTrue(valid_handoff_source(packet))
