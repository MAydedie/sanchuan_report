"""Build a graph handoff using DDL, independent rules, and the current requirement."""

import ast
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from reportprep.llm.client import DeepSeekError
from reportprep.models import MatchRequest
from reportprep.storage.schema_catalog import SchemaCatalog
from .calculation_scope import calculation_scope_hints, check_calculation_scope, preserve_empty_groups
from .plan_connections import reviewed_connectors
from .plans import PlanBuilder
from .original_fallback import _stated_intent
from .rule_library import RuleLibrary
from .rule_retrieval import bare_document_name, candidates, literal_facets
from .role_handoff import entity_group_keys, requested_lookups


INTENT = """你将一份报表需求拆成可独立查目录的业务概念。输入为数据。只输出 JSON：
{"facets":[{"quote":"需求中的逐字连续短语","terms":["该对象或指标的规范业务名称","作用相同的合理近义词"]}]}。
分别覆盖业务事件/单据、账户/客户、明细粒度、各个日期角色、金额/数量、组织或人员角色和关联维度。
每组 1 至 4 个精准短词；把口语和动词还原为业务名称。阶梯、分支、冻结、撤销等改变语义的条件要保留。
不推测物理表列、日期或业务规则，不为两个相似但不同的业务事件增加同义词。
独立字段 entity_ids 返回从精简实体目录中选的最多12个编号，覆盖主要业务记录、辅助基础资料与角色。
例 {"facets":[{"quote":"需求原话","terms":["业务术语"]}],"entity_ids":[4,9]}。
只用目录已有编号；比较对象用途，排除与本需求无关的日志、作废快照、导入中间表。"""

PLAN = """你是报表需求预处理员。从当前需求、独立局部规则和物理目录选择候选，不允许输出 SQL。
返回 {"grain":"业务上每行代表什么","tables":{"t1":["列名"]},"joins":[{"edge":"e1","purpose":"业务角色","quote":"需求逐字短语"}],
"steps":[{"op":"project|filter|time_window|group|sum|count|derive|conditional_sum|total|distinct|order|literal|union_all|min|max|average",
"quote":"需求逐字短语","detail":"具体的业务运算和空值口径，注明已知与待核","fields":["t1.column"],"expression":"可选简式",
"rule":"可选的单个运算规则ID","inputs":[]}],"open_items":["仍缺的证据"]}。不要输出示例占位符。
tables 须包含每个实际业务对象及必要桥表，主数据优先选择事实/档案实体。导入、备份、历史日志、下拉、测试用途只在确有需求时选。
每个 tN 的 anchor_candidates 是历史证实该物理表可承担的局部角色。以当前原话、事件范围和粒度核对 role 与 guard；有专用业务流水时比较普通工单或操作日志能否表达同一事件，区分主流水、维表与中间关联表。仅实际需要穿过的桥表才选。
这些角色都是可选证据。匹配且实际用于选表的角色，用可选字段 "anchors":{"t1":"该表的一个anchor id"} 声明。
paraphrase_with_catalog_support 仅提示可能同义，不直接支持历史事件码、筛选、连接或算式。不能只因出现了角色候选就把表加入计划。
字段从 DDL 绑定，保留多个不同的日期和人员角色。提供的边 eN 可能有多个相同两端的用途，选择列含义和角色都匹配的边。
role_candidates 说明某一业务流水如何取得原问点名的人或组织。查看目标库、源列、显示列和未决事项。一个流水上的申请、施工、收费、创建等角色须分别处理；已有本地角色名称或用户仅要编号时沿用当前粒度。
calculation_scope 给出用户指定的时间窗口、输出行粒度和空值规则。分清展示日期与过滤日期、计算中间明细与最后一行的含义，以及明细空值与空集合计。改变其中一项时，重新检查受影响的步骤和依据。
必要时若列表无对应边，可写 {"left":"t1.col","right":"t2.col","purpose":"选两端字段的业务理由","quote":"需求原文短语"}，
服务端标作图谱待核，绝不要编造键或用相似业务的人员替换当前角色。DDL 推断不能证明连接类型。
逐项覆盖展示维度与输出列、日期区间字段与边界、可选参数、逐行算式、分档和空值、分组键、层次小计和总计。
可复用局部运算时逐步骤指定 rule。必须同时核对业务对象、日期角色、口径、正负/空值、最终粒度及例外；不得挪用原问未指定的常数、标志、时间偏移、固定分组或历史名单。
表达式只用 tN.字段、参数 PARAM('业务名称')、四则/比较和 SUM,COUNT,WHEN,COALESCE,BETWEEN,IS_NULL,NOT_NULL,ABS,MIN,MAX,AVG 等；规则或需求没有给出的值、空值约定和筛选边界留待核。
每个引文从当前 text 逐字连续截取；inputs 是之前步骤的零起下标。只有需求或有据运算规则才可作为算式/常数依据。
正确复述已经确认的具体业务条件，物理节点交给图谱。若没有可靠候选或缺少关键业务需求，不给表或步骤，并在 open_items 指出缺什么。"""


class Facet(BaseModel):
    quote: str = Field(min_length=1, max_length=600)
    terms: list[str] = Field(min_length=1, max_length=8)


class EdgeChoice(BaseModel):
    edge: str = ""
    left: str = ""
    right: str = ""
    purpose: str = Field(min_length=1, max_length=400)
    quote: str = Field(min_length=1, max_length=600)


class Step(BaseModel):
    op: Literal[
        "project",
        "filter",
        "time_window",
        "group",
        "sum",
        "count",
        "derive",
        "conditional_sum",
        "total",
        "distinct",
        "order",
        "literal",
        "union_all",
        "min",
        "max",
        "average",
    ]
    quote: str = Field(min_length=1, max_length=1000)
    detail: str = Field(min_length=1, max_length=1200)
    fields: list[str] = Field(default_factory=list, max_length=80)
    expression: str = Field(default="", max_length=1400)
    rule: str = ""
    inputs: list[int] = Field(default_factory=list, max_length=80)


class Choice(BaseModel):
    grain: str = Field(default="", max_length=400)
    tables: dict[str, list[str]] = Field(default_factory=dict, max_length=42)
    anchors: dict[str, str] = Field(default_factory=dict, max_length=42)
    joins: list[EdgeChoice] = Field(default_factory=list, max_length=65)
    steps: list[Step] = Field(default_factory=list, max_length=80)
    open_items: list[str] = Field(default_factory=list, max_length=24)


def messages(instructions, payload):
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
    ]


def evidence(rule):
    return [
        {"id": rule["id"] + "-" + str(i), "origin": "SQL原文", "source": e["source"], "lines": e["lines"]}
        for i, e in enumerate(rule.get("evidence", []))
    ]


_NUMBERS = re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?![A-Za-z0-9_.])")
_NULL_RULE = re.compile(r"\bNULL\b|空值|为空|非空|留空|空集|缺失值", re.I)
_OPS = {
    "coalesce": {"derive", "conditional_sum"},
    "lookup": {"project"},
    "aggregate_append": {"total", "sum", "count"},
    "conditional_sum": {"conditional_sum", "sum"},
}


def grounded_detail(detail, support, fields):
    allowed = set(_NUMBERS.findall(support))
    if any(n not in allowed for n in _NUMBERS.findall(detail)):
        return False
    if _NULL_RULE.search(detail) and not _NULL_RULE.search(support):
        return False
    tokens = set(re.findall(r"\b[a-zA-Z]\w*_[a-zA-Z0-9_]+\b", detail, re.ASCII))
    supported_tokens = set(re.findall(r"[a-zA-Z][a-zA-Z0-9_]*", support))
    return tokens <= set(fields) | supported_tokens


def compatible_rule(rule, step, physical, tables):
    if step.op != rule["op"] and step.op not in _OPS.get(rule["op"], set()):
        return False
    statement = rule["detail"]
    supported = {
        name
        for t, cols in physical.items()
        if tables[t]["table"] in rule["tables"]
        for name in cols
        if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", statement, re.ASCII)
    }
    return (
        not supported
        or not step.fields
        or any(
            f.split(".")[1] in supported and tables[f.split(".")[0]]["table"] in rule["tables"]
            for f in step.fields
        )
    )


def verify_expression(expr, fields, support):
    """Validate an inert expression, including every physical reference, before handing it off."""
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        return False
    funcs = {
        "SUM",
        "COUNT",
        "WHEN",
        "COALESCE",
        "BETWEEN",
        "IS_NULL",
        "NOT_NULL",
        "ABS",
        "MIN",
        "MAX",
        "AVG",
        "PARAM",
        "ROUND",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if not isinstance(node.value, ast.Name) or node.value.id + "." + node.attr not in fields:
                return False
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in funcs or node.keywords:
                return False
            arity = {"WHEN": (3, 3), "BETWEEN": (3, 3), "COALESCE": (2, 16), "ROUND": (1, 2)}.get(
                node.func.id, (1, 1)
            )
            if not arity[0] <= len(node.args) <= arity[1]:
                return False
        elif (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
        ):
            n = node.operand.value
            if type(n) not in (int, float) or not re.search(
                r"[-−负]\s*" + re.escape(str(n)) + r"(?![\d.])", support
            ):
                return False
        elif isinstance(node, ast.Name):
            if node.id not in funcs and node.id not in {f.split(".")[0] for f in fields}:
                return False
        elif isinstance(node, ast.Constant):
            v = node.value
            if isinstance(v, bool) or v is None:
                if v is None and not _NULL_RULE.search(support):
                    return False
                if isinstance(v, bool) and not re.search(r"\b" + str(v) + r"\b", support, re.I):
                    return False
            elif isinstance(v, (int, float)):
                if str(v) not in _NUMBERS.findall(support):
                    return False
            elif not isinstance(v, str) or not v or v not in support:
                return False
            elif v.isascii() and not re.search(
                r"(?<![A-Za-z0-9_.])" + re.escape(v) + r"(?![A-Za-z0-9_.])", support
            ):
                return False
        elif not isinstance(
            node,
            (
                ast.Expression,
                ast.Load,
                ast.Compare,
                ast.BinOp,
                ast.UnaryOp,
                ast.BoolOp,
                ast.Add,
                ast.Sub,
                ast.Mult,
                ast.Div,
                ast.USub,
                ast.Eq,
                ast.NotEq,
                ast.Lt,
                ast.LtE,
                ast.Gt,
                ast.GtE,
                ast.And,
                ast.Or,
                ast.Not,
            ),
        ):
            return False
    return True


_SCOPE_KEYS = {"tenant_id", "tenant_no", "ltdno", "org_id", "company_id"}


def structural_pair(edges, a, l, b, r):
    matches = [
        e
        for e in edges.values()
        if ((e["left"], e["right"]) == (a, b) and [l, r] in e["keys"])
        or ((e["left"], e["right"]) == (b, a) and [r, l] in e["keys"])
    ]
    return max(matches, key=lambda e: (e["historical"], len(e["keys"])), default=None)


def distinct_edges(choices):
    """Prefer a locally attested complete key for the same business-role columns."""
    selected = {}
    for choice, edge in choices:
        a, b = edge["left"], edge["right"]
        core = [(x, y) for x, y in edge["keys"] if x != y or x not in _SCOPE_KEYS] or edge["keys"]
        ident = (
            tuple(sorted(tuple(sorted([(a, x), (b, y)])) for x, y in core))
            if core
            else (tuple(sorted((a, b))), choice.purpose)
        )
        rank = (edge["historical"], len(edge["keys"]), edge.get("basis") == "declared_foreign_key")
        if ident not in selected or selected[ident][0] < rank:
            selected[ident] = (rank, choice, edge)
    return [(choice, edge) for _, choice, edge in selected.values()]


class DirectoryOnly:
    """DDL control with the same tenant and access scope; no historical facts or lookup."""

    default_db = "db_yzl2_tenant_851315"
    allowed = {default_db, "db_user_center"}
    rules = {}
    guards = []

    def search(self, text, tables=(), limit=24):
        return []


class RuleEngine:
    def __init__(self, data_dir, client, use_rules=True):
        self.directory = Path(data_dir)
        self.schema = SchemaCatalog(self.directory / "schema_catalog.json")
        self.library = RuleLibrary(self.directory / "portable_rules.json") if use_rules else DirectoryOnly()
        self.mode = "rules_only" if use_rules else "schema_only"
        self.client = client
        self.entities = [n for n in sorted(self.schema.tables) if n.partition(".")[0] in self.library.allowed]
        roles = {}
        for atom in self.library.rules.values():
            if atom["kind"] == "anchor":
                for n in atom["tables"]:
                    roles.setdefault(n, set()).add(atom["role"])
        self.entity_labels = [
            (self.schema.tables[n]["description"] or n.split(".", 1)[1])
            + (" / " + "、".join(sorted(roles[n])) if n in roles else "")
            for n in self.entities
        ]

    def retrieve(self, request):
        tables, rules = candidates(self.schema, self.library, request.text, literal_facets(request.text))
        return {
            "cases": [],
            "negative": None,
            "planning_mode": self.mode,
            "schema_candidates": list(tables.values()),
            "rules": rules,
        }

    async def prepare_one(self, request):
        packet = PlanBuilder.base_packet(request, self.library.default_db)
        packet["match_trace"] = {
            "case_ids": [],
            "rule_ids": [],
            "selection": self.mode,
            "binding_state": "awaiting_graph",
            "planning_mode": self.mode,
            "diagnostics": [],
        }
        if request.parameters:
            packet["request"]["supplied_parameters"] = request.parameters
        if bare_document_name(request):
            return self._pending(
                packet,
                ["目前只有单据或报表名称，请说明需要每行列出什么、要统计哪些指标，或提供对应的数据集。"],
            )
        facets = literal_facets(request.text)
        # wkb 预填（默认关）：判据 P1 命中时以纯代码计划替代 intent+planner 两次模型调用。
        try:
            from wkb.prefill import 预填计划
        except ImportError:
            预填计划 = None
        if 预填计划 is not None:
            prefilled = 预填计划(self, request, facets)
            if prefilled is not None:
                return prefilled
        semantic_names = []
        unavailable = False
        try:
            # The compact semantic index exposes labels, not SQL, rows, or full column definitions.
            result = await self.client.generate_json(
                messages(
                    INTENT,
                    {
                        "text": request.text,
                        "entity_directory": "\n".join(
                            f"{i} {label}" for i, label in enumerate(self.entity_labels)
                        ),
                    },
                )
            )
            semantic_names = [
                self.entities[i]
                for i in (result.get("entity_ids") or [])[:12]
                if type(i) is int and 0 <= i < len(self.entities)
            ]
            found = []
            for raw in (result.get("facets") or [])[:16]:
                try:
                    facet = Facet.model_validate(raw)
                except ValidationError:
                    continue
                terms = [
                    t.strip()
                    for t in facet.terms
                    if 0 < len(t.strip()) <= 60 and not re.search(r"\b(?:db|tb)_", t, re.I)
                ]
                if facet.quote in request.text and terms:
                    found.append({"quote": facet.quote, "terms": terms})
            if found:
                facets = found
        except DeepSeekError as exc:
            unavailable = not self._record_provider(packet, "intent", exc)
        except (AttributeError, TypeError):
            packet["match_trace"]["diagnostics"].append({"stage": "intent", "kind": "invalid_structure"})
        tables, rules = candidates(self.schema, self.library, request.text, facets, semantic_names)
        if unavailable:
            return self._local_handoff(request, packet, tables, rules)
        if not tables:
            return self._pending(packet, ["请补充需要统计的业务对象及每行明细的粒度。"])
        edges = self._edges(tables, rules, request.text)
        ops = {r["id"]: r for r in rules if r["kind"] == "operation"}
        scope = calculation_scope_hints(request.text)
        context = {
            "text": request.text,
            "calculation_scope": scope,
            "tenant": request.tenant,
            "report_name": request.report_name,
            "parameters": request.parameters,
            "business_concepts": facets,
            "table_candidates": {
                tag: {
                    **row,
                    "anchor_candidates": [
                        {k: v for k, v in h.items() if k != "evidence"} for h in row["anchor_candidates"]
                    ],
                }
                for tag, row in tables.items()
            },
            "join_candidates": {
                k: {f: v for f, v in row.items() if f not in {"evidence", "rule_id"}}
                for k, row in edges.items()
            },
            "operation_rules": [
                {k: r.get(k) for k in ("id", "tables", "op", "detail", "guard", "match_terms")}
                for r in ops.values()
            ],
        }
        protocol = messages(PLAN, context)
        for attempt in range(2):
            try:
                raw = await self.client.generate_json(protocol)
                choice = Choice.model_validate(raw)
                if any(t not in tables for t in choice.tables):
                    raise ValueError("表须使用本轮提供的 tN 标识")
                return self._materialize(request, packet, tables, edges, ops, choice, scope=scope)
            except DeepSeekError as exc:
                if not self._record_provider(packet, "planner", exc):
                    break
                protocol = protocol + [
                    {"role": "user", "content": "上一次没有返回合法 JSON，请返回完整且精简的单个 JSON 对象。"}
                ]
            except (ValidationError, ValueError) as exc:
                if isinstance(exc, ValidationError):
                    trouble = ", ".join(".".join(map(str, e["loc"])) for e in exc.errors()[:6])
                    kind = "invalid_structure"
                else:
                    trouble = str(exc)[:180]
                    kind = "invalid_candidate"
                packet["match_trace"]["diagnostics"].append(
                    {"stage": "planner", "kind": kind, "detail": trouble}
                )
                if attempt == 0:
                    protocol = protocol + [
                        {"role": "user", "content": "按既有格式重新给出完整计划；检查 " + trouble}
                    ]
        return self._local_handoff(request, packet, tables, rules)

    @staticmethod
    def _record_provider(packet, stage, error):
        # DeepSeekError carries a sanitized provider message; never attach HTTP bodies or prompts.
        message = str(error)
        status = getattr(error, "provider_status", None)
        if status is None:
            matched = re.search(r"\bHTTP (\d{3})\b", message)
            status = int(matched[1]) if matched else None
        if status is not None:
            kind = "provider_http"
        elif "截断" in message:
            kind = "output_truncated"
        elif "JSON" in message or "空内容" in message:
            kind = "invalid_json"
        else:
            kind = "provider_unavailable"
        descriptions = {
            "provider_http": f"模型提供方返回 HTTP {status}",
            "output_truncated": "模型输出达到长度上限",
            "invalid_json": "模型未返回有效 JSON 对象",
            "provider_unavailable": "模型服务连接失败、超时或不可用",
        }
        packet["match_trace"]["diagnostics"].append(
            {"stage": stage, "kind": kind, "http_status": status, "detail": descriptions[kind]}
        )
        return kind == "invalid_json"

    def _local_handoff(self, request, packet, tables, rules):
        trace = packet["match_trace"]
        trace["selection"] = "local_evidence_fallback"
        trace["candidate_count"] = len(tables)
        failure = trace["diagnostics"][-1]
        provider_failed = failure["kind"] in {"provider_http", "provider_unavailable"}
        trace["degradation_reason"] = "provider_failure" if provider_failed else "model_output_failure"
        trace["retry_stage"] = "model_preprocessing"
        issue = (
            "模型服务调用失败，原问已保存。服务恢复后可重试。"
            if provider_failed
            else "模型输出未通过验证，原问已保存，可重试预处理。"
        )
        intent = _stated_intent(request.text)
        if not intent:
            return self._pending(packet, [issue, "本地无法单独验证所需的操作与粒度。"])
        op, quote, grain = intent
        grounded = {}
        for tag, t in tables.items():
            name = t["table"]
            if name.split(".", 1)[1] in request.text or (
                len(t["description"]) >= 2 and t["description"] in request.text
            ):
                grounded[tag] = []
        atom_support = {}
        for r in rules:
            if r["kind"] == "anchor" and any(m in request.text for m in r["match_terms"]):
                for tag, t in tables.items():
                    if t["table"] in r["tables"]:
                        grounded.setdefault(tag, [])
                        atom_support.setdefault(tag, []).append(r)
        if not grounded:
            return self._pending(packet, [issue, "本地候选尚无足够证据支持本次粒度。"])
        selected = dict(list(grounded.items())[:5])
        plan = Choice(
            grain=grain,
            tables=selected,
            steps=[Step(op=op, quote=quote, detail=quote)],
            open_items=[issue, "请图谱核对表的业务角色、连接键和剩余运算口径。"],
        )
        result = self._materialize(request, packet, tables, {}, {}, plan)
        cited = {}
        for item in result.graph_hints["tables"]:
            for atom in atom_support.get(item["ref"], []):
                refs = evidence(atom)
                item["evidence_refs"].extend(e["id"] for e in refs if e["id"] not in item["evidence_refs"])
                if atom["id"] not in cited:
                    result.evidence.extend(refs)
                    cited[atom["id"]] = True
        result.match_trace["rule_ids"] = list(cited)
        result.semantics["applied_rule_ids"] = list(cited)
        return result

    def _edges(self, tables, rules, text):
        from .relationship_evidence import structural_join_hints

        ids = {t["table"]: tag for tag, t in tables.items()}
        rows = []
        for r in rules:
            if r["kind"] != "relation":
                continue
            lft, rgt = r["left"], r["right"]
            if lft["table"] not in ids or rgt["table"] not in ids:
                continue
            left, right = ids[lft["table"]], ids[rgt["table"]]
            a, b = lft["column_or_key"].split("+"), rgt["column_or_key"].split("+")
            kind = r["join_kind"]
            if any(c not in self.schema.tables[lft["table"]]["columns"] for c in a) or any(
                c not in self.schema.tables[rgt["table"]]["columns"] for c in b
            ):
                continue
            keys = []
            if kind in {"inner", "left", "right", "full"} and len(a) == len(b):
                keys = list(map(list, zip(a, b)))
            rows.append(
                {
                    "left": left,
                    "right": right,
                    "keys": keys,
                    "kind": kind,
                    "operands": {"left_columns": a, "right_columns": b},
                    "match_quotes": [
                        q for q in [r.get("role_quote"), *r.get("match_terms", [])] if q and q in text
                    ],
                    "purpose": r["purpose"],
                    "guard": r["guard"],
                    "rule_id": r["id"],
                    "evidence": evidence(r),
                    "historical": True,
                }
            )
        for h in structural_join_hints(self.schema, list(ids), text, limit=55):
            if h["left_table"] not in ids or h["right_table"] not in ids:
                continue
            rows.append(
                {
                    "left": ids[h["left_table"]],
                    "right": ids[h["right_table"]],
                    "keys": h["keys"],
                    "purpose": h["purpose"],
                    "basis": h["basis"],
                    "scope_candidates": h.get("scope_candidates", []),
                    "historical": False,
                }
            )
        return {"e" + str(i): x for i, x in enumerate(rows)}

    @staticmethod
    def _pending(packet, issues):
        packet["status"] = "needs_clarification"
        packet["open_items"] = issues
        packet["match_trace"]["binding_state"] = "needs_clarification"
        return MatchRequest.model_validate(packet)

    def _materialize(self, req, packet, tables, edges, ops, choice, *, scope=None):
        if not choice.tables or not choice.grain or not choice.steps:
            return self._pending(packet, choice.open_items or ["缺少有据的表、明细粒度或可交接计算步骤。"])
        issues = list(choice.open_items)
        graph = packet["graph_hints"]
        by_id = {}
        physical = {}
        selected_tables = {tag: list(columns) for tag, columns in choice.tables.items()}
        lookups = (
            []
            if packet["match_trace"].get("degradation_reason")
            else requested_lookups(req.text, choice.tables, tables)
        )
        for lookup in lookups:
            target = lookup["target_table_ref"]
            columns = selected_tables.setdefault(target, [])
            display = lookup["display_column"]
            if display and display not in columns:
                columns.append(display)
        for tag, columns in selected_tables.items():
            entry = tables[tag]
            name = entry["table"]
            db, t = name.split(".", 1)
            physical[tag] = self.schema.tables[name]["columns"]
            if not set(columns) <= physical[tag].keys():
                issues.append(f"{name} 有列名未通过目录校验，已保留有依据的列。")
            cols = list(dict.fromkeys(c for c in columns if c in physical[tag]))
            ref = "ddl-" + tag
            item = {
                "ref": tag,
                "role": entry["description"] or t,
                "use": "业务取数候选",
                "selector": {"type": "X.TableAnchor", "properties": {"database": db, "table": t}},
                "column_names": cols,
                "evidence_refs": [ref],
            }
            by_id[tag] = item
            graph["tables"].append(item)
            packet["evidence"].append(
                {"id": ref, "origin": "报表配置", "source": "schema_catalog.json", "section": name}
            )
            if db not in packet["request"]["result_databases"]:
                packet["request"]["result_databases"].append(db)

        def field_ok(field):
            tag, _, col = field.partition(".")
            return tag in physical and col in physical[tag]

        def record(rule):
            trace = packet["match_trace"]["rule_ids"]
            if rule["id"] not in trace:
                trace.append(rule["id"])
                packet["evidence"].extend(evidence(rule))
            return [e["id"] for e in evidence(rule)]

        for tag, role_id in choice.anchors.items():
            if tag not in by_id:
                continue
            anchor = next((h for h in tables[tag].get("anchor_candidates", []) if h["id"] == role_id), None)
            if anchor is None:
                issues.append(f"{tag} 的业务角色缺乏对应证据，保留目录候选。")
                continue
            by_id[tag].update(
                role=anchor["role"],
                role_basis=anchor["basis"],
                role_guard=anchor["guard"],
                requirement_spans=anchor["request_quotes"],
            )
            by_id[tag]["evidence_refs"].extend(record(anchor))

        requested = []
        for choice_edge in choice.joins:
            if choice_edge.quote not in req.text:
                issues.append("部分关系缺少当前需求引文，待核。")
                continue
            edge = edges.get(choice_edge.edge)
            if not edge and field_ok(choice_edge.left) and field_ok(choice_edge.right):
                a, l = choice_edge.left.split(".")
                b, r = choice_edge.right.split(".")
                valid = structural_pair(edges, a, l, b, r)
                edge = valid or {
                    "left": a,
                    "right": b,
                    "keys": [],
                    "historical": False,
                    "basis": "unbound_business_intent",
                }
            if not edge or edge["left"] not in by_id or edge["right"] not in by_id:
                issues.append("部分关系未能与所选物理表对齐，待图谱查找。")
                continue
            a, b, keys = edge["left"], edge["right"], edge["keys"]
            if any(not field_ok(a + "." + x) or not field_ok(b + "." + y) for x, y in keys):
                continue
            requested.append((choice_edge, edge))
        for lookup in lookups:
            src, target = lookup["source_table_ref"], lookup["target_table_ref"]
            for col in lookup["source_columns"]:
                if col in physical[src] and col not in by_id[src]["column_names"]:
                    by_id[src]["column_names"].append(col)
            edge = next(
                (
                    e
                    for e in edges.values()
                    if e["left"] == src
                    and e["right"] == target
                    and (
                        (lookup["rule_id"] and e.get("rule_id") == lookup["rule_id"])
                        or (
                            lookup["basis"] == "declared_foreign_key"
                            and e.get("basis") == "declared_foreign_key"
                            and e["keys"] == lookup["key_pairs"]
                        )
                    )
                ),
                None,
            )
            refs = ["input", "ddl-" + src, "ddl-" + target]
            if edge and edge["historical"]:
                refs += record(self.library.rules[edge["rule_id"]])
            graph.setdefault("role_lookups", []).append(
                {**lookup, "binding_state": "awaiting_graph", "evidence_refs": refs}
            )
            issues.extend(lookup["open_items"])
            if edge and not any(e is edge for _, e in requested):
                role_choice = EdgeChoice(quote=lookup["requirement_span"], purpose=lookup["role"])
                requested.append((role_choice, {**edge, "completion": "requested_role_lookup"}))
            elif (
                not edge
                and not lookup["ambiguous_source"]
                and not any(
                    {e["left"], e["right"]} == {src, target}
                    and (lookup["role"] in c.purpose or lookup["requirement_span"] in c.purpose)
                    for c, e in requested
                )
            ):
                role_choice = EdgeChoice(quote=lookup["requirement_span"], purpose=lookup["role"])
                requested.append(
                    (
                        role_choice,
                        {
                            "left": src,
                            "right": target,
                            "keys": [],
                            "historical": False,
                            "basis": "unbound_role_lookup",
                            "source_columns": lookup["source_columns"],
                            "display_column": lookup["display_column"],
                        },
                    )
                )
        chosen_pairs = [(e["left"], e["right"]) for _, e in requested]
        if not any(s.op == "union_all" for s in choice.steps):
            for edge in reviewed_connectors(req.text, by_id, chosen_pairs, edges):
                original_span = max(edge["match_quotes"], key=len)
                supplemental = EdgeChoice(quote=original_span, purpose=edge["purpose"])
                requested.append((supplemental, {**edge, "completion": "reviewed_connector"}))
        for choice_edge, edge in distinct_edges(requested):
            a, b, keys = edge["left"], edge["right"], edge["keys"]
            refs = ["input", "ddl-" + a, "ddl-" + b]
            if edge["historical"]:
                rid = edge["rule_id"]
                refs += record(self.library.rules[rid])
            for x, y in keys:
                for tag, col in ((a, x), (b, y)):
                    if col not in by_id[tag]["column_names"]:
                        by_id[tag]["column_names"].append(col)
            hint = {
                "ref": "j" + str(len(graph["joins"])),
                "left_table_ref": a,
                "right_table_ref": b,
                "purpose": choice_edge.purpose,
                "evidence_refs": refs,
                "binding_state": "awaiting_graph",
                "expression_hint": {
                    "binding": "awaiting_graph",
                    "requirement_span": choice_edge.quote,
                    "basis": (
                        "历史局部规则"
                        if edge["historical"]
                        else "字段与业务角色推断，须核验连接方向、粒度及键"
                    ),
                    "candidate_keys": keys,
                    "structural_basis": edge.get("basis"),
                    "scope_candidates": edge.get("scope_candidates", []),
                },
            }
            if edge["historical"]:
                hint["expression_hint"]["historical_role"] = edge["purpose"]
                if edge.get("completion"):
                    hint["expression_hint"].update(
                        selection=edge["completion"],
                        historical_join_kind=edge["kind"],
                        join_kind_status="当前需求的保留方向待图谱核定",
                    )
                else:
                    hint["join_kind"] = edge["kind"]
                if edge.get("operands"):
                    hint["expression_hint"]["operands"] = edge["operands"]
                    for tag, side in ((a, "left_columns"), (b, "right_columns")):
                        for column in edge["operands"][side]:
                            if column not in by_id[tag]["column_names"]:
                                by_id[tag]["column_names"].append(column)
            if keys:
                hint["selector"] = {
                    "type": "X.JoinSpecification",
                    "properties": {
                        "left_type": "D." + tables[a]["table"].split(".")[1],
                        "right_type": "D." + tables[b]["table"].split(".")[1],
                        "keys": keys,
                        "scope_keys": [],
                        "review_status": "awaiting_graph",
                    },
                }
            elif not edge["historical"]:
                del hint["expression_hint"]["candidate_keys"]
                hint["expression_hint"]["basis"] = "需求中的业务联系，字段配对缺少结构或历史依据"
                issues.append(f"“{choice_edge.purpose}”的连接键需要图谱核定。")
                if edge.get("basis") == "unbound_role_lookup":
                    hint["expression_hint"].update(
                        source_columns=edge["source_columns"], display_column=edge["display_column"]
                    )
            graph["joins"].append(hint)

        steps = packet["semantics"]["steps"]
        accepted = {}
        deferred = {}
        scope = scope if scope is not None else calculation_scope_hints(req.text)
        if any(scope.values()):
            packet["semantics"]["requested_scope"] = scope
        scope_args = dict(text=req.text, grain=choice.grain, physical=physical, tables=tables, hints=scope)
        physical_names = {tables[t]["table"] for t in by_id}
        for idx, step in enumerate(choice.steps):
            if step.quote in req.text and any(i in deferred for i in step.inputs):
                reason = "此步依赖尚未核定的上游运算。"
                deferred[idx] = {"op": step.op, "requirement_span": step.quote, "reason": reason}
                issues.append(f"“{step.quote}”{reason}")
                continue
            if step.quote not in req.text:
                issues.append("无法定位某项运算的原文或上游步骤，已保留待核项。")
                continue
            if not all(i in accepted for i in step.inputs):
                reason = "指定的上游运算缺少可追溯的输出。"
                deferred[idx] = {"op": step.op, "requirement_span": step.quote, "reason": reason}
                issues.append(f"“{step.quote}”{reason}")
                continue
            if not all(field_ok(f) for f in step.fields):
                reason = "运算字段尚未通过所选表的目录校验。"
                deferred[idx] = {"op": step.op, "requirement_span": step.quote, "reason": reason}
                issues.append(f"“{step.quote}”{reason}")
                continue
            identity_keys = entity_group_keys(req.text, step, lookups, physical)
            if identity_keys:
                fields = list(dict.fromkeys(col for f in step.fields for col in identity_keys.get(f, (f,))))
                step = step.model_copy(
                    update={
                        "fields": fields,
                        "expression": "",
                        "rule": "",
                        "detail": (
                            "按来源记录的实体标识与其余明细键去重，名称作为展示字段。"
                            if step.op == "distinct"
                            else "按来源记录的实体标识分组，名称作为展示字段。"
                        ),
                    }
                )
            rule = ops.get(step.rule)
            if step.rule and (
                not rule
                or not set(rule["tables"]) <= physical_names
                or not compatible_rule(rule, step, physical, tables)
            ):
                issues.append(f"“{step.quote}”所引规则不适用于当前运算或字段，保留需求本身。")
                rule = None
            if rule:
                conflict = check_calculation_scope(rule, step, **scope_args)
                if conflict:
                    issues.append(f"“{step.quote}”的历史规则未采用。{conflict}")
                    rule = None
            conflict = check_calculation_scope(None, step, **scope_args)
            if conflict:
                deferred[idx] = {"op": step.op, "requirement_span": step.quote, "reason": conflict}
                issues.append(f"“{step.quote}”的计算留待核定。{conflict}")
                continue
            support = step.quote + " " + (rule["detail"] if rule else "")
            prose_ok = grounded_detail(step.detail, support, {f.split(".")[1] for f in step.fields})
            args = {
                "requirement_span": step.quote,
                "detail": step.detail if prose_ok else step.quote,
                "interpretation_status": "需求与目录支持的候选解释，待图谱核定",
                "fields": [
                    tables[tag]["table"] + "." + col for tag, col in (f.split(".") for f in step.fields)
                ],
            }
            if not prose_ok:
                issues.append(f"“{step.quote}”的候选解释出现无依据的常数、字段或空值口径，已回退到原文。")
            if identity_keys:
                args["display_labels"] = [
                    tables[tag]["table"] + "." + col for tag, col in (f.split(".") for f in identity_keys)
                ]
            if rule:
                args["rule_guard"] = rule["guard"]
                args["historical_calculation"] = rule["detail"]
            if step.expression:
                if verify_expression(step.expression, set(step.fields), support):
                    args["expression"] = step.expression
                else:
                    issues.append(f"“{step.quote}”的简式含未核验的标识或常量，已保留业务说明。")
            refs = ["input"] + list(dict.fromkeys("ddl-" + f.split(".")[0] for f in step.fields))
            if rule:
                refs += record(rule)
            for f in step.fields:
                tag, col = f.split(".")
                if col not in by_id[tag]["column_names"]:
                    by_id[tag]["column_names"].append(col)
            sid = "s" + str(len(steps))
            steps.append(
                {
                    "id": sid,
                    "op": step.op,
                    "inputs": [accepted[i] for i in step.inputs],
                    "args": args,
                    "evidence_refs": refs,
                }
            )
            accepted[idx] = sid
        if deferred:
            packet["semantics"]["pending_steps"] = list(deferred.values())
        if not steps:
            return self._pending(packet, issues or ["暂无可核实的业务步骤。"])
        packet["semantics"].update(
            mode="独立业务规则组合",
            grain=choice.grain,
            partial=bool(issues),
            applied_rule_ids=packet["match_trace"]["rule_ids"],
        )
        packet["open_items"] = list(dict.fromkeys(issues))
        return preserve_empty_groups(MatchRequest.model_validate(packet), req.text)
