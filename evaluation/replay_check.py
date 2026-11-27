"""Measure exact reproduction of the reviewed examples, separately from blind semantic grading."""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def expected_join(edge):
    left, right = edge["from"], edge["to"]
    return left["table"], right["table"], edge["kind"], left["column_or_key"], right["column_or_key"]


def predicted_join(edge, table_refs):
    expression = edge.get("expression_hint", {})
    keys = edge.get("selector", {}).get("properties", {}).get("keys", [])
    if keys:
        left_key = "+".join(k[0] for k in keys)
        right_key = "+".join(k[1] for k in keys)
    else:
        left_key = expression.get("left", {}).get("column_or_key")
        right_key = expression.get("right", {}).get("column_or_key")
    return (table_refs.get(edge["left_table_ref"]), table_refs.get(edge["right_table_ref"]),
            edge.get("join_kind"), left_key, right_key)


def check(cases, sql_evidence, packets):
    rows = {}
    for case in cases:
        cid = case["id"]
        plan = packets.get(cid) or {}
        graph = plan.get("graph_hints", {})
        sem = plan.get("semantics", {})
        trefs = {}
        for table in graph.get("tables", []):
            props = table["selector"]["properties"]
            trefs[table["ref"]] = props["database"] + "." + props["table"]
        expected = {t for b in sql_evidence[cid]["sql_blocks"] if b["role"] != "unused" for t in b["tables"]}
        required_edges = {expected_join(r) for r in case["relation_hints"]}
        actual_edges = {predicted_join(r, trefs) for r in graph.get("joins", [])}
        needed_ops = {(op["op"], op["detail"]) for op in case["operations"]}
        found_ops = {(s["op"], s["args"].get("detail")) for s in sem.get("steps", [])}
        if cid == "17":
            # The reviewed template expresses its operations as a dependency graph with typed arguments.
            expected_steps = read(HERE.parent / "data/templates/17.json")["semantics"]["steps"]
            needed_ops = {json.dumps(s, ensure_ascii=False, sort_keys=True) for s in expected_steps}
            found_ops = {json.dumps(s, ensure_ascii=False, sort_keys=True) for s in sem.get("steps", [])}
        ready = plan.get("status") == "ready_for_match"
        actual = set(trefs.values())
        rows[cid] = {"status": plan.get("status", "no_prediction"), "ready": ready,
            "target_case_selected": cid in plan.get("match_trace", {}).get("case_ids", []),
            "exact_db": ready and set(plan.get("request", {}).get("result_databases", [])) == {t.split(".")[0] for t in expected},
            "exact_tables": ready and actual == expected, "tables_hit": sorted(actual & expected),
            "tables_missing": sorted(expected - actual), "tables_extra": sorted(actual - expected),
            "reviewed_joins_reproduced": len(required_edges & actual_edges), "reviewed_joins_total": len(required_edges),
            "reviewed_steps_reproduced_verbatim": len(needed_ops & found_ops), "reviewed_steps_total": len(needed_ops)}
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    gold = read(HERE.parent / "data/knowledge.json")
    evidence = read(HERE.parent / "data/extraction_evidence.json")["cases"]
    packets = read(args.predictions)
    rows = check(gold["cases"], evidence, packets)
    neg = packets.get("19") or {}
    negative_ok = neg.get("status") == "needs_source" and neg.get("graph_hints") == {"tables": [], "joins": []} and neg.get("semantics", {}).get("steps") == []
    report = {"positive_cases": rows, "totals": {k: sum(r[k] for r in rows.values()) for k in
             ("ready", "target_case_selected", "exact_db", "exact_tables", "reviewed_joins_reproduced", "reviewed_joins_total", "reviewed_steps_reproduced_verbatim", "reviewed_steps_total")},
             "negative": {"status": neg.get("status", "no_prediction"), "pass": negative_ok}}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report["totals"], report["negative"])


if __name__ == "__main__":
    main()
