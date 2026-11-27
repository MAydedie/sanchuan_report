"""Replay the two affected assembly operations on frozen HTTP output, without sampling the model."""

import json
from pathlib import Path

from jsonschema import validate

from reportprep.models import MatchRequest, PreprocessRequest
from reportprep.services.calculation_scope import preserve_empty_groups
from reportprep.services.plans import PlanBuilder
from reportprep.services.rule_engine import Choice, RuleEngine

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[2] / "data"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify():
    rows = read(HERE / "final.json")["rows"]
    contract = read(DATA / "contracts/match-request.schema.json")
    before = rows["B"]["packet"]
    averaged = preserve_empty_groups(MatchRequest.model_validate(before), before["request"]["text"])
    validate(averaged.model_dump(), contract)
    old_steps = before["semantics"]["steps"]
    steps = averaged.semantics["steps"]
    avg = next(s for s in steps if s["op"] == "average")
    policy = avg["args"]["null_policy"]
    assert policy["keep_group"] and policy["all_null_result"] is None
    assert policy["measure"].endswith(".bill_money_received")
    assert [s["op"] for s in steps] == ["time_window", "group", "average"]
    assert avg["inputs"] == [steps[1]["id"]] and steps[1]["inputs"] == [steps[0]["id"]]

    # Recreate the two key choices from the packet. Preserve physical fields,
    # requirement quotes and table aliases. Retrieve role evidence from local data.
    source = rows["D"]["packet"]
    req = PreprocessRequest(text=source["request"]["text"], planning_mode="rules_only")
    engine = RuleEngine(DATA, client=None)
    available = {t["table"]: t for t in engine.retrieve(req)["schema_candidates"]}
    aliases = {
        t["selector"]["properties"]["database"] + "." + t["selector"]["properties"]["table"]: t["ref"]
        for t in source["graph_hints"]["tables"]
    }
    tables = {tag: available[full] for full, tag in aliases.items()}
    wanted = [s for s in source["semantics"]["steps"] if s["op"] in {"distinct", "group"}]
    choices = []
    for s in wanted:
        args = s["args"]
        tagged = [aliases[full] + "." + col for full, col in (f.rsplit(".", 1) for f in args["fields"])]
        choices.append(
            {"op": s["op"], "quote": args["requirement_span"], "detail": args["detail"], "fields": tagged}
        )
    packet = PlanBuilder.base_packet(req, engine.library.default_db)
    packet["match_trace"] = {"case_ids": [], "rule_ids": [], "planning_mode": "rules_only"}
    choice = Choice(grain=source["semantics"]["grain"], tables={tag: [] for tag in tables}, steps=choices)
    assembled = engine._materialize(req, packet, tables, {}, {}, choice)
    validate(assembled.model_dump(), contract)
    keys = {s["op"]: s["args"]["fields"] for s in assembled.semantics["steps"]}
    dedup = {f.rsplit(".", 1)[-1] for f in keys["distinct"]}
    assert dedup == {"ltdno", "client_no"} and keys["group"][0].endswith(".ltdno")
    return {
        "scope": "仅重放两个确定性修复，未重新采样模型或更改既有评分。",
        "B": {
            "old_ops": [s["op"] for s in old_steps],
            "new_ops": [s["op"] for s in steps],
            "null_policy": policy,
        },
        "D": {"old_keys": {s["op"]: s["args"]["fields"] for s in wanted}, "new_keys": keys},
    }


if __name__ == "__main__":
    result = verify()
    (HERE / "assembly-replay.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
