"""Retrieve physical candidates per business concept; keep rule and DDL evidence separate."""

import re
from collections import Counter

from reportprep.storage.schema_catalog import terms
from .role_evidence import identity_targets, requested_roles, reviewed_roles, role_candidates


def bare_document_name(request):
    """A document title alone supplies no verifiable rows, measures or source binding."""
    name = request.text.strip().strip("《》“”\"'。")
    if request.parameters or request.known_values.detail_count is not None or len(name) > 22:
        return False
    if re.search(
        r"查|找|看|列|显示|展示|导出|统计|生成|计算|按|每|金额|数量|余额|汇总|明细|笔数|总数|日期|期间|昨日|今天|本月",
        name,
    ):
        return False
    return bool(re.fullmatch(r"[\w·（）()－ -]+(?:报表|清单|台账|名册|票|凭证|单据)", name))


def literal_facets(text):
    parts = re.split(r"[，,、；;。！？\n：:]", text)
    return [{"quote": s.strip(), "terms": [s.strip()]} for s in parts if s.strip()][:14]


def aspect_facets(text, patterns):
    """Try removing an infixed aspect marker only if the resulting short term is reviewed."""
    facets = []
    for clause in re.split(r"[，,；;。！？\n]", text):
        if re.search(r"没|未|不|无|排除|除外|非", clause):
            continue
        for hit in re.finditer(r"(?=[\u4e00-\u9fff][过了][\u4e00-\u9fff])", clause):
            pos = hit.start()
            # Test both short and compound verbs/objects without changing digits or date modifiers.
            for before in (2, 1):
                start = pos - before + 1
                if start < 0:
                    continue
                for end in range(min(pos + 6, len(clause)), pos + 2, -1):
                    quote = clause[start:end]
                    if not re.fullmatch(r"[\u4e00-\u9fff]+", quote):
                        continue
                    term = clause[start : pos + 1] + clause[pos + 2 : end]
                    if any(p.fullmatch(term) for p in patterns):
                        facets.append(
                            {"quote": quote, "terms": [term], "basis": "reviewed_term_aspect_variant"}
                        )
                        break
            if len(facets) >= 12:
                return facets
    return facets


def rule_columns(table, rules, physical):
    """Track only column identifiers grounded in this DDL table and a literal rule."""
    fields = set()
    for r in rules:
        if table not in r["tables"]:
            continue
        if r["kind"] == "relation":
            passages = [side["column_or_key"] for side in (r["left"], r["right"]) if side["table"] == table]
        elif r["kind"] == "operation":
            passages = [r["detail"]]
        else:
            continue
        for passage in passages:
            fields.update(c for c in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", passage) if c in physical)
    return sorted(fields)


def role_hints(table, direct, expanded, facets, text, schema, search):
    """Only anchor roles may use corroborated paraphrases; formulas/joins stay literal-gated."""
    rows = []
    seen = set()
    entry = schema.tables[table]
    labels = " ".join([table.split(".", 1)[1], entry["description"], *entry["columns"].values()]).casefold()
    for rule in [*direct, *expanded]:
        if rule["kind"] != "anchor" or table not in rule["tables"] or rule["id"] in seen:
            continue
        seen.add(rule["id"])
        direct_match = rule["id"] in {r["id"] for r in direct}
        basis = "original_wording" if direct_match else "paraphrase_with_catalog_support"
        terms_used = rule.get("match_terms", [])
        if direct_match:
            spans = [v for v in terms_used if v in text]
        else:
            # A rewrite must not defeat an explicit exclusion in the original wording.
            if re.search(
                r"不要|不用|无需|排除|不是|不包含|不查|不看|不统计|不需要|不展示|不按|非[\u4e00-\u9fff]", text
            ):
                continue
            spans = []
            for f in facets:
                if f["quote"] not in text:
                    continue
                aliases = [
                    a
                    for a in f["terms"]
                    if a != f["quote"]
                    and len(a) >= 2
                    and any(m in a for m in terms_used)
                    and all(m in text or m in a for m in terms_used)
                ]
                if aliases and (
                    f.get("basis") == "reviewed_term_aspect_variant"
                    or any(a.casefold() in labels for a in aliases)
                    or table in {hit["table"] for hit in search(f["quote"])[:6]}
                ):
                    spans.append(f["quote"])
                    if f.get("basis") == "reviewed_term_aspect_variant":
                        basis = f["basis"]
        if spans:
            rows.append(
                {
                    "id": rule["id"],
                    "role": rule["role"],
                    "guard": rule["guard"],
                    "match_terms": terms_used,
                    "request_quotes": list(dict.fromkeys(spans))[:5],
                    "basis": basis,
                    "evidence": rule["evidence"][:2],
                }
            )
    return rows


def candidates(schema, library, text, facets, semantic_tables=()):
    mentions = requested_roles(
        text, (t for n, t in schema.tables.items() if n.partition(".")[0] in library.allowed)
    )
    targets = identity_targets(schema, library.allowed, mentions) if mentions else {}
    role_rules = reviewed_roles(library, text, mentions, targets)
    facets = [*facets, *aspect_facets(text, getattr(library, "patterns", {}).values())]
    groups = [list(dict.fromkeys(f["terms"] + [f["quote"]]))[:5] for f in facets]
    # Independent searches give a short role or measure a chance to retrieve its own table.
    names = Counter()
    champions = []
    seen_queries = {}

    def search(query):
        if query not in seen_queries:
            seen_queries[query] = schema.search(query, limit=12)
        return seen_queries[query]

    for group in [[text], *groups]:
        scores = Counter()
        for phrase in group:
            for rank, row in enumerate(search(phrase)):
                table = row["table"]
                if table.split(".", 1)[0] not in library.allowed:
                    continue
                scores[table] = max(scores[table], 1 / (1 + rank * 0.25))
        names.update(scores)
        champions.extend(t for t, _ in scores.most_common(2))

    expanded = " ".join([text] + [p for f in facets for p in f["terms"]])
    first = library.search(expanded, limit=32)
    for rank, rule in enumerate(first):
        for name in rule["tables"]:
            if name in schema.tables and name.split(".", 1)[0] in library.allowed:
                names[name] += 1.5 / (1 + rank * 0.1)
    explicit = [name for name in schema.tables if name in names and name.split(".", 1)[1] in text]
    # Retain the identity directory independently of the event's lexical rank.
    role_tables = [t for r in mentions if r["wants_name"] for t in targets[r["entity"]]]
    role_tables.extend(t for r in role_rules for t in r["tables"] if t in schema.tables)
    # Keep champions even when another facet produced many near-identical tables.
    keep = list(
        dict.fromkeys(
            [
                *explicit,
                *role_tables,
                *semantic_tables,
                *[t for t, _ in names.most_common(14)],
                *champions,
                *[t for t, _ in names.most_common(42)],
            ]
        )
    )[:42]
    # Synonyms broaden retrieval, but only original words may license old constants and joins.
    directly_applicable = list(
        {r["id"]: r for r in [*library.search(text, tables=keep, limit=48), *role_rules]}.values()
    )
    rules = [r for r in directly_applicable if set(r["tables"]).issubset(keep)]
    tables = {}
    query = terms(expanded)
    for idx, name in enumerate(keep, 1):
        entry = schema.tables[name]
        roles = role_candidates(name, schema, mentions, targets, role_rules)

        def col_rank(item):
            col, comment = item
            tokens = terms(col + " " + comment)
            return -sum(schema.weights.get(word, 1) for word in tokens & query)

        by_relevance = sorted(entry["columns"].items(), key=col_rank)
        protected = rule_columns(name, directly_applicable, entry["columns"])
        protected.extend(c for row in roles for c in row["source_columns"])
        protected.extend(directory[name] for directory in targets.values() if name in directory)
        cols = {c: entry["columns"][c] for c in protected}
        # Authorship columns are cheap to expose and often have blank comments.
        # Visibility does not assign the author to any requested business role.
        for col in [c for c in entry["columns"] if c.endswith("_by")][:4]:
            cols.setdefault(col, entry["columns"][col])
        for col, comment in by_relevance:
            if len(cols) >= 28:
                break
            cols.setdefault(col, comment)
        for col, comment in entry["columns"].items():
            if col == "id" or col.endswith(("_id", "_no")) and len(cols) < 40:
                cols.setdefault(col, comment)
        tables[f"t{idx}"] = {
            "table": name,
            "description": entry["description"],
            "columns": cols,
            "anchor_candidates": role_hints(name, rules, first, facets, text, schema, search),
            "role_candidates": roles,
        }
    return tables, rules
