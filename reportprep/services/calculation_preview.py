"""Compute a money preview only when a unit price and the counted detail population are established."""

import re
from decimal import Decimal, InvalidOperation, localcontext

_UNIT = re.compile(
    r"(?:每(?:一)?(?:笔|行|(?:条|个)(?:去重后(?:的)?)?[^，。；;！？\n\d]{0,8}(?:明细|记录|流水))[^，。；;！？\n\d]{0,18}?(?P<a>\d+(?:\.\d+)?)\s*元|(?P<b>\d+(?:\.\d+)?)\s*元\s*[/／]\s*[笔行])"
)
_FEE = re.compile(r"手续费|工本费|补卡费|服务费|单价|费率|计费|收取")
_COMPLEX = re.compile(
    r"折扣|百分[之比]|千分之|阶梯|封顶|至少收|其中|若|如果|除非|假设|假如|假定|预计|估计|估算|"
    r"大约|可能|大概|估值|暂定|不确定|未确认|待确认|待核实|未核实|还没定|猜测|猜的|平均单价|不得|取消|不是|不要|不按|不收|不再|不计|[%％]"
)
_TOTAL = re.compile(r"合计|总计|总额|共计|加总|汇总")
_UNRELATED_PRICE = re.compile(
    r"余额|实收金额|水量费|缴费金额|电费|水费|本金|欠款|充值金额|保险费|交易金额|税额"
)
_UPDATED = re.compile(r"调整为|调整至|调为|改为|改成|改收|改按|现按|现收|现为|现在为|现行(?:标准)?为")
_OLD = re.compile(r"原先|原来|旧价|旧标准|原价|旧单价|原单价|以前|原为|过去|原每|原本|原标准")
_MONEY = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*元")
_UNIT_SUBJECT = re.compile(r"每(?:一)?(?:笔|行|条(?:记录|明细)|个明细)")
_DIGITS = dict(zip("零一二三四五六七八九", range(10))) | {"两": 2}
_COUNT = re.compile(
    r"(?:整行)?去重(?:后的?|完毕后?|完成后?|明细|记录|笔数|数)"
    r"(?P<subject>(?:的|业务|实际|有效|明细|记录|流水|总数|数量|条数|笔数|行数|数|共计|合计|共有|剩余|得到|已确认|已核实|确认为|核对后|确认|为|是|有|共|计|剩|[：:\s])*+)"
    r"(?P<value>\d{1,15}|[零一二两三四五六七八九十]{1,3})(?P<unit>\s*(?:笔|行|条))?(?![\d.零一二两三四五六七八九十百千万])"
)
_UNCONFIRMED_COUNT = re.compile(
    r"(?:约|近|是否|多于|少于|超过|多达|不到|以上|以下|左右|上下|大于|小于|不满|至多|至少|最多|最少|"
    r"或者?|可能|疑似|不一定|尚未|并非|并不|不等于|不足|预期|暂按|示例|举例|算作|以为|预计|假设|不是|"
    r"\d\s*[~～至到－-]\s*\d|[笔条行]\s*(?:到|至|还是|和\s*\d+\s*[笔条行])|[笔行条]?\s*[?？])"
)


def _amounts(text):
    amounts = set()
    for clause in re.split(r"[，,。；;\n]", text):
        if _UNRELATED_PRICE.search(clause) or not _FEE.search(clause):
            continue
        for match in _UNIT.finditer(clause):
            if re.search(r"[-−负]\s*$", clause[: match.start("a") if match["a"] else match.start("b")]):
                continue
            amounts.add(Decimal(match["a"] or match["b"]))
    return amounts


def _request_price(text):
    """Distinguish an explicit replacement from coincidental amounts and old rates."""
    active = set()
    historical = set()
    fee_in_request = bool(_FEE.search(text))
    for clause in re.split(r"[，,。；;\n]|(?:同时|另外|以及|并且)(?=余额|实收金额|本金|手续费|工本费)", text):
        if not _MONEY.search(clause):
            continue
        parts = _UPDATED.split(clause, maxsplit=1)
        if len(parts) == 2 and _UNRELATED_PRICE.search(parts[0]) and not _FEE.search(parts[0]):
            continue
        for index, part in enumerate(parts):
            if not _MONEY.search(part):
                continue
            if _UNRELATED_PRICE.search(part) and not _FEE.search(part):
                continue
            values = _amounts(part)
            if (
                index
                and fee_in_request
                and not _UNRELATED_PRICE.search(part)
                and (_FEE.search(parts[0]) or re.fullmatch(r"\s*(?:现|现在|现行|本次|本期)?\s*", parts[0]))
            ):
                values |= _amounts("手续费" + part)
                if _UNIT_SUBJECT.search(parts[0]) and _FEE.search(parts[0]):
                    bare = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*元\s*", part)
                    if bare:
                        values.add(Decimal(bare[1]))
            declared = {Decimal(m) for m in _MONEY.findall(part)}
            if index == 0 and (len(parts) > 1 or _OLD.search(part)):
                if _UNRELATED_PRICE.search(part) or not fee_in_request:
                    return None
                historical.update(declared)
                continue
            if declared != values:
                return None
            active.update(values)
    if historical and not active:
        return None
    return active


def _count_number(text):
    if text.isdigit():
        return int(text)
    if text in _DIGITS:
        return _DIGITS[text]
    match = re.fullmatch(r"([二三四五六七八九]?)十([一二三四五六七八九]?)", text)
    if match:
        return 10 * _DIGITS.get(match[1], 1) + _DIGITS.get(match[2], 0)
    return None


def _effective_count(request):
    supplied = request.known_values.detail_count
    asserted = set()
    for clause in re.split(r"[，,。；;\n]", request.text):
        if "去重" not in clause:
            if re.search(
                r"(?:其实|另一(?:说法|口径)|也可能|或是|另称|也许|或者|还是|改为|改成)(?:是|共|为|有)?\s*\d+\s*(?:笔|条|行)",
                clause,
            ):
                return None
            continue
        matches = list(_COUNT.finditer(clause))
        if not matches and re.search(
            r"去重后.{0,22}?(?:[-−负]|\d[.\d]*|[零一二三四五六七八九十]+)\s*(?:笔|行|条)", clause
        ):
            return None
        for match in matches:
            tail = clause[match.end() :]
            if _UNCONFIRMED_COUNT.search(clause) or re.match(r"\s*(?:余|多|几|来|余下|元|个|户|套|%)", tail):
                return None
            if not match["unit"] and "数" not in match[0][: match.start("value") - match.start()]:
                return None
            n = _count_number(match["value"])
            if n is None:
                return None
            asserted.add(n)
    if supplied is not None:
        asserted.add(supplied)
    if len(asserted) != 1:
        return None
    return asserted.pop(), (
        "调用方提供的去重明细数" if supplied is not None else "需求原文明示的实际去重明细数"
    )


def _json_amount(value):
    if value == value.to_integral_value():
        return int(value)
    # Preserve decimal fidelity for totals too large for a JSON float.
    approx = float(value)
    return approx if Decimal(str(approx)) == value else format(value, "f")


def apply_verified_preview(plan, request):
    total_count = _effective_count(request)
    if (
        total_count is None
        or plan.status != "ready_for_match"
        or not _TOTAL.search(request.text)
        or not _FEE.search(request.text)
    ):
        return
    count, count_source = total_count
    if _COMPLEX.search(request.text) or not any(
        s["op"] in {"total", "sum", "aggregate_append"} for s in plan.semantics.get("steps", [])
    ):
        return
    applied = [step for step in plan.semantics["steps"] if step["args"].get("historical_calculation")]
    price_facts = [
        s
        for s in applied
        if _FEE.search(s["args"]["historical_calculation"])
        and _amounts(s["args"]["historical_calculation"])
        and "去重" in s["args"]["historical_calculation"]
    ]
    if not price_facts and not re.search(r"去重后|去重明细|去重后的|整行去重", request.text):
        return
    if re.search(r"不(?:再|用|做|要|需要)?去重|未去重|取消去重", request.text):
        return
    prices = _request_price(request.text)
    if prices is None or ("费率" in request.text and not prices):
        return
    refs = ["input"]
    for key in ("fee_per_detail", "amount_per_detail", "每笔手续费", "手续费单价", "工本费单价"):
        if key not in request.parameters:
            continue
        try:
            amount = Decimal(str(request.parameters[key]).removesuffix("元").strip())
        except InvalidOperation:
            return
        if not amount.is_finite() or amount < 0:
            return
        prices.add(amount)
    if not prices:
        for fact in price_facts:
            prices |= _amounts(fact["args"]["historical_calculation"])
            refs.extend(fact["evidence_refs"])
    if len(prices) != 1:
        return
    unit = prices.pop()
    if unit.adjusted() > 25 or unit.as_tuple().exponent < -8:
        return
    preview = {
        "actual_n": count,
        "amount_per_detail": _json_amount(unit),
        "unit": "元",
        "fee_expr_if_n_positive": f"{unit} × n",
        "value_source": count_source,
    }
    if count:
        with localcontext() as ctx:
            ctx.prec = max(28, len(str(count)) + len(unit.as_tuple().digits))
            preview["fee_total"] = _json_amount(unit * count)
    elif re.search(
        r"(?:空集|无记录|没有记录|没有明细|无明细)(?:时)?(?:手续费|金额|合计|总额|总计)?(?:为|显示|返回|按|计)\s*(?:0|零)(?!\d)",
        request.text,
    ):
        preview["fee_total"] = 0
    else:
        null_fact = next(
            (
                s
                for s in applied
                if re.search(r"空集.{0,15}SUM.{0,8}NULL", s["args"]["historical_calculation"], re.I)
            ),
            None,
        )
        if null_fact:
            preview["fee_total"] = None
            refs.extend(null_fact["evidence_refs"])
        else:
            preview["empty_total_state"] = "待确认空集返回值"
    # Keep the provenance of the supplied count/parameter separate from any inferred narrative.
    if request.known_values.detail_count is not None or request.parameters:
        plan.evidence.append(
            {
                "id": "caller-preview-values",
                "origin": "调用方上下文",
                "source": "known_values.detail_count / parameters",
            }
        )
        refs.append("caller-preview-values")
    preview["evidence_refs"] = list(dict.fromkeys(refs))
    plan.semantics["calculation_preview"] = preview
