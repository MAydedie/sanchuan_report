"""Check scoped report operations against quoted intent and table-qualified DDL bindings."""

import ast
import re

_CLAUSE = re.compile(r"[^，,。；;！？\n]+")
_CHANGE = r"改(?:用|按|为|成)|换用|改以|调整为"
_DATE_SUFFIX = r"日期|时间|时点|日(?!期)"
_DATE = re.compile(
    rf"(?P<cue>不再按|不按|不用|不要按|排除|{_CHANGE}|按照|根据|依据|仅按|只按|使用|按|以)"
    rf"(?:照|记录的|档案的|业务的)?(?P<role>[\u4e00-\u9fff]{{1,10}}?)(?P<suffix>{_DATE_SUFFIX})"
)
_DATE_IN_RANGE = re.compile(
    rf"(?P<role>[\u4e00-\u9fff]{{1,8}}?)(?:{_DATE_SUFFIX})(?:落)?在(?:所选|本次|指定|给定|起止|范围|区间)"
)
_GRAIN = re.compile(
    r"(?:按(?:照)?|以)(?P<axis>[\w、+＋/与和及（）() ]{1,27}?)(?:分别)?(?:分组|汇总|为单位|去重)"
)
_PER_ROW = re.compile(
    r"(?:每一?(?:个|份|张|本|家|位|名|条|笔)?|一)(?P<axis>\w{1,15}?)"
    r"(?:分别|各自|各|都)?(?:只|仅)?(?:汇总(?:成|为)|合并(?:成|为)|整理(?:成|为)|"
    r"显示|展示|输出|列出|占用|形成|生成|出|列|占)?一行"
    r"(?=$|[\s、:：]|并|且|再|即可|以便|带上|显示|输出|展示|的(?:结果|数据|记录|明细))"
)
_PARTS = re.compile(r"[\s、+＋/（）()]+|(?:与|和|及)")
_EMPTY = re.compile(r"空集|无记录|无明细|没(?:有)?(?:记录|明细)|没有数据|零笔记录|无数据")
_NULL_CELL = re.compile(r"为空|为\s*NULL|空值|缺失值|NULL\s*值|^NULL\s", re.I)
_ZERO = re.compile(r"(?:按|补|置|返回|为|计作|记作|显示|计|填|用)\s*(?:为|成|作)?\s*(?:0(?![\d.])|零)")
_KEEP = re.compile(r"(?:保留|保持|仍为|返回|显示|为)\s*(?:原始)?(?:空值|NULL|空白|空(?!集))|留空", re.I)
_DENY_ZERO = re.compile(
    r"(?:不要|不得|不可|不能|不应|不)(?:再|要)?(?:返回|填|补|置|按|算|记|显示|计)(?:为|成|作)?\s*[零0]"
)
# Domain-independent DDL naming and business-event spellings. Unknown roles must have a column comment.
_ALIASES = (
    ("创建", "建立", "录入", "建档", "created"),
    ("修改", "更新", "modified", "updated"),
    ("审核", "审批", "approve", "approval", "review"),
    ("完成", "完结", "finish", "complete"),
    ("结算", "结账", "settle"),
    ("立户", "开户", "open_account"),
)
_IDENT = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*")
_ALL_NULL_GROUP = re.compile(
    r"(?:全(?:部|都)?|均|都)(?:都|是|为|未曾)?(?:没(?:有)?填(?:写)?|未填(?:写)?|为空|空值|NULL)"
    r"[^。；;！？\n]{0,28}?(?:显示|保留|返回|输出|保持|展示)(?:为|成)?\s*(?:空值|NULL|空白|空(?!集))",
    re.I,
)
_MISSING = r"(?:没(?:有)?填(?:写)?|未填(?:写)?|未录入|未填写|空值|为空|缺失|NULL)"
_SKIP = r"(?:跳过|略过|忽略|剔除|排除|不参与(?:平均|计算)?|不计入(?:平均|计算)?)"


def _date_role(value):
    role = re.sub(r"^(?:照|按|以|实际|本次|档案的?|记录的?)|的$", "", value)
    for group in _ALIASES:
        if any(role.endswith(word) for word in group):
            return group[0]
    return role


def _date_field(name, label):
    return bool(re.search(r"(?:^|_)(?:date|time|at)(?:_|$)", name) or re.search(_DATE_SUFFIX, label))


def _role_matches(role, column):
    name, comment = column
    if not _date_field(name, comment):
        return False
    aliases = next((g for g in _ALIASES if role in g), (role,))
    return any(alias in name.lower() or alias in comment for alias in aliases)


def _metric(text):
    if re.search(r"计数|笔数|件数|行数|COUNT\b", text, re.I):
        return "count"
    if re.search(r"合计|总额|金额|费用|水费|手续费|SUM\b", text, re.I):
        return "sum"
    return ""


def _null_facts(text):
    facts = []
    for m in _ALL_NULL_GROUP.finditer(text):
        if not re.search(r"不能|不应|不要|无需|不再|不得|不(?:显示|保留|输出|返回)", m[0]):
            facts.append({"quote": m[0], "axis": "all_null_group", "action": "null", "metric": "average"})
    for clause_match in _CLAUSE.finditer(text):
        # An explicit empty-set condition also governs the coordinated count/SUM clauses.
        clause = clause_match[0]
        empty = bool(_EMPTY.search(clause))
        for part in re.split(r"、|但|而|并且", clause):
            cell = _NULL_CELL.search(part)
            if not empty and not cell:
                continue
            action = "no_zero" if _DENY_ZERO.search(part) else "zero" if _ZERO.search(part) else ""
            if not action and _KEEP.search(part):
                # “字段为空” describes an input. An explicit output directive is needed to retain NULL.
                remaining = part if empty else part[cell.end() :]
                if _KEEP.search(remaining):
                    action = "null"
            if action:
                subject = ""
                if not empty:
                    # Identify the field whose NULL is being handled; unrelated measures are independent.
                    after = re.match(r"([\w]+?)(?=按|补|置|为|保留|返回|显示)", part[cell.end() :].strip())
                    subject = part[: cell.start()].strip() or (after[1] if after else "")
                    subject = re.split(r"[、，/ ]|若|如果|当", subject)[-1]
                    subject = re.sub(r"^(?:字段|输入)|(?:字段|的值)$", "", subject)
                facts.append(
                    {
                        "quote": clause,
                        "axis": "empty_set" if empty else "null_value",
                        "metric": _metric(part),
                        "subject": subject,
                        "action": action,
                    }
                )
    for match in re.finditer(
        r"\b(?:COALESCE|IFNULL)\s*\(\s*(?:(SUM|COUNT|AVG|MIN|MAX)\s*\(\s*([\w.]+)\s*\)|([\w.]+))\s*,\s*0(?:\.0+)?\s*\)",
        text,
        re.I,
    ):
        aggregate, operand, field = match.groups()
        facts.append(
            {
                "quote": match[0],
                "axis": "empty_set" if aggregate else "null_value",
                "subject": (field or operand).split(".")[-1],
                "metric": _metric(aggregate or ""),
                "action": "zero",
            }
        )
    return facts


def calculation_scope_hints(text):
    """Machine-readable evidence for planning. Quotes are copied verbatim from the request."""
    dates, grains = [], []
    for part in _CLAUSE.finditer(text):
        clause = part[0]
        for m in _DATE.finditer(clause):
            tail = clause[m.end() :]
            # Sorting, display and grouping on a date do not change a WHERE date window.
            if re.match(r"(?:来)?(?:排序|分组|汇总|展示|显示|打印|升序|降序)", tail):
                continue
            if re.search(r"(?:显示|列出|展示|打印)$", clause[: m.start()]):
                continue
            role = _date_role(m["role"])
            if role and role not in {"业务", "统计", "开始", "截止", "结束", "所选", "起止", "自然", "指定"}:
                old = re.search(r"(?:原来|原先|以前|原流程|旧口径|过去)(?:是|采用)?$", clause[: m.start()])
                dates.append(
                    {
                        "quote": m[0],
                        "role": role,
                        "use": (
                            "historical"
                            if old
                            else ("excluded" if m["cue"].startswith(("不", "排除")) else "window")
                        ),
                    }
                )
        for m in _DATE_IN_RANGE.finditer(clause):
            if not any(
                x["quote"] in clause and (m[0] in x["quote"] or x["role"] == _date_role(m["role"]))
                for x in dates
            ):
                dates.append({"quote": m[0], "role": _date_role(m["role"]), "use": "window"})
        for pattern in (_GRAIN, _PER_ROW):
            for m in pattern.finditer(clause):
                if re.search(r"不再|不是|不要|不得|不按|不以|不用|取消|不$", clause[: m.start() + 1]):
                    continue
                axes = [a for a in _PARTS.split(m["axis"]) if a]
                if not axes:
                    continue
                intermediate = bool(re.search(r"(?:先|首先|内部)$", clause[: m.start()]))
                strict = pattern is _PER_ROW or bool(re.search(r"只|仅|改|换$", clause[: m.start()]))
                grains.append(
                    {
                        "quote": m[0],
                        "axes": axes,
                        "intermediate": intermediate,
                        "strict": strict,
                        "kind": "distinct" if m[0].endswith("去重") else "group",
                    }
                )
    return {"date_windows": dates, "row_grains": grains, "null_policies": _null_facts(text)}


def _bound_columns(fields, physical):
    return [
        (col, physical[tag][col])
        for f in fields
        for tag, sep, col in [f.partition(".")]
        if sep and col in physical.get(tag, {})
    ]


def _window_operands(expression):
    """Window predicates, unlike accompanying NOT_NULL checks, identify the scoped date."""
    if not expression:
        return []
    try:
        tree = ast.parse(expression, mode="eval")
    except (ValueError, SyntaxError, RecursionError):
        return []
    operands = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            terms = [node.left, *node.comparators]
            if any(isinstance(t, ast.Constant) and t.value is None for t in terms):
                continue
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "BETWEEN":
            terms = node.args[:1]
        else:
            continue
        operands.extend(
            f"{t.value.id}.{t.attr}"
            for t in terms
            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
        )
    return operands


def _rule_columns(rule, physical, tables, detail=None):
    tokens = set(_IDENT.findall(rule["detail"] if detail is None else detail))
    return [
        (col, label)
        for tag, cols in physical.items()
        if tables[tag]["table"] in rule["tables"]
        for col, label in cols.items()
        if col in tokens
    ]


def _check_dates(rule, step, hints, physical, tables, text):
    if step.op not in {"time_window", "filter"}:
        return None
    expression_fields = _window_operands(step.expression)
    if step.op == "filter":
        # A dated field may be present for a NULL guard or as an additional projection.
        # An actual date operand or an independently stated date-range filter identifies a window.
        if step.expression:
            if not any(_date_field(*col) for col in _bound_columns(expression_fields, physical)):
                return None
        else:
            description = step.detail or step.quote
            if re.search(r"非空|不为空|为空|IS_?NULL|NOT_?NULL", description, re.I) and not re.search(
                r"区间|起止|开始.{0,8}结束|范围|BETWEEN", description, re.I
            ):
                return None
            if not (
                any(_date_field(*col) for col in _bound_columns(step.fields, physical))
                and (
                    re.search(r"区间|起止|开始.{0,8}结束|日期范围|时间范围|BETWEEN", description, re.I)
                    or (
                        re.search(r"筛选|限定|过滤|筛|限制", description)
                        and (
                            _DATE.search(description)
                            or any(h["quote"] in description for h in hints["date_windows"])
                        )
                    )
                )
            ):
                return None
    roles = hints["date_windows"]
    if rule and "结束日加" in rule["detail"] and "仅需求明确" in rule.get("guard", ""):
        if not (
            re.search(r"(?:结束日?|截止日?).{0,8}(?:加|延后|后移)\s*[一1]\s*天", text)
            and re.search(r"包含两端|两端.{0,4}(?:均含|包含)|闭区间", text)
        ):
            return "历史日期区间会移动结束日或改变边界，当前需求未确认完整边界。"
    if not roles:
        return None
    selected = _bound_columns(expression_fields or step.fields, physical)
    # A date used only as a non-null guard does not set the window.
    cols = (
        selected
        if not rule
        else _rule_columns(rule, physical, tables, re.split(r"并要求|同时要求|且要求", rule["detail"])[0])
    )
    if rule and not cols and not _rule_columns(rule, physical, tables):
        return None  # A role-neutral boundary rule can be composed on a separately checked date.
    positive = [x for x in roles if x["use"] == "window"]
    local = [x for x in positive if x["quote"] in step.quote]
    expected = local or positive
    if any(_role_matches(x["role"], col) for x in roles if x["use"] == "excluded" for col in cols):
        return "日期窗口引用了需求明确排除的日期角色。"
    if expected and not any(_role_matches(x["role"], col) for x in expected for col in cols):
        return "日期窗口尚未绑定当前要求的日期角色：" + "、".join(dict.fromkeys(x["role"] for x in expected))
    return None


def _axis_matches(axis, col):
    name, label = col
    if axis in {"日", "天", "周", "月", "年", "季度", "自然月"}:
        return _date_field(name, label)
    if axis == name or (axis and axis in label):
        return True
    stem = re.sub(r"(?:编号|编码|名称|代码|号)$", "", axis)
    return len(stem) >= 2 and stem in label


def _check_grain(rule, step, hints, physical, tables):
    if rule and rule["op"] == "aggregate_append" and re.search("明细.{0,32}追加", rule["detail"]):
        if any(g["strict"] and not g["intermediate"] and g["kind"] == "group" for g in hints["row_grains"]):
            return "历史规则把总计追加在明细后；当前要求按新的行粒度输出，需确认是否仍需原明细及总计。"
    if step.op not in {"group", "distinct"}:
        return None
    grains = [g for g in hints["row_grains"] if g["kind"] == step.op]
    if not grains:
        return None
    local = [g for g in grains if g["quote"] in step.quote]
    if rule and re.search(r"先按.+(?:分组|汇总).+再", rule["detail"]) and not local:
        return None  # Grouping within a subquery can differ from the final output grain.
    target = local or [g for g in grains if not g["intermediate"]]
    if not target:
        return None
    cols = _rule_columns(rule, physical, tables) if rule else _bound_columns(step.fields, physical)
    if rule and step.op == "distinct" and re.search("整行|所有展示字段", rule["detail"]):
        if any(not all(re.search("整行|全部展示列|全部展示字段", a) for a in g["axes"]) for g in target):
            return "历史整行去重和需求指定的去重键不同。"
    if not cols and rule:
        return None  # No fixed physical grouping in this rule.
    for g in target:
        for axis in g["axes"]:
            if not any(_axis_matches(axis, col) for col in cols):
                return f"“{g['quote']}”的分组或去重维度 {axis} 尚未在字段绑定中得到验证。"
            if axis in {"月", "自然月", "季度", "年", "周"} and not re.search(
                rf"(?:按|每|自然|年){axis}|{axis}(?:份|度|粒度|区间|分组)",
                (rule["detail"] if rule else step.detail),
            ):
                return f"“{g['quote']}”需要时间分桶，单独绑定明细日期会改变分组。"
        if g["strict"] and any(
            not any(_axis_matches(a, col) for a in g["axes"])
            for col in cols
            if rule or col[0].endswith(("_id", "_no", "_code"))
        ):
            return f"“{g['quote']}”限定了每行的粒度，额外的分组键会拆分一行。"
    return None


def _expression_null_facts(expression):
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        return []
    facts = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id == "COALESCE" and len(node.args) == 2:
            operand, fallback = node.args
        elif node.func.id == "WHEN" and len(node.args) == 3:
            cond, yes, no = node.args
            if not isinstance(cond, ast.Call) or not isinstance(cond.func, ast.Name) or len(cond.args) != 1:
                continue
            if cond.func.id not in {"IS_NULL", "NOT_NULL"}:
                continue
            operand = cond.args[0]
            fallback = yes if cond.func.id == "IS_NULL" else no
        else:
            continue
        if (
            not isinstance(fallback, ast.Constant)
            or type(fallback.value) not in (int, float)
            or fallback.value != 0
        ):
            continue
        aggregate = ""
        if isinstance(operand, ast.Call) and isinstance(operand.func, ast.Name) and len(operand.args) == 1:
            if operand.func.id not in {"SUM", "COUNT", "AVG", "MIN", "MAX"}:
                continue
            aggregate, operand = operand.func.id, operand.args[0]
        if isinstance(operand, ast.Attribute):
            facts.append(
                {
                    "axis": "empty_set" if aggregate else "null_value",
                    "metric": _metric(aggregate),
                    "subject": operand.attr,
                    "action": "zero",
                }
            )
    return facts


def check_calculation_scope(rule, step, *, text, grain, physical, tables, hints=None):
    """Return an issue for a conflicting/unverified rule, or validate the step alone with rule=None.

    Model-generated grain is context only. Positive validation must come from a requirement span
    and columns in the active table(s). A caller rejecting a rule can recheck the independent step.
    """
    hints = hints if hints is not None else calculation_scope_hints(text)
    issue = _check_dates(rule, step, hints, physical, tables, text) or _check_grain(
        rule, step, hints, physical, tables
    )
    if issue:
        return issue
    if not hints["null_policies"]:
        return None
    proposed_facts = _null_facts(rule["detail"] if rule else step.detail)
    if not rule and step.expression:
        proposed_facts.extend(_expression_null_facts(step.expression))
    for required in hints["null_policies"]:
        for offered in proposed_facts:
            if required["axis"] != offered["axis"]:
                continue
            if required["axis"] == "null_value" and required["subject"] and offered["subject"]:
                subjects = [required["subject"], offered["subject"]]
                bindings = (
                    _rule_columns(rule, physical, tables) if rule else _bound_columns(step.fields, physical)
                )
                if not (
                    any(a in b for a, b in (subjects, subjects[::-1]))
                    or any(all(s in name or s in label for s in subjects) for name, label in bindings)
                ):
                    continue
            if required["metric"] and offered["metric"] and required["metric"] != offered["metric"]:
                continue
            if required["action"] in {"no_zero", "null"} and offered["action"] == "zero":
                return f"“{required['quote']}”要求的空值处理与补零冲突。"
            if required["action"] == "zero" and offered["action"] in {"null", "no_zero"}:
                return f"“{required['quote']}”要求补零，当前运算保留了空值。"
    return None


def _full_field(plan, ref, col):
    for table in plan.graph_hints.get("tables", []):
        if table.get("ref") == ref and col in table.get("column_names", []):
            props = table.get("selector", {}).get("properties", {})
            return f"{props.get('database')}.{props.get('table')}.{col}"
    return None


def _single_operand(plan, expression, function):
    match = re.fullmatch(rf"\s*{function}\s*\(\s*(\w+)\.(\w+)\s*\)\s*", expression, re.I)
    return _full_field(plan, *match.groups()) if match else None


def _pure_missing_filter(plan, step, field, avg_quote):
    args = step["args"]
    if args.get("fields") != [field] or args.get("historical_calculation"):
        return False
    quote = args.get("requirement_span", "")
    detail = args.get("detail", "")
    desc = " ".join([quote, detail])
    if re.search(r"[><=≤≥;；]|且|同时|或|还需|另外|取消|作废|拒绝|撤销|审批|审核状态", desc):
        return False
    if args.get("expression"):
        return _single_operand(plan, args["expression"], "NOT_NULL") == field
    # A model can omit the expression. Only an isolated missing-value directive is sufficient here.
    for passage in set([quote, detail]):
        passage = passage.strip(" ，。；;")
        match = re.fullmatch(
            rf"{_MISSING}(?P<metric>[\w]{{1,20}}?)的(?P<record>[\w]{{1,15}}?)(?:直接)?{_SKIP}", passage, re.I
        )
        if (
            match
            and match["metric"] in avg_quote
            and (
                match["record"] in avg_quote
                or match["record"] in {"行", "记录", "样本", "数据", "明细", "单据"}
            )
        ):
            continue
        metric = re.fullmatch(
            rf"(?:只保留|只取|仅保留|仅取)?(?P<name>[\w]{{1,25}}?)(?:非空|不为空)(?:的(?:行|记录|样本|数据|明细))?",
            passage,
            re.I,
        )
        if not metric or not (metric["name"] in avg_quote or metric["name"] == field.rsplit(".", 1)[-1]):
            return False
    return True


def preserve_empty_groups(plan, text):
    """Keep established groups when AVG ignores a missing measure. Return the same handoff."""
    scope = [fact for fact in _null_facts(text) if fact["axis"] == "all_null_group"]
    if plan.status != "ready_for_match" or len(scope) != 1 or not re.search(r"平均|均值|\bAVG\b", text, re.I):
        return plan
    steps = plan.semantics["steps"]
    averages = [step for step in steps if step["op"] == "average"]
    groups = [step for step in steps if step["op"] == "group"]
    all_null = scope[0]
    if not averages:
        return plan

    def pending():
        reason = f"“{all_null['quote']}”要求保留全空分组，需核对分组、均值字段及行筛选，现有约束保留待核。"
        if reason not in plan.open_items:
            plan.open_items.append(reason)
        plan.semantics["partial"] = True
        return plan

    if len(groups) != 1 or len(averages) != 1:
        return pending()
    group, avg = groups[0], averages[0]
    args = avg["args"]
    fields = args.get("fields", [])
    field = fields[0] if len(fields) == 1 else ""
    avg_quote = args.get("requirement_span", "")
    if (
        not field
        or not avg_quote
        or avg_quote not in text
        or not group["args"].get("fields")
        or steps.index(group) > steps.index(avg)
        or (args.get("expression") and _single_operand(plan, args["expression"], "AVG") != field)
    ):
        return pending()
    if not any(
        _full_field(plan, t["ref"], field.rsplit(".", 1)[-1]) == field for t in plan.graph_hints["tables"]
    ):
        return pending()
    suspects = [
        step
        for step in steps
        if step["op"] == "filter"
        and field in step["args"].get("fields", [])
        and re.search(
            rf"非空|不为空|NOT_NULL|{_MISSING}",
            " ".join(step["args"].get(key, "") for key in ("requirement_span", "detail", "expression")),
            re.I,
        )
    ]
    if not suspects:
        if any(
            s["op"] == "filter"
            and not s["args"].get("fields")
            and re.search(
                rf"非空|不为空|NOT_NULL|{_MISSING}",
                s["args"].get("detail", "") + s["args"].get("expression", ""),
                re.I,
            )
            for s in steps
        ):
            return pending()
        return plan
    ids = {step["id"] for step in suspects}
    for s in suspects:
        if (
            steps.index(s) >= steps.index(group)
            or not s["args"].get("requirement_span")
            or s["args"]["requirement_span"] not in text
            or not _pure_missing_filter(plan, s, field, avg_quote)
        ):
            return pending()
    # A different branch or aggregate may depend on those rows. Preserve that original filter for review.
    if any(step not in (group, avg) and ids.intersection(step["inputs"]) for step in steps):
        return pending()
    if any(
        step["op"]
        in {"sum", "total", "count", "conditional_sum", "aggregate_append", "union_all", "min", "max"}
        for step in steps
    ):
        return pending()
    flat = not group["inputs"] and not avg["inputs"]
    if not flat and not ids.intersection(group["inputs"] + avg["inputs"]):
        return pending()
    if len(suspects) != 1:
        return pending()
    filt = suspects[0]
    if flat:
        group["inputs"] = list(
            dict.fromkeys(
                [
                    *filt["inputs"],
                    *(
                        s["id"]
                        for s in steps[: steps.index(group)]
                        if s is not filt and s["op"] in {"filter", "time_window"}
                    ),
                ]
            )
        )
    for step in (group, avg):
        if filt["id"] in step["inputs"]:
            step["inputs"] = list(
                dict.fromkeys(
                    upstream
                    for original in step["inputs"]
                    for upstream in (filt["inputs"] if original == filt["id"] else [original])
                )
            )
    if group["id"] not in avg["inputs"]:
        avg["inputs"].append(group["id"])
    steps.remove(filt)
    args["null_policy"] = {
        "axis": "all_null_group",
        "measure": field,
        "aggregate_input": "skip_null",
        "keep_group": True,
        "all_null_result": None,
        "group_step": group["id"],
        "requirement_spans": list(dict.fromkeys([filt["args"]["requirement_span"], all_null["quote"]])),
    }
    args["detail"] = "在分组内对该指标的非空值求平均；全组指标都为空时保留该行，均值为 NULL。"
    avg["evidence_refs"] = list(dict.fromkeys([*avg["evidence_refs"], *filt["evidence_refs"]]))
    policies = plan.semantics.setdefault("requested_scope", {}).setdefault("null_policies", [])
    if all_null not in policies:
        policies.append(all_null)
    return plan
