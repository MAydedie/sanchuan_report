"""Score delivered training handoffs against independently read, hash-pinned report sources."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from jsonschema import Draft7Validator
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from evaluation.judge import DIMENSIONS, HERE, packet_fingerprint, read, valid_handoff_source


DEFAULT_DB = "db_yzl2_tenant_851315"
ORACLE = HERE / "training_oracle.json"
SOURCES = HERE.parent / "data/sources"


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_shape(raw):
    """Independently parse SQL from the pinned lines; never read the extraction cache."""
    params = sorted(set(re.findall(r"#\{(\w+)\}", raw)))
    query = re.sub(r"#\{(\w+)\}", r":\1", raw)
    query = re.sub(r"\$\{schema:(\w+)\}", r"\1", query)
    query = re.sub(r"<foreach\b[^>]*>.*?</foreach>", "(?)", query, flags=re.I | re.S)
    conditional = re.compile(r"\?\{([^,{}]+),([^{}]*)\}", re.S)
    guards = [{"guard": m[1].strip(), "fragment": m[2].strip()} for m in conditional.finditer(query)]
    tree = sqlglot.parse_one(conditional.sub(lambda m: " " + m[2].strip(), query), read="mysql")
    scopes = list(traverse_scope(tree))
    positions = {id(s): i for i, s in enumerate(scopes)}
    scope_rows, edge_rows, table_names = [], [], set()
    for i, scope in enumerate(scopes):
        physical, derived = {}, {}
        for alias, (_, resolved) in scope.selected_sources.items():
            if isinstance(resolved, exp.Table):
                name = f"{resolved.db or DEFAULT_DB}.{resolved.name}"
                physical[alias] = name
                table_names.add(name)
            else:
                derived[alias] = positions[id(resolved)]
        body = scope.expression
        where, group = body.args.get("where"), body.args.get("group")
        scope_rows.append(dict(id=i, physical_sources=physical, derived_sources=derived,
                               where=where.this.sql("mysql") if where else None,
                               group_by=[v.sql("mysql") for v in group.expressions] if group else []))
        for edge in body.args.get("joins", []):
            target = edge.this.alias_or_name
            on = edge.args.get("on")
            edge_rows.append(dict(scope=i, target=target or "(derived)", target_source=physical.get(target),
                                  kind=(edge.side or edge.kind or ("INNER" if on else "CROSS")).lower(),
                                  on=on.sql("mysql") if on else None))
    kinds = {"distinct": exp.Distinct, "group_by": exp.Group, "case": exp.Case, "exists": exp.Exists,
             "sum": exp.Sum, "count": exp.Count, "round": exp.Round, "max": exp.Max, "window": exp.Window}
    ops = [name for name, node in kinds.items() if tree.find(node)]
    if any(u.args.get("distinct") is False for u in tree.find_all(exp.Union)):
        ops.append("union_all")
    projections = {(a.alias, a.this.sql("mysql")) for a in tree.find_all(exp.Alias)
                   if a.this.find(exp.AggFunc, exp.Case, exp.Mul, exp.Div, exp.Sub, exp.Literal)}
    return dict(tables=sorted(table_names), scopes=scope_rows, joins=edge_rows, operations=ops,
                projections=[dict(name=n, expression=x) for n, x in sorted(projections)],
                bound_parameters=params, optional_conditions=guards)


def atom(*parts):
    return json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def block_facts(blocks):
    relations, calculations = Counter(), Counter()
    for position, block in enumerate(blocks):
        tag = [position, block["role"]]
        # A block is a separately executed query. Local aliases are scoped to it.
        relations[atom(tag, "tables", sorted(block.get("tables", [])))] += 1
        for scope in block.get("scopes", []):
            sid = scope.get("id")
            relations[atom(tag, "sources", sid, scope.get("physical_sources"), scope.get("derived_sources"))] += 1
            if scope.get("where"):
                calculations[atom(tag, "where", sid, scope["where"])] += 1
            if scope.get("group_by"):
                calculations[atom(tag, "group_by", sid, scope["group_by"])] += 1
        for edge in block.get("joins", []):
            relations[atom(tag, "join", *(edge.get(k) for k in ("scope", "target", "target_source", "kind", "on")))] += 1
        for key in ("operations", "projections", "bound_parameters", "optional_conditions"):
            for item in block.get(key, []):
                calculations[atom(tag, key, item)] += 1
    return relations, calculations


def graph_elements(packet):
    graph = packet["graph_hints"]
    tables = {}
    for row in graph["tables"]:
        if any(word in row["use"] for word in ("下拉", "选项")):
            continue
        props = row["selector"]["properties"]
        tables[row["ref"]] = props["database"] + "." + props["table"]
    edges = Counter()
    for row in graph["joins"]:
        keys = row.get("selector", {}).get("properties", {}).get("keys", [])
        expr = row.get("expression_hint", {})
        fields = (["+".join(k[i] for k in keys) for i in (0, 1)] if keys else
                  [expr.get(s, {}).get("column_or_key", "?") for s in ("left", "right")])
        ends = [tables.get(row[f"{side}_table_ref"], "?") + "." + str(col)
                for side, col in zip(("left", "right"), fields)]
        edges[atom("graph", row.get("join_kind"), *ends)] += 1
    return set(tables.values()), edges


def graph_anchors(spec):
    items = Counter()
    for anchor in spec["anchors"]:
        kind, *ends = anchor.split()
        ends = [x if x.count(".") > 1 else DEFAULT_DB + "." + x for x in ends]
        items[atom("graph", kind, *ends)] += 1
    return items


def score(expected, actual):
    hit = sum((expected & actual).values())
    n, m = expected.total(), actual.total()
    return {"score": 200 * hit / (n + m) if n + m else 100, "matched": hit, "required": n,
            "predicted": m, "f1_denominator": n + m, "missing": list((expected - actual).elements()),
            "extra": list((actual - expected).elements())}


def folded(s):
    return "".join(s.split()).casefold()


def generic_step_facts(checks, steps):
    wanted, found = Counter(), Counter()
    patterns = {op: parts for op, *parts in checks}
    for op, *parts in checks:
        wanted[atom("business_step", op, parts)] += 1
    for step in steps:
        op = step["op"]
        body = folded(str(step["args"].get("detail", "")))
        parts = patterns.get(op, [])
        matched = [part for part in parts if folded(part) in body]
        found[atom("business_step", op, matched)] += 1
    return wanted, found


def card_step_facts(steps):
    # §3 lines 145–193. Check typed fields and dependencies independently of plan IDs.
    cols = ["户号", "户名", "地址", "旧卡号", "用水类别", "手续费", "补卡时间", "操作员", "补卡备注"]
    projection = ["client.client_no", "client.client_name", "client.address", "card.card_no",
                  "price.algorithm_name", 30, "card.created_date", "operator.real_name", "card.remark"]
    predicates = [{"op": "eq", "field": "card.busi_type", "literal": 3},
                  {"op": "between_inclusive", "field": "card.created_date", "parameters": ["st_date", "end_date"]},
                  {"op": "ne", "field": "price.algorithm_name", "literal": "低保水费"}]
    opt = {"address":"client.address", "hh":"client.client_no", "hm":"card.client_name",
           "kh":"client.card_no", "czy":"card.created_by", "yslx":"client.water_model"}
    metrics = [{"name":"手续费合计", "op":"sum", "column":"手续费", "on_empty":None},
               {"name":"补卡笔数", "op":"count_rows", "on_empty":0}]
    total = [{"literal":"合计"}, {"literal":""}, {"literal":""}, {"literal":""}, {"literal":""},
             {"metric":"手续费合计"}, {"literal":""}, {"metric":"补卡笔数"}, {"literal":""}]
    dependencies = {"join":[], "filter":["join"], "project":["filter"], "distinct":["project"],
                    "aggregate":["distinct"], "union_all":["distinct","aggregate"]}
    wanted = Counter(atom("depends", k, v) for k, v in dependencies.items())
    wanted.update([atom("filters", predicates, opt), atom("project", cols, projection),
                   atom("distinct", cols), atom("aggregate", metrics), atom("union_all", total)])
    identifiers = {s["id"]:s["op"] for s in steps}
    actual = Counter()
    for step in steps:
        op, args = step["op"], step["args"]
        actual[atom("depends", op, [identifiers.get(s, "?") for s in step["inputs"]])] += 1
        if op == "filter":
            actual[atom("filters", args.get("all"), args.get("optional_equalities"))] += 1
        elif op == "project":
            fields = args.get("ordered_columns", [])
            actual[atom("project", [f.get("name") for f in fields],
                        [f.get("field", f.get("literal")) for f in fields])] += 1
        elif op in ("distinct", "aggregate", "union_all"):
            key = {"distinct":"columns", "aggregate":"metrics", "union_all":"total_row_in_detail_column_order"}[op]
            actual[atom(op, args.get(key))] += 1
    return wanted, actual


def load_sources(cid, spec):
    path = SOURCES / (cid + ".md")
    if fingerprint(path) != spec["source_sha256"]:
        raise ValueError(f"{cid}号原始文档指纹变化，请重新审核基准")
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    result = []
    for first, last, role in spec["blocks"]:
        raw = "\n".join(lines[first-1:last])
        result.append(dict(role=role, **source_shape(raw)))
    question = re.search(r"### 1\.1[^\n]*\n+\*\*(.*?)\*\*", "\n".join(lines), re.S)
    if not question:
        raise ValueError(f"{cid}号缺少1.1首问")
    return result, question[1].strip()


def source_citations(cid, spec, packet, blocks):
    evidence = {item["id"]: item for item in (packet or {}).get("evidence", [])}
    results = []
    for index, (start, end, role) in enumerate(spec["blocks"]):
        block = blocks[index] if index < len(blocks) else {}
        refs = [evidence.get(ref, {}) for ref in block.get("evidence_refs", [])]
        matched = block.get("role") == role and any(
            row.get("source") == f"sources/{cid}.md" and row.get("lines") == [start, end]
            for row in refs
        )
        results.append({"role":role, "source_lines":[start,end], "verified":matched})
    return results


def grade(packets):
    output = {}
    validator = Draft7Validator(read(HERE.parent / "data/contracts/match-request.schema.json"))
    for cid, spec in sorted(read(ORACLE).items()):
        blocks, question = load_sources(cid, spec)
        expected_tables = {t for b in blocks for t in b["tables"]}
        ref_rel, ref_calc = block_facts(blocks)
        ref_rel.update(graph_anchors(spec))
        packet = packets.get(cid)
        usable = isinstance(packet, dict) and validator.is_valid(packet) and packet.get("status") == "ready_for_match"
        req = packet["request"] if usable else {}
        usable = bool(usable and req.get("tenant") == "851315" and req.get("initial_request", req.get("text")) == question
                      and valid_handoff_source(packet))
        sem = packet["semantics"] if usable else {}
        tables, edges = graph_elements(packet) if usable else (set(), Counter())
        delivered_blocks = sem.get("parsed_sql_blocks", [])
        rel, calc = block_facts(delivered_blocks)
        rel.update(edges)
        steps = sem.get("steps", [])
        planned, delivered = card_step_facts(steps) if cid == "17" else generic_step_facts(spec["step_checks"], steps)
        ref_calc.update(planned)
        calc.update(delivered)
        details = {"databases":score(Counter({t.split(".")[0] for t in expected_tables}),
                                    Counter(set(req.get("result_databases", []))) if usable else Counter()),
                   "tables":score(Counter(expected_tables), Counter(tables)),
                   "relations":score(ref_rel, rel), "calculations":score(ref_calc, calc)}
        output[cid] = {"usable":usable, "status":packet.get("status") if isinstance(packet, dict) else None,
                       "prediction_sha256":packet_fingerprint(packet) if isinstance(packet, dict) else None,
                       "source_sha256":spec["source_sha256"], "source_lines":spec["blocks"],
                       "block_citations":source_citations(cid, spec, packet if usable else None, delivered_blocks),
                       "details":details, "scores":{k:v["score"] for k,v in details.items()}}
    return {"scheme":"training-source-v1", "oracle_sha256":fingerprint(ORACLE), "cases":output,
            "total":len(output), "usable":sum(r["usable"] for r in output.values()),
            "perfect":sum(all(v == 100 for v in r["scores"].values()) for r in output.values()),
            "macro_percent":{k:sum(r["scores"][k] for r in output.values()) / len(output) for k in DIMENSIONS},
            "scope":"完整库表集合；逐块作用域别名、JOIN 类型及 ON 和关键图谱边；WHERE、GROUP BY、参数守卫、所列运算、含聚合/常量等的别名投影和已列业务步骤。现有协议未对所有输出列、ORDER BY 和嵌套集合树逐项编码。17号另核对九列去重、30元、合计布局、空集及步骤依赖。04号包含三段活动SQL；服务调用仅核查步骤描述。满分表示所列证据复现，不代表任意改写、SQL执行或全结果集等价。"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--predictions", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    if args.output.resolve() in {args.predictions.resolve(), ORACLE.resolve()}:
        p.error("输出不能覆盖输入或评分基准")
    report = grade(read(args.predictions))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report["usable"], report["perfect"], report["macro_percent"])


if __name__ == "__main__":
    main()
