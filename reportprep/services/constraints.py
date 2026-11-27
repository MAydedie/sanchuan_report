"""Conservative checks for explicit changes to a documented fee or reporting grain."""

import re
from decimal import Decimal, InvalidOperation


NUM = r"(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百千]+)"
FEE = re.compile(
    rf"(?:手续费|工本费|补卡费|收费|费率|单价|每笔|每张|每条)[^，。；;\d]{{0,10}}?({NUM})\s*(元|块钱|块|%|％)"
)
UNIT_PRICE = re.compile(rf"({NUM})\s*(元|块钱|块)\s*(?:/|／|每)\s*(?:笔|次|张|条)")
NEW_FEE = re.compile(rf"(?:改为|改成|改收|调为|调整为|变为|现收)\s*({NUM})\s*(元|块钱|块|%|％)?")
PERIOD = re.compile(
    r"(?:按|逐|每)(?:自然)?(年度?|季度?|月份?|周|星期|日|天)(?!期|起|止|历)"
    r"|(年度|季度|月度|周度|每日|每天)(?:统计|汇总|分组|小计|合计|汇整)"
)
DIGITS = dict(zip("零一二三四五六七八九", range(10))) | {"两": 2}


def number(value):
    try:
        return Decimal(value)
    except InvalidOperation:
        total = 0
        digit = 0
        for char in value:
            if char in DIGITS:
                digit = DIGITS[char]
            elif char in "十百千":
                total += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[char]
                digit = 0
            else:
                return None
        return Decimal(total + digit)


def period_units(text):
    times = {(match[1] or match[2]).replace("每", "") for match in PERIOD.finditer(text)}
    return {"日" if t in {"日", "天"} else "周" if t == "星期" else t[0] for t in times}


def requested_changes(case, request):
    documented = case.get("calculation_preview", {}).get("amount_per_detail", {})
    original = documented.get("value")
    changes = []
    if original is not None:
        for clause in re.split(r"[，。；;\n]", request.text):
            mentions = [*FEE.finditer(clause), *UNIT_PRICE.finditer(clause)]
            if re.search(r"手续费|工本费|补卡费|收费|费率|单价|每笔", clause):
                replacements = list(NEW_FEE.finditer(clause))
                if replacements:
                    mentions = replacements
            for match in mentions:
                if match[2] in {"%", "％"} or number(match[1]) != Decimal(str(original)):
                    changes.append(("fee", match[0]))
        for key, value in request.parameters.items():
            if key in {"手续费单价", "每笔手续费", "工本费单价", "fee_per_detail", "amount_per_detail"}:
                if value is not None and number(str(value).strip().removesuffix("元")) != Decimal(
                    str(original)
                ):
                    changes.append(("parameter_fee", key))
    baseline = period_units(case["grain"]) | period_units(case["request"])
    for unit in sorted(period_units(request.text) - baseline):
        changes.append(("period", unit))
    return changes


def changed_scope_unresolved(case, request, selection):
    changes = requested_changes(case, request)
    if selection.mode == "replay":
        return changes
    unresolved = []
    for kind, value in changes:
        if kind in {"fee", "parameter_fee"}:
            legacy_literals = {
                f"{case['id']}:o{i}" for i, op in enumerate(case["operations"]) if op["op"] == "literal"
            }
            conflicting = any(s.source in legacy_literals for s in selection.steps)
            supported = any(s.source == "request" and s.quote and value in s.quote for s in selection.steps)
        else:
            conflicting = False
            supported = any(
                s.source == "request" and s.op == "group" and s.quote and value in period_units(s.quote)
                for s in selection.steps
            )
        if conflicting or not supported:
            unresolved.append((kind, value))
    return unresolved
