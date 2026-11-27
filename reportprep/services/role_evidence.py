"""Ground requested people and organizational roles in the current schema and scoped company facts."""

import re

# The third field is an existing reviewed role concept, when one is available.
# A cashier, a creator, and the worker carrying out the work stay separate.
_ROLES = (
    (
        "经办人",
        "person",
        "staff_operator",
        r"经手(?:者|人员|人)|经办(?:者|人员|人)|经手的(?:人|员工)|办理人员|办理人|操作(?:员|人)|谁(?:经办|办理|经手)",
    ),
    ("申请人", "person", "staff_applicant", r"申请(?:人员|者|人)|谁申请"),
    ("发起人", "person", None, r"发起(?:人员|者|人)|谁发起"),
    ("审批人", "person", None, r"审批(?:人员|者|员|人)|谁审批"),
    ("审核人", "person", None, r"审核(?:人员|者|员|人)|谁审核"),
    ("复核人", "person", None, r"复核(?:人员|者|员|人)|谁复核"),
    ("施工人", "person", None, r"(?:现场)?施工(?:人员|者|员|人)|谁施工"),
    ("抄表员", "person", "staff_reader", r"抄表(?:人员|者|员|人)|谁抄表"),
    ("收费员", "person", "staff_cashier", r"(?:收费|收款|收银)(?:人员|者|员|人)|谁(?:收费|收款)"),
    ("创建人", "person", None, r"(?:创建|录入)(?:人员|者|员|人)|谁(?:创建|录入)"),
    ("修改人", "person", None, r"(?:最后)?(?:修改|更新)(?:人员|者|员|人)|谁(?:修改|更新)"),
    (
        "组织",
        "organization",
        None,
        r"水厂|营业所|分公司|部门|所属机构|组织单元|组织机构|组织(?=名称|名|编号|编码|代码|ID)",
    ),
)
_ROLES = [(role, entity, tag, re.compile(pattern)) for role, entity, tag, pattern in _ROLES]
_CANONICAL = {
    "staff_operator": "经办人",
    "staff_applicant": "申请人",
    "staff_reader": "抄表员",
    "staff_cashier": "收费员",
}
_NEGATED = re.compile(
    r"(?:不需要|无需|不要|不看|不含|不查|不按|不用|不统计|不列|不显示|不展示|排除|并非|不是|而非)"
    r"[^，,；;。！？?\n]*?(?=而是|改为|改按|只看|仅看|只按|仅按|但要|[，,；;。！？?\n]|$)"
)
_BY_ROLE = {role: pattern for role, _, _, pattern in _ROLES}
_IDENTIFIER = re.compile(r"(?:的)?\s*(?:员工)?(?:账号|工号|编号|编码|代码|ID)", re.I)
_ORG_LEVELS = {"水厂", "营业所", "分公司", "部门"}
_DDL_ACTOR = re.compile(
    r"^(?P<stem>[\u4e00-\u9fff]{1,9}?)(?:签字|签章|签名)?(?:人员|员|人|者)"
    r"(?:姓名|名称|名字|名|编号|工号|编码|ID)?(?=\s|[（(，,。/]|$)",
    re.I,
)
_SIGNING = r"(?:签字|签章|签名|经办)"
_OUTPUT_FORM = re.compile(
    r"(?:的|都|均|共同|只|仅|分别|各|要|可|需|需要|请|显示|列出|提供|保留|给出|返回|展示|填|用|人员|员工|\s)*"
    r"(工号|编号|编码|账号|代码|ID|真实姓名|姓名|名称|名字|全名)",
    re.I,
)
_LIST_GLUE = re.compile(r"(?:和|同|及|与|以及|还有|、|与其|最终|现场|\s)+")
_ROLE_STAGE = re.compile(r"(?:最终|最初|初次|末次|首轮|末轮|第[一二三四五六七八九十\d]+(?:级|轮|次))$")


def _ddl_stem(note):
    match = _DDL_ACTOR.match((note or "").strip())
    if not match or re.search(r"客户|联系人|纳税|缴费|付款|外部|供应商|厂商", match["stem"]):
        return ""
    return match["stem"]


def _schema_mentions(text, tables):
    """Match a DDL-recorded job title to its original wording, including a signing role."""
    stems = {_ddl_stem(note) for t in tables for note in t["columns"].values()}
    for stem in sorted((s for s in stems if s and s in text), key=lambda s: (-len(s), s)):
        sample = stem + "人"
        role, tag = next(
            (
                (r, tag)
                for r, entity, tag, pattern in _ROLES
                if entity == "person" and pattern.fullmatch(sample)
            ),
            (sample, None),
        )
        pattern = re.compile(
            re.escape(stem)
            + rf"(?:{_SIGNING})?(?:人员|员|人|者)|"
            + re.escape(stem)
            + _SIGNING
            + r"(?=和|与|及|、|的|均|都|姓名|工号|编号)"
        )
        for m in pattern.finditer(text):
            yield role, "person", tag, m, stem


def requested_roles(text, tables=()):
    """Return positive, verbatim mentions with qualified output intent."""
    positive = _NEGATED.sub(lambda m: " " * len(m[0]), text)
    roles = {}
    hits = []
    for role, entity, tag, pattern in _ROLES:
        for m in pattern.finditer(positive):
            label = m[0] if entity == "organization" and m[0] in _ORG_LEVELS else role
            hits.append((label, entity, tag, m, ""))
    hits.extend(_schema_mentions(positive, tables))
    # A compound title is more specific than its suffix ("项目负责人" vs "负责人").
    spans = []
    furthest = -1
    for start, end in sorted({h[3].span() for h in hits}, key=lambda s: (s[0], -s[1])):
        if end > furthest:
            spans.append((start, end))
            furthest = end
    included = set(spans)
    forms = {}
    for i in reversed(range(len(spans))):
        start, end = spans[i]
        next_start = spans[i + 1][0] if i + 1 < len(spans) else len(positive)
        after = positive[end:next_start]
        match = _OUTPUT_FORM.match(after)
        if match:
            also_name = re.match(
                r"(?:以及|和|与|及|、)(?:真实姓名|姓名|名字|名称)", after[match.end() :].lstrip()
            )
            forms[(start, end)] = not _IDENTIFIER.fullmatch(match[1]) or bool(also_name)
        elif i + 1 < len(spans) and _LIST_GLUE.fullmatch(after):
            forms[(start, end)] = forms.get(spans[i + 1], True)
    for label, entity, tag, m, stem in hits:
        if m.span() not in included:
            continue
        wants_name = forms.get(m.span(), True)
        stage_match = (
            _ROLE_STAGE.search(positive[max(0, m.start() - 9) : m.start()]) if entity == "person" else None
        )
        stage = stage_match[0] if stage_match else ""
        base_role = label
        label = stage + label
        if label not in roles or wants_name and not roles[label]["wants_name"]:
            roles[label] = {
                "role": label,
                "base_role": base_role,
                "stage": stage,
                "entity": entity,
                "tag": None if stage else tag,
                "quote": stage + m[0],
                "wants_name": wants_name,
            }
        if stem and stem not in roles[label].setdefault("ddl_stems", []):
            roles[label]["ddl_stems"].append(stem)
    return list(roles.values())


def identity_targets(schema, allowed, requested):
    """Discover actual person/organization directories by entity name and identifying columns."""
    required = {r["entity"] for r in requested}
    result = {entity: {} for entity in required}
    for name, table in schema.tables.items():
        db, _, short = name.partition(".")
        if db not in allowed:
            continue
        noun = short.lower().split("_")[-1]
        cols = table["columns"]
        if "person" in required and noun in ("user", "staff", "employee", "person"):
            display = next(
                (c for c in ("real_name", "employee_name", "staff_name", "person_name") if c in cols), None
            )
            if display and ("id" in cols or schema.keys.get(name, {}).get("primary")):
                result["person"][name] = display
        if "organization" in required and noun in ("org", "dept", "department", "organization", "branch"):
            display = next((c for c in ("org_name", "dept_name", "branch_name", "name") if c in cols), None)
            if display and {"parent_id", "org_no", "dept_code", "org_code", "dept_no"} & cols.keys():
                result["organization"][name] = display
    return result


def reviewed_roles(library, text, requested, targets):
    """Normalize only an explicitly expressed role. Event, exclusions and other scopes still match the question."""
    active = [r for r in requested if r["tag"] and r["wants_name"]]
    if not active:
        return []
    query = " ".join([text, *(_CANONICAL[r["tag"]] for r in active)])
    rules = []
    for atom in library.search(query, limit=99):
        if atom["kind"] != "relation":
            continue
        for mention in active:
            tag = mention["tag"]
            if not any(tag in group for group in atom["requirements"]):
                continue
            if atom["right"]["table"] not in targets[mention["entity"]]:
                continue
            # Preserve actual words in the handoff even when the reviewed rule uses a synonym.
            matches = [term for term in atom["match_terms"] if term in text]
            rules.append(
                {
                    **atom,
                    "match_terms": list(dict.fromkeys([*matches, mention["quote"]])),
                    "role_quote": mention["quote"],
                    "role": mention["role"],
                }
            )
    return rules


def role_columns(mention, columns):
    role = mention["role"]
    if mention["entity"] == "organization":
        # An organization identifier is a possible route to an organizational unit, not evidence of its level.
        return [
            c
            for c, note in columns.items()
            if c not in {"tenant_id", "parent_id"}
            and (
                re.fullmatch(r"(?:org|organize|dept|department|branch)_?(?:id|no|code|name)", c)
                or c in {"ltdno", "ltd_no"}
                and "分公司" in (note or "")
                or re.fullmatch(
                    r"(?:所属)?" + re.escape(mention["quote"]) + r"(?:名称|名|编号|ID|编码)", note or "", re.I
                )
            )
        ]
    pattern = _BY_ROLE.get(mention.get("base_role", role))
    return [
        c
        for c, note in columns.items()
        if (pattern and pattern.search(note or ""))
        or _ddl_stem(note) in mention.get("ddl_stems", ())
        or role == "创建人"
        and c == "created_by"
        or role == "修改人"
        and c in {"updated_by", "last_modified_by"}
    ]


def role_candidates(source, schema, requested, targets, reviewed):
    result = []
    cols = schema.tables[source]["columns"]
    keys = schema.keys.get(source, {})
    for mention in requested:
        entity, role = mention["entity"], mention["role"]
        for target, display in targets[entity].items():
            if source == target:
                continue
            known = [
                a
                for a in reviewed
                if a["role"] == role and a["left"]["table"] == source and a["right"]["table"] == target
            ]
            facts = list(dict.fromkeys(a["left"]["column_or_key"] for a in known))
            ddl_columns = role_columns(mention, cols)
            source_cols = [c for c in facts if c in cols] or ddl_columns
            if not source_cols:
                continue
            local_names = [
                c
                for c in ddl_columns
                if c.endswith("_name") or re.fullmatch(r"[\u4e00-\u9fff]{1,8}(?:姓名|名称)", cols[c] or "")
            ]
            specific_unit = entity == "organization" and role in _ORG_LEVELS
            if specific_unit:
                local_names = [
                    c
                    for c in local_names
                    if role in (cols[c] or "") or role == "部门" and c in {"dept_name", "department_name"}
                ]
            source_cols = list(dict.fromkeys([*source_cols, *local_names]))
            pairs = {
                (a["left"]["column_or_key"], a["right"]["column_or_key"])
                for a in known
                if a["left"]["column_or_key"] in cols
                and a["right"]["column_or_key"] in schema.tables[target]["columns"]
            }
            proof = "reviewed_role_relation" if len(pairs) == 1 else "ddl_role_column"
            if not pairs:
                declared = [
                    fk["keys"]
                    for fk in keys.get("foreign", [])
                    if fk["target"] == target and any(c in source_cols for c, _ in fk["keys"])
                ]
                if len(declared) == 1:
                    pairs = set(map(tuple, declared[0]))
                    proof = "declared_foreign_key"
            unresolved = []
            stage = mention.get("stage")
            if stage and not any(stage in cols[c] for c in source_cols):
                unresolved.append(f"字段注释未证明属于“{stage}”阶段，请核对签字记录的环节。")
            if specific_unit and not local_names:
                unresolved.append("需核对该业务单位在组织目录中的层级和名称。")
            if proof == "ddl_role_column" and not local_names:
                unresolved.append("目录仅证实角色字段存在，编号映射及连接口径由图谱核验。")
            if len(source_cols) > 1 and not local_names and proof == "ddl_role_column":
                unresolved.append("有多个来源字段，需区分其业务角色。")
            row = {
                "role": role,
                "entity": entity,
                "quote": mention["quote"],
                "target": target,
                "target_unique": len(targets[entity]) == 1,
                "display_column": display,
                "source_columns": source_cols,
                "local_display_columns": local_names,
                "basis": proof,
                "key_pairs": [list(p) for p in sorted(pairs)] if proof != "ddl_role_column" else [],
                "needs_lookup": mention["wants_name"] and not local_names,
                "unresolved": unresolved,
            }
            if proof == "reviewed_role_relation":
                row["rule_id"] = known[0]["id"]
            result.append(row)
    return result
