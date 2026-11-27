"""Carry requested identity lookups from the selected facts to the graph matcher."""

from collections import defaultdict
import re


def requested_lookups(text, chosen, candidates):
    """A master-data table is eligible only for a named role on a fact already in the plan."""
    tags = {row["table"]: tag for tag, row in candidates.items()}
    roles = defaultdict(list)
    for src in chosen:
        for hint in candidates[src].get("role_candidates", []):
            target = tags.get(hint["target"])
            if (
                not hint["needs_lookup"]
                or not hint["target_unique"]
                or not target
                or src == target
                or not hint.get("source_columns")
                or not hint["quote"]
                or hint["quote"] not in text
            ):
                continue
            roles[hint["role"], target].append((src, target, hint))
    lookups = []
    for matches in roles.values():
        # Other selected dimensions can have an unrelated created_by. Prefer an
        # attested business use over a column that merely exists in the same result.
        reviewed = [m for m in matches if m[2]["basis"] in {"reviewed_role_relation", "declared_foreign_key"}]
        selected = reviewed or matches
        ambiguous_source = len({src for src, _, _ in selected}) > 1 and not reviewed
        for src, target, hint in selected:
            candidate = {
                "source_table_ref": src,
                "target_table_ref": target,
                "role": hint["role"],
                "requirement_span": hint["quote"],
                "source_columns": hint["source_columns"],
                "display_column": hint["display_column"],
                "basis": hint["basis"],
                "ambiguous_source": ambiguous_source
                or (len(hint["source_columns"]) > 1 and not hint.get("key_pairs")),
                "rule_id": hint.get("rule_id"),
                "key_pairs": hint.get("key_pairs", []),
                "open_items": list(hint.get("unresolved", [])),
            }
            if ambiguous_source:
                candidate["open_items"].append("多个已选实体含此角色，需图谱确认其所属流水。")
            lookups.append(candidate)
    return lookups


def entity_group_keys(text, step, lookups, physical):
    """When the request groups entities, a label alone cannot separate namesakes."""
    if step.op not in {"group", "distinct"}:
        return {}
    if step.op == "distinct" and (
        len(step.fields) < 2
        or re.search(
            r"整行去重|(?:按|对)(?:所有|全部)?(?:展示|输出)列去重|按[^，。；]{0,12}(?:姓名|名称|名字)去重",
            text,
        )
    ):
        return {}
    replacements = defaultdict(set)
    for row in lookups:
        role = re.escape(row["requirement_span"])
        label = row["target_table_ref"] + "." + row["display_column"]
        if label not in step.fields or row["ambiguous_source"]:
            continue
        by_entity = re.search(rf"(?:每(?:个|家|位|名|一)?|按(?:照)?|以){role}(?!的?(?:姓名|名称|名字))", text)
        by_label = re.search(
            rf"(?:按|以)(?:照)?{role}(?:的)?(?:名称|姓名|名字)|同名[^，。；]{{0,6}}(?:合并|算作|一起)", text
        )
        if not by_entity or by_label:
            continue
        src = row["source_table_ref"]
        key = [p[0] for p in row["key_pairs"]]
        if not key and len(row["source_columns"]) == 1:
            column = row["source_columns"][0]
            comment = physical[src].get(column, "")
            if re.search(r"(?:编号|编码|工号|标识|\bid\b)", comment, re.I | re.ASCII) or re.search(
                r"(?:_id|_no|_code|_by|no)$", column
            ):
                key = [column]
        if key and all(c in physical[src] for c in key):
            replacements[label].add(tuple(f"{src}.{col}" for col in key))
    return {label: next(iter(options)) for label, options in replacements.items() if len(options) == 1}
