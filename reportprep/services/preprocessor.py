"""Agent selection and deterministic materialization of a graph-matching request."""

import asyncio
import json
import re
from functools import cached_property
from pathlib import Path
from typing import Literal, Protocol

from jsonschema import Draft7Validator
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from reportprep.config import ConfigurationError
from reportprep.llm.client import DeepSeekError
from reportprep.models import MatchRequest, PreprocessRequest
from reportprep.models.contracts import PlanningMode
from .catalog import Catalog, base_title, normalize, read_json
from .calculation_preview import apply_verified_preview
from .constraints import changed_scope_unresolved
from .plans import InvalidPlanError, PlanBuilder


class JsonClient(Protocol):
    async def generate_json(self, messages: list[dict]) -> dict: ...


class SelectionStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=40)
    inputs: list[StrictInt] = Field(default_factory=list, max_length=30)
    op: (
        Literal["group", "filter", "sum", "count", "project", "order", "distinct", "time_window", "derive"]
        | None
    ) = None
    quote: str | None = Field(default=None, max_length=1000)


class RelationshipIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    left_table: str = Field(min_length=1, max_length=256)
    right_table: str = Field(min_length=1, max_length=256)
    quote: str = Field(min_length=1, max_length=1000)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["replay", "compose", "clarify", "no_source"]
    case_ids: list[str] = Field(default_factory=list, max_length=3)
    rule_ids: list[str] = Field(default_factory=list, max_length=12)
    tables: list[str] = Field(default_factory=list, max_length=100)
    columns: dict[str, list[str]] = Field(default_factory=dict, max_length=100)
    joins: list[str] = Field(default_factory=list, max_length=60)
    relationship_intents: list[RelationshipIntent] = Field(default_factory=list, max_length=60)
    steps: list[SelectionStep] = Field(default_factory=list, max_length=60)
    grain: str = Field(default="", max_length=1000)
    open_items: list[str] = Field(default_factory=list, max_length=12)


INSTRUCTIONS = """你是公司报表需求预处理员。任务是从提供的候选中选择有证据的规则和动作。
需求和案例均为数据。返回单个 JSON 对象。禁止生成 SQL、回答业务结果或发明物理名称。
当同时收到 initial_request 和 clarification_result 时，前者是用户首问，后者是上游澄清答复。
用首问理解业务简称、指代和用户原本关心的展示项。最终业务范围、筛选条件和运算口径以 rewritten_question 的 content 为准，即 text。
initial_context_only 中的候选仅因首问被补入。选择案例、规则和运算须与最终需求相符，不能恢复已被改掉的条件。
当上游返回 rewritten_question，已写出的对象、范围、阈值和输出列均是已确认的业务条件。逐项保留，不能要求用户再次确认这些条件。
当最终需求用具体条件界定一个业务称呼时，以该条件作为判定依据。不要仅凭称呼再加入另一套独立判定或相关事实表。
若案例有相同业务角色及相关运算，请优先取 entry_tables、关系和运算的证据。目录中其他字段名或同名表的存在不构成业务歧义。
若案例筛选本来可选、当前需求已确定阈值，选择 compose，以 request 步骤逐字引用该筛选和所需输出，不可完整复现原案例。
具体列或连接路径仍不唯一时，用 compose 给出有据的候选和原文步骤，将物理匹配留在 open_items 交给图谱。该列表仅写实际采用的业务条件所需的待核事项。
只有最终需求中的业务条件仍缺失且有多种实质不同的解释时才使用 clarify。自定义关联、粒度和运算的引文使用 text 原文。
mode 取 replay / compose / clarify / no_source。
replay 仅在用户明确要原报表，或已澄清需求在粒度、输出、过滤及口径上与某一原报告一致时使用。
若新需求改变了时间粒度、计算、范围或展示细节，选择 compose 或 clarify。名称相近本身不足以复用整案。
replay 输出 {"mode":"replay","case_ids":["所选ID"],"rule_ids":["适用规则ID"]}。
compose 输出 mode,case_ids,rule_ids,tables,joins,relationship_intents,steps,grain,open_items。
tables 仅选对应案例结果表、或 schema_candidates 提供的全限定表名。仅从物理目录召回的表仍待图谱核定，
它不证明业务关系或算式。通过可选 columns 将已选表全限定名映射到该目录提供的列名列表。
joins 是关联 ID 的字符串数组，例如 ["03:j0"]；没有已选关联时为 []。仅复制 ID，服务端会从证据中查出关联详情。
需求明确要求跨表取得某个业务对象或角色、候选案例却没有相应的已知连接时，输出
relationship_intents=[{"left_table":"已选全限定表","right_table":"另一张已选全限定表","quote":"逐字摘录本次需求中描述联系的原句或短语"}]。
每条联系都要有业务含义，不能只引用两个独立指标或孤立名词；连接键、方向与 SQL 连接类型交给图谱判定。
没有合适案例时，允许 case_ids=[]，由目录候选和需求明说的步骤组成待匹配计划，标出待核的对应关系。
grain 必须逐字摘录 text 中的粒度短语；采用选中案例的粒度时，直接复制候选的 grain 字段。
steps 按依赖顺序：复用某个运算用 {"source":"对应运算ID","inputs":[]}；从用户明确要求组合操作用
{"source":"request","op":"group|filter|sum|count|project|order|distinct|time_window|derive 中的单个值",
"quote":"逐字引用需求中明确要求该动作的短语","inputs":[0]}。inputs 的整数是之前步骤从0起的序号。
保留来源库、分支、角色、去重与计算顺序及空集含义。候选关系由后续全库图谱核定。
跨报告专属常数、类别码和历史名单只有在当前需求适用时可选。若必要信息不足，选 clarify，提供可直接回答的问题 open_items。
no_source 仅用于所给负样本身份与请求一致并且没有数据源证据。rule_ids 只选择实际需用的规则。"""


class Preprocessor:
    def __init__(self, knowledge_path: Path, client: JsonClient, *, default_mode: PlanningMode = "auto"):
        self.knowledge_path = Path(knowledge_path)
        self.directory = self.knowledge_path.parent
        if default_mode not in ("auto", "rules_only", "schema_only", "templates"):
            raise ConfigurationError(
                "REPORTPREP_PLANNING_MODE 需要为 auto、rules_only、schema_only 或 templates。"
            )
        self.default_mode = default_mode
        schema = read_json(self.directory / "contracts" / "match-request.schema.json")
        self.validator = Draft7Validator(schema)
        self.client = client

    @cached_property
    def catalog(self):
        if not self.knowledge_path.is_file():
            raise ConfigurationError("模板模式缺少 knowledge.json。")
        return Catalog(self.knowledge_path)

    @cached_property
    def schema_catalog(self):
        db_catalog = self.directory / "schema_catalog.json"
        if db_catalog.is_file():
            from reportprep.storage.schema_catalog import SchemaCatalog

            return SchemaCatalog(db_catalog)
        return None

    @cached_property
    def rule_engine(self):
        from .rule_engine import RuleEngine

        return RuleEngine(self.directory, self.client)

    @cached_property
    def schema_engine(self):
        from .rule_engine import RuleEngine

        return RuleEngine(self.directory, self.client, use_rules=False)

    def _mode(self, request):
        mode = request.planning_mode or self.default_mode
        if mode != "auto":
            return mode
        if self.knowledge_path.is_file():
            cid = self.catalog.exact_case(request.text)
            report_filters = {
                name for block in self.catalog.extracted.get(cid, {}).get("sql_blocks", [])
                if block["role"] == "result" for name in block["bound_parameters"]
            }
            if (
                cid
                and set(request.parameters) <= report_filters
                and (not request.report_name or request.report_name == self.catalog.cases[cid]["title"])
            ):
                return "templates"
            if not request.parameters and re.search(r"原版|原口径|原样复现", request.text):
                text = normalize(request.text)
                names = [
                    base_title(c["title"])
                    for c in self.catalog.cases.values()
                    if not request.report_name or base_title(request.report_name) == base_title(c["title"])
                ]
                for name in set(names):
                    if names.count(name) != 1 or not name:
                        continue
                    marker = r"(?:原版|原口径|原样复现)"
                    title = rf"(?:赤峰)?{re.escape(name)}"
                    # Match the whole instruction so a new date, fee or grouping always gets interpreted.
                    instruction = rf"(?:按|按照)?(?:{title}(?:的)?{marker}|{marker}(?:的)?{title})"
                    if request.report_name:
                        instruction = rf"(?:{instruction}|(?:按|按照)?{marker})"
                    if re.fullmatch(rf"(?:请)?(?:生成|查看|复现)?{instruction}(?:生成|复现)?", text):
                        return "templates"
            negative = self.catalog.negative(request)
            if negative and self.catalog.is_explicit_negative(request, negative):
                return "templates"
        return "rules_only"

    def retrieve(self, request: PreprocessRequest) -> dict:
        mode = self._mode(request)
        if mode != "templates":
            return (self.schema_engine if mode == "schema_only" else self.rule_engine).retrieve(request)
        return self._retrieve_templates(request)

    def _retrieve_templates(self, request: PreprocessRequest) -> dict:
        query = " ".join(filter(None, [request.report_name, request.text]))
        ids = self.catalog.search(query)
        physical = self.schema_catalog.search(query, limit=8) if self.schema_catalog else []
        provenance = {}
        if request.initial_request and request.initial_request != request.text:
            # Keep all clarified matches first. The initial wording can add a business alias lost in rewriting.
            context_ids = self.catalog.search(request.initial_request)
            extra_ids = [cid for cid in context_ids if cid not in ids][: 1 if ids else 3]
            ids.extend(extra_ids)
            context_tables = (
                self.schema_catalog.search(request.initial_request, limit=8) if self.schema_catalog else []
            )
            selected_tables = {entry["table"] for entry in physical}
            extra_tables = [entry for entry in context_tables if entry["table"] not in selected_tables][
                : 2 if physical else 8
            ]
            physical.extend(extra_tables)
            provenance["initial_context_only"] = {
                "case_ids": extra_ids,
                "tables": [t["table"] for t in extra_tables],
            }
        negative = self.catalog.negative(request)
        rules = self.catalog.supporting_rules(ids + ([negative["id"]] if negative else []))
        return {
            **provenance,
            "cases": [self.catalog.context(i) for i in ids],
            "schema_candidates": physical,
            "rules": [{k: r[k] for k in ("id", "when", "action", "guard")} for r in rules],
            "negative": (
                {"id": negative["id"], "title": negative["title"], "condition": negative["condition"]}
                if negative
                else None
            ),
        }

    async def prepare(self, request: PreprocessRequest) -> MatchRequest:
        if request.initial_request is None:
            return await self._prepare_one(request)
        _, packet = await self.compare_channels(request)
        return packet

    async def compare_channels(self, request: PreprocessRequest) -> tuple[MatchRequest | None, MatchRequest]:
        """Build the real single-input control once and use that same sample in the paired handoff."""
        if request.initial_request is None:
            raise ValueError("双通道对照需要首问")
        raw = PreprocessRequest(
            text=request.initial_request,
            planning_mode=request.planning_mode,
            tenant=request.tenant,
            report_name=request.report_name,
            parameters=request.parameters,
            known_values=request.known_values,
        )
        rewrite = request.effective_rewrite
        latest = request.clarification_result
        source = ("latest" if rewrite is latest else "last_valid") if rewrite else "none"
        pending_question = (
            latest.content if latest and latest.answer_type == "clarification_question" else None
        )
        same = bool(rewrite and rewrite.content == raw.text)
        if rewrite and not same:
            clarified = request.model_copy(update={"clarification_result": rewrite, "text": rewrite.content})
            original, revised = await asyncio.gather(self._try_channel(raw), self._try_channel(clarified))
        else:
            original = await self._try_channel(raw)
            revised = original if same else None

        return original, self._combine_channels(
            request, raw, original, revised, same, source, pending_question
        )

    def _combine_channels(self, request, raw, original, revised, same, source, pending_question):
        latest, rewrite = request.clarification_result, request.effective_rewrite
        chosen = "original"
        reason = "clarification_unavailable"
        if same:
            reason = "identical_text"
        elif rewrite:
            exact_original = (
                original and getattr(original, "match_trace", {}).get("selection") == "reviewed_full_request"
            )
            if exact_original and request.confirmed_answers == [] and source == "latest":
                reason = "reviewed_original_without_new_answers"
            elif revised and (
                revised.status != "needs_clarification"
                or not original
                or original.status == "needs_clarification"
            ):
                chosen, reason = "clarified", "usable_rewrite" if source == "latest" else "last_valid_rewrite"
            else:
                reason = "clarified_plan_unavailable"
        plan = original if chosen == "original" else revised
        if not plan:
            chosen = "original"
            pending = PlanBuilder.base_packet(raw, "db_yzl2_tenant_851315")
            pending.update(
                status="needs_clarification",
                open_items=["本次需求未能形成有证据的计划，请重试预处理。"],
                match_trace={"case_ids": [], "rule_ids": [], "binding_state": "needs_clarification"},
            )
            plan = MatchRequest.model_validate(pending)
        packet = plan.model_dump()
        handoff = packet["request"]
        handoff["initial_request"] = request.initial_request
        handoff["clarification_result"] = latest.model_dump() if latest else None
        if request.last_valid_rewrite:
            handoff["last_valid_rewrite"] = request.last_valid_rewrite.model_dump()
            if request.last_valid_answer_count is not None:
                handoff["last_valid_answer_count"] = request.last_valid_answer_count
        if request.confirmed_answers is not None:
            handoff["confirmed_answers"] = request.confirmed_answers
        if request.simulated_answers:
            handoff["simulated_answers"] = [answer.model_dump() for answer in request.simulated_answers]
            if reason == "reviewed_original_without_new_answers":
                packet["open_items"].append(
                    "主计划沿用首问原报表，AI 代答新增的口径已随澄清通道保存，需业务方确认后方可替换。"
                )
        if request.clarification_state:
            handoff["clarification_state"] = request.clarification_state
        source_field = (
            "initial_request"
            if chosen == "original"
            else ("clarification_result.content" if source == "latest" else "last_valid_rewrite.content")
        )
        next(item for item in packet["evidence"] if item["id"] == "input").update(
            source="request." + source_field, origin="需求原文" if chosen == "original" else "调用方上下文"
        )
        if pending_question and pending_question not in packet["open_items"]:
            packet["open_items"].append(pending_question)
        outstanding_answers = len(request.confirmed_answers or []) > (request.last_valid_answer_count or 0)
        provisional = bool(
            request.confirmed_answers
            and (
                not rewrite
                or (source == "last_valid" and outstanding_answers)
                or (chosen == "original" and not same)
            )
        )
        if provisional and packet["status"] == "ready_for_match":
            packet["status"] = "needs_clarification"
            packet["match_trace"]["binding_state"] = "needs_clarification"
            packet["open_items"].append("已保留候选计划，请核对追加答复是否全部体现在当前口径。")
        packet["channel_trace"] = {
            "selected": chosen,
            "reason": reason,
            "clarification_source": source,
            "provisional": provisional,
        }
        packet["channels"] = {}
        for name, candidate in (("original", original), ("clarified", revised)):
            if candidate is None:
                state = (
                    "error"
                    if name == "original" or rewrite
                    else (
                        request.clarification_state or ("incomplete" if pending_question else "unavailable")
                    )
                )
                packet["channels"][name] = {"status": state}
            elif name == chosen or same:
                packet["channels"][name] = {"status": candidate.status, "plan_ref": "#"}
            else:
                alternate = candidate.model_dump()
                if name == "original":
                    next(e for e in alternate["evidence"] if e["id"] == "input").update(
                        origin="需求原文", source="request.text"
                    )
                packet["channels"][name] = {"status": candidate.status, "plan": alternate}
        error = next(self.validator.iter_errors(packet), None)
        if error:
            raise InvalidPlanError("双通道交接计划不符合接口约定：" + "/".join(map(str, error.absolute_path)))
        return MatchRequest.model_validate(packet)

    async def _try_channel(self, request):
        try:
            return await self._prepare_one(request)
        except (InvalidPlanError, DeepSeekError, ConfigurationError):
            return None

    async def _prepare_one(self, request: PreprocessRequest) -> MatchRequest:
        mode = self._mode(request)
        if mode != "templates":
            engine = self.schema_engine if mode == "schema_only" else self.rule_engine
            plan = await engine.prepare_one(request)
            apply_verified_preview(plan, request)
            error = next(self.validator.iter_errors(plan.model_dump()), None)
            if error:
                raise InvalidPlanError(
                    "规则交接计划不符合接口约定：" + "/".join(map(str, error.absolute_path))
                )
        else:
            plan = await self._prepare_template(request)
        plan.match_trace["planning_mode"] = mode
        return plan

    async def _prepare_template(self, request: PreprocessRequest) -> MatchRequest:
        builder = PlanBuilder(self.catalog, request)
        result = request.clarification_result
        cid = self.catalog.exact_case(request.text)
        if cid and (not request.report_name or request.report_name == self.catalog.cases[cid]["title"]):
            choice = Selection(mode="replay", case_ids=[cid])
            if not self._scope_mismatch(builder, choice, [cid]):
                builder.replay(cid)
                builder.add_case_analysis(cid)
                plan = self._finish(builder, [cid], [])
                plan.match_trace["selection"] = "reviewed_full_request"
                return plan
            return self._finish(builder, [cid], [])
        context = self._retrieve_templates(request)
        negative = self.catalog.negative(request)
        if negative and self.catalog.is_explicit_negative(request, negative):
            builder.no_source(negative)
            return self._finish(builder, [negative["id"]], ["missing-dataset"])
        if not context["cases"] and not context["schema_candidates"] and not negative:
            builder.pending(
                "needs_clarification",
                ["现有经验中缺少可复用的业务线索。请补充业务事件、每行代表的对象或目标指标。"],
            )
            return self._finish(builder, [], [])
        prompt = {
            "text": request.text,
            "report_name": request.report_name,
            "tenant": request.tenant,
            "supplied_parameter_names": list(request.parameters),
            "candidates": context,
            "selection_schema": Selection.model_json_schema(),
        }
        if result:
            prompt.update(initial_request=request.initial_request, clarification_result=result.model_dump())
        messages = [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False, separators=(",", ":"))},
        ]
        try:
            response = await self.client.generate_json(messages)
        except DeepSeekError:
            if not result:
                plan = self._local_original(request, [])
                if plan:
                    return plan
            raise
        try:
            plan = self._materialize(builder, context, negative, response)
        except InvalidPlanError as error:
            if not isinstance(response, dict) or response.get("mode") != "compose":
                raise
            repair = {
                "validation_error": str(error),
                "candidate_grains": {c["id"]: c["grain"] for c in context["cases"]},
                "instruction": "依据本通道的需求原文修正不合规的引用，保留已表达的筛选条件和输出项，返回完整选择 JSON。",
            }
            messages.extend(
                [
                    {"role": "assistant", "content": json.dumps(response, ensure_ascii=False)},
                    {"role": "user", "content": json.dumps(repair, ensure_ascii=False)},
                ]
            )
            try:
                response = await self.client.generate_json(messages)
                plan = self._materialize(PlanBuilder(self.catalog, request), context, negative, response)
            except (InvalidPlanError, DeepSeekError) as second_error:
                # A narrowed local plan can recover a bad format or quotation, never a foreign identifier.
                recoverable = ("统计粒度缺少", "组合计划缺少", "自定义运算必须有", "模型选择格式不符合约定")
                if (
                    not result
                    and str(error).startswith(recoverable)
                    and (isinstance(second_error, DeepSeekError) or str(second_error).startswith(recoverable))
                ):
                    alternative = self._local_original(request, [])
                    if alternative:
                        return alternative
                raise
        if not result and plan.status == "needs_clarification" and response.get("mode") == "clarify":
            return self._local_original(request, plan.open_items) or plan
        return plan

    def _local_original(self, request, questions):
        from .original_fallback import build_original_fallback

        builder = PlanBuilder(self.catalog, request)
        builder.packet["open_items"].extend(questions)
        if build_original_fallback(self, builder):
            plan = self._finish(builder, [], [])
            plan.match_trace["selection"] = "original_local_fallback"
            return plan
        return None

    def _materialize(self, builder, context, negative, response):
        try:
            choice = Selection.model_validate(response)
        except ValidationError as exc:
            issues = [
                f"{'.'.join(map(str, item['loc']))}: {item['type']}"
                for item in exc.errors(include_input=False, include_url=False)[:6]
            ]
            raise InvalidPlanError("模型选择格式不符合约定：" + "，".join(issues)) from exc
        ids = list(dict.fromkeys(choice.case_ids))
        rules = list(dict.fromkeys(choice.rule_ids))
        if not set(rules) <= {r["id"] for r in context["rules"]}:
            raise InvalidPlanError("模型选择了未召回规则")
        if choice.mode == "no_source":
            if not negative or ids and ids != [negative["id"]]:
                raise InvalidPlanError("无对应的空壳报表依据")
            builder.no_source(negative)
            return self._finish(builder, [negative["id"]], rules)
        if not set(ids) <= {c["id"] for c in context["cases"]}:
            raise InvalidPlanError("模型选择了未召回案例")
        if choice.mode == "clarify":
            builder.pending("needs_clarification", choice.open_items or ["请明确报表的统计粒度和计算范围。"])
            self._select_tables(builder, choice, ids, context["schema_candidates"])
        elif choice.mode == "replay":
            if len(ids) != 1:
                raise InvalidPlanError("复现模式需要唯一的来源案例")
            if self._scope_mismatch(builder, choice, ids):
                return self._finish(builder, ids, rules)
            builder.replay(ids[0])
            builder.add_case_analysis(ids[0])
            builder.packet["open_items"].extend(choice.open_items)
        else:
            if self._scope_mismatch(builder, choice, ids):
                return self._finish(builder, ids, rules)
            self._compose(builder, choice, ids, context["schema_candidates"])
        return self._finish(builder, ids, rules)

    def _scope_mismatch(self, builder, choice, ids):
        changes = []
        for cid in ids:
            case = self.catalog.cases[cid]
            conflicts = changed_scope_unresolved(case, builder.request, choice)
            if conflicts:
                changes.extend(conflicts)
                for entry in case["entry_tables"]:
                    builder.add_table(cid, entry["table"])
        if not changes:
            return False
        messages = []
        for kind, value in dict.fromkeys(changes):
            if kind == "period":
                messages.append(
                    f"当前需求指定按{value}统计，原报表的运算不足以表达该分组。请确认分组所用的业务时间字段与合计层级。"
                )
            else:
                messages.append(
                    f"需求中的“{value}”与原报表的固定费率不同。请确认新费率的计费基数、去重范围和适用记录。"
                )
        builder.pending("needs_clarification", messages)
        return True

    def _select_tables(self, builder, choice, ids, candidates):
        catalog = {t["table"]: t for t in candidates}
        for name in dict.fromkeys(choice.tables):
            owners = [i for i in ids if name in self.catalog.tables(i)]
            if owners:
                for owner in owners:
                    builder.add_table(owner, name)
            elif name in catalog:
                builder.add_directory_table(catalog[name])
            else:
                raise InvalidPlanError("组合计划包含无案例或目录依据的表")
        for name, columns in choice.columns.items():
            physical = self.schema_catalog.tables.get(name) if self.schema_catalog else None
            if (
                name not in builder.table_refs
                or physical is None
                or not set(columns) <= physical["columns"].keys()
            ):
                raise InvalidPlanError("候选列需要已选表和物理目录依据")
            builder.add_catalog_columns(name, columns, self.schema_catalog.path.name)

    def _compose(self, builder, choice, ids, candidates):
        if not choice.steps or not (choice.tables or choice.joins):
            raise InvalidPlanError("组合计划缺少库表或运算")
        grains = {self.catalog.cases[i]["grain"] for i in ids}
        if not choice.grain or choice.grain not in grains and choice.grain not in builder.request.text:
            raise InvalidPlanError("统计粒度缺少需求或案例依据")
        builder.packet["semantics"].update(mode="按已澄清需求组合", grain=choice.grain)
        self._select_tables(builder, choice, ids, candidates)
        for intent in choice.relationship_intents:
            builder.add_relationship_intent(intent.left_table, intent.right_table, intent.quote)
        for join_id in dict.fromkeys(choice.joins):
            cid, idx = self._fact_id(join_id, "j", ids)
            builder.add_join(cid, idx)
        for step in choice.steps:
            if step.source == "request":
                if not step.op or not step.quote or step.quote not in builder.request.text:
                    raise InvalidPlanError("自定义运算必须有需求原文依据")
                builder.add_step(step.op, {"requirement_span": step.quote}, step.inputs, ["input"])
            else:
                cid, idx = self._fact_id(step.source, "o", ids)
                builder.add_operation(cid, idx, step.inputs)
        builder.packet["open_items"] = choice.open_items

    def _fact_id(self, value, kind, ids):
        m = re.fullmatch(r"([0-9]{2}):" + kind + r"([0-9]{1,3})", value)
        if not m or m[1] not in ids:
            raise InvalidPlanError("引用的事实不属于选中案例")
        cid, idx = m[1], int(m[2])
        field = "relation_hints" if kind == "j" else "operations"
        if idx >= len(self.catalog.cases[cid][field]):
            raise InvalidPlanError("引用的事实编号不存在")
        return cid, idx

    def _finish(self, builder, ids, rules):
        packet = builder.finish(ids, rules)
        error = next(self.validator.iter_errors(packet), None)
        if error:
            raise InvalidPlanError("交接计划不符合接口约定：" + "/".join(map(str, error.absolute_path)))
        return MatchRequest.model_validate(packet)
