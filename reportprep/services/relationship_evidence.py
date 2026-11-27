"""Propose typed graph candidates among already retrieved tables; keep physical proof and inference distinct."""

import re
from itertools import permutations

from .role_evidence import requested_roles, role_columns

_SCOPE = {"tenant_id", "tenant_no", "ltdno", "org_id", "company_id"}
_GENERIC = {
    "id",
    "code",
    "no",
    "name",
    "type",
    "status",
    "key",
    "uuid",
    "business_no",
    "record_no",
    "order_no",
}
_EN_ROLE = re.compile(
    r"(?:user|employee|staff|operator|worker|creator)(?:_id)?$|(?:created|updated|modified)_by$"
)
_INT = {"bigint", "int", "integer", "mediumint", "smallint", "tinyint"}
_STR = {"varchar", "char", "nvarchar", "nchar"}


def _family(key):
    key = (key or "").lower()
    return "integer" if key in _INT else "text" if key in _STR else key


def structural_join_hints(schema, selected_tables, text, limit=24):
    """Only FOREIGN KEY declarations prove an FK. Other candidates require graph verification."""
    if limit <= 0:
        return []
    names = sorted(set(selected_tables) & schema.tables.keys())
    requested = [
        r
        for r in requested_roles(text, (schema.tables[t] for t in names))
        if r["entity"] == "person" and r["wants_name"]
    ]
    person_fields = {
        t: {c: role["quote"] for role in requested for c in role_columns(role, schema.tables[t]["columns"])}
        for t in names
    }
    result = {}

    def offer(left, right, pairs, purpose, basis, priority):
        if not pairs or not all(
            a in schema.tables[left]["columns"] and b in schema.tables[right]["columns"] for a, b in pairs
        ):
            return
        signature = tuple(sorted(tuple(sorted(((left, a), (right, b)))) for a, b in pairs))
        if signature in result and result[signature][0] >= priority:
            return
        common_scope = sorted(
            _SCOPE & schema.tables[left]["columns"].keys() & schema.tables[right]["columns"].keys()
        )
        result[signature] = (
            priority,
            {
                "left_table": left,
                "right_table": right,
                "keys": [list(pair) for pair in pairs],
                "purpose": purpose,
                "basis": basis,
                "binding": "awaiting_graph",
                "scope_candidates": [k for k in common_scope if (k, k) not in pairs],
            },
        )

    for left, right in permutations(names, 2):
        lc = schema.tables[left]["columns"]
        rc = schema.tables[right]["columns"]
        lk, rk = schema.keys.get(left, {}), schema.keys.get(right, {})
        for fk in lk.get("foreign", []):
            if fk["target"] == right:
                offer(
                    left, right, [tuple(p) for p in fk["keys"]], "DDL 声明的外键", "declared_foreign_key", 100
                )
        ltypes, rtypes = lk.get("types", {}), rk.get("types", {})
        for key in [rk.get("primary", [])] + rk.get("unique", []):
            # Avoid accidental ID-to-ID or tenant-only matches across unrelated objects.
            if not key or not set(key) - (_SCOPE | _GENERIC):
                continue
            if all(
                k in lc and k in ltypes and k in rtypes and _family(ltypes[k]) == _family(rtypes[k])
                for k in key
            ):
                pairs = [(k, k) for k in key]
                offer(
                    left,
                    right,
                    pairs,
                    "同名列与目标的完整主键或唯一键相符，待核对业务关系",
                    "unique_target_with_matching_columns",
                    70,
                )
        pk = rk.get("primary", [])
        if len(pk) != 1 or pk[0] not in rc:
            continue
        target = pk[0]
        name_parts = set(right.split(".", 1)[1].lower().split("_"))
        identity_table = bool(
            {"user", "employee", "staff", "person"} & name_parts
            and ({"username", "real_name", "employee_name", "staff_name", "job_no"} & rc.keys())
        )
        for col, note in lc.items():
            if (
                col == target
                or col in _SCOPE
                or not _family(ltypes.get(col))
                or _family(ltypes.get(col)) != _family(rtypes.get(target))
            ):
                continue
            prefix = col.removesuffix("_id")
            identifier_match = col.endswith("_id") and len(prefix) >= 3 and prefix in name_parts
            role = person_fields[left].get(col)
            role_match = identity_table and (role or (_EN_ROLE.search(col) and col.lower() in text.lower()))
            if role_match or (identifier_match and not identity_table):
                purpose = (role if role_match and role else col) + "对应的实体，连接键和角色有待核定"
                offer(
                    left,
                    right,
                    [(col, target)],
                    purpose,
                    "column_role_and_typed_target_key",
                    84 if role_match else 56,
                )

    ordered = sorted(
        result.values(), key=lambda x: (-x[0], x[1]["left_table"], x[1]["right_table"], x[1]["keys"])
    )
    return [item for _, item in ordered[:limit]]
