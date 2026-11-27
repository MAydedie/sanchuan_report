"""Build a partial graph handoff from literal user intent and recalled DDL labels."""

import re

from reportprep.services.constraints import period_units
from reportprep.storage.schema_catalog import terms


_CLAUSES = re.compile(r"[^。！？；;!?\n，,]+")
_LIST = re.compile(r"列出来|列出|列示|列明|拉出来|展示|显示|查询|给出|打印")
_DETAIL = re.compile(r"工单|订单|账单|票据|通知单|单据|档案|流水|发票|明细|记录")
_GROUP = re.compile(
    r"(?:按照|按|以)([^，,。；;：:\n]{1,24}?)(?:为单位(?:汇总|统计)|分组(?:汇总|统计)?|分别统计|汇总|统计)"
)
_CONFLICT = re.compile(
    r"还是|二选一|待确认|尚未确定|未定|改为|改成|调整为|不按|(?:不(?:要|用|需要)?|无需)(?:列出|查询|统计|汇总|分组|明细)"
)
_RATE = re.compile(
    r"(?:费率|手续费|单价|每(?:笔|次|张|条))[^，。；;\n]{0,12}?(?:\d|[零一二两三四五六七八九十])(?:[\d.零一二两三四五六七八九十]*)\s*(?:元|块|%|％|成)|[\d.]+\s*(?:元|块)\s*[/／每](?:笔|次|张|条)"
)
_GENERIC = {
    "信息",
    "数据",
    "报表",
    "表格",
    "情况",
    "期间",
    "日期",
    "时间",
    "明细",
    "记录",
    "汇总",
    "统计",
    "查询",
    "列表",
    "编号",
    "名称",
}


def _stated_intent(text):
    if _CONFLICT.search(text) or _RATE.search(text) or len(period_units(text)) > 1:
        return None
    groups = list(_GROUP.finditer(text))
    if groups:
        if len(groups) != 1 or re.search(r"或者?|还是|是否", groups[0][1]) or _LIST.search(groups[0][1]):
            return None
        return "group", groups[0][0], groups[0][1]
    details = []
    for match in _CLAUSES.finditer(text):
        clause = match[0]
        action = _LIST.search(clause)
        if not action:
            continue
        objects = list(_DETAIL.finditer(clause))
        if not objects:
            continue
        # An adjacent suffix such as “流水明细” describes the same detail object.
        if any(a.end() != b.start() for a, b in zip(objects, objects[1:])):
            continue
        details.append(("project", clause, clause[objects[0].start() : objects[-1].end()]))
    return details[0] if len(details) == 1 else None


def build_original_fallback(processor, builder) -> bool:
    """Populate a fresh builder only when the original requirement supports an actionable partial plan."""
    request = builder.request
    if request.clarification_result or builder.table_refs or builder.packet["semantics"]["steps"]:
        return False
    if request.parameters or processor.catalog.negative(request):
        return False
    intent = _stated_intent(request.text)
    if not intent or not processor.schema_catalog:
        return False
    query_terms = terms(request.text) - _GENERIC
    candidates = []
    for entry in processor.retrieve(request)["schema_candidates"]:
        database, name = entry["table"].split(".", 1)
        if database not in processor.catalog.allowed:
            continue
        # The normal retrieval can also rank a table by matches in its columns. For
        # fallback, require a business label on the table itself or its physical name.
        if name in request.text or query_terms & terms(entry["description"]):
            candidates.append(entry)
    if not candidates:
        return False

    op, quote, grain = intent
    for entry in candidates[:3]:
        builder.add_directory_table(entry)
    builder.packet["semantics"].update(mode="依据原始需求提供部分候选", partial=True, grain=grain)
    start = request.text.index(quote)
    builder.add_step(
        op, {"requirement_span": quote, "start_char": start, "end_char": start + len(quote)}, [], ["input"]
    )
    builder.packet["status"] = "ready_for_match"
    builder.packet["open_items"].append(
        "请图谱核对候选表及需求涉及的字段、关联和适用条件。计算口径仍须结合原文核实。"
    )
    return True
