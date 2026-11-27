"""Build plans from evidence IDs. Physical identifiers and source citations stay server-owned."""

from decimal import Decimal
from uuid import uuid4

from .catalog import read_json


class InvalidPlanError(ValueError):
    """A model selection referred to unavailable evidence or violated the contract."""


class PlanBuilder:
    def __init__(self, catalog, request):
        self.catalog = catalog
        self.request = request
        self.packet = self.base_packet(request, catalog.default_db)
        self.table_refs = {}

    @staticmethod
    def base_packet(request, default_database):
        return {
            "contract_version": "0.1",
            "request_id": str(uuid4()),
            "status": "ready_for_match",
            "request": {
                "text": request.text,
                "tenant": request.tenant,
                "default_database": default_database,
                "result_databases": [],
                "evidence_refs": ["input"],
            },
            "graph_hints": {"tables": [], "joins": []},
            "semantics": {"steps": []},
            "evidence": [{"id": "input", "origin": "需求原文", "source": "request.text"}],
            "open_items": [],
        }

    def cite(self, cid, lines, origin="SQL原文"):
        ident = f"case-{cid}-{lines[0]}-{lines[1]}"
        if not any(e["id"] == ident for e in self.packet["evidence"]):
            c = self.catalog.cases.get(cid) or self.catalog.negatives[cid]
            self.packet["evidence"].append(
                {"id": ident, "origin": origin, "source": c["source"], "lines": lines}
            )
        return ident

    def add_table(self, cid, full):
        blocks = self.catalog.cases[cid]["sql_blocks"]
        block = next((b for b in blocks if full in b["tables"] and "未用" not in b["role"]), None)
        if not block:
            raise InvalidPlanError("候选表没有结果取数依据")
        database, name = full.split(".", 1)
        if database not in self.catalog.allowed:
            raise InvalidPlanError("候选库不在当前租户范围")
        evidence = self.cite(cid, [block["start_line"], block["end_line"]])
        if full in self.table_refs:
            hint = self.table_refs[full]
            if evidence not in hint["evidence_refs"]:
                hint["evidence_refs"].append(evidence)
            return
        ref = f"table_{len(self.table_refs)+1}"
        entry = self.catalog.cases[cid]["entry_tables"]
        role = next((e["role"] for e in entry if e["table"] == full), block["role"] + "关联表")
        hint = {
            "ref": ref,
            "role": role,
            "use": block["role"],
            "selector": {"type": "X.TableAnchor", "properties": {"database": database, "table": name}},
            "column_names": [],
            "evidence_refs": [evidence],
        }
        self.table_refs[full] = hint
        self.packet["graph_hints"]["tables"].append(hint)
        if database not in self.packet["request"]["result_databases"]:
            self.packet["request"]["result_databases"].append(database)

    def add_join(self, cid, idx):
        r = self.catalog.cases[cid]["relation_hints"][idx]
        left, right = r["from"], r["to"]
        for side in (left, right):
            self.add_table(cid, side["table"])
            cols = self.table_refs[side["table"]]["column_names"]
            for field in side["column_or_key"].split("+"):
                if field not in cols:
                    cols.append(field)
        j = {
            "ref": f"{cid}_join_{idx}",
            "left_table_ref": self.table_refs[left["table"]]["ref"],
            "right_table_ref": self.table_refs[right["table"]]["ref"],
            "join_kind": r["kind"],
            "purpose": r["purpose"],
            "evidence_refs": [self.cite(cid, r["source_lines"])],
        }
        if r["kind"] in {"inner", "left", "right", "full"}:
            a, b = left["column_or_key"].split("+"), right["column_or_key"].split("+")
            if len(a) != len(b):
                raise InvalidPlanError("复合连接键的两侧数量不一致")
            j["selector"] = {
                "type": "X.JoinSpecification",
                "properties": {
                    "left_type": "D." + left["table"].split(".")[1],
                    "right_type": "D." + right["table"].split(".")[1],
                    "keys": [list(pair) for pair in zip(a, b)],
                    "scope_keys": [],
                },
            }
        else:
            j["expression_hint"] = {
                "left": left,
                "right": right,
                "operation": r["kind"],
                "detail": r["purpose"],
            }
        self.packet["graph_hints"]["joins"].append(j)

    def add_directory_table(self, entry):
        full = entry["table"]
        db, name = full.split(".", 1)
        if db not in self.catalog.allowed:
            raise InvalidPlanError("物理目录候选越出租户允许范围")
        ref = f"table_{len(self.table_refs)+1}"
        evidence = f"catalog-{ref}"
        self.packet["evidence"].append(
            {
                "id": evidence,
                "origin": "报表配置",
                "source": entry["source"],
                "section": full,
                "source_kind": "physical_table_catalog",
            }
        )
        hint = {
            "ref": ref,
            "role": entry.get("description") or "物理表候选",
            "use": "图谱待核的结果表候选",
            "selector": {"type": "X.TableAnchor", "properties": {"database": db, "table": name}},
            "column_names": [],
            "evidence_refs": [evidence],
        }
        self.table_refs[full] = hint
        self.packet["graph_hints"]["tables"].append(hint)
        if db not in self.packet["request"]["result_databases"]:
            self.packet["request"]["result_databases"].append(db)

    def add_operation(self, cid, index, inputs):
        operation = self.catalog.cases[cid]["operations"][index]
        self.add_step(
            operation["op"],
            {"detail": operation["detail"]},
            inputs,
            [self.cite(cid, operation["source_lines"])],
        )

    def add_catalog_columns(self, name, columns, source):
        table = self.table_refs[name]
        ref = f"catalog-{table['ref']}"
        if ref not in table["evidence_refs"]:
            self.packet["evidence"].append(
                {
                    "id": ref,
                    "origin": "报表配置",
                    "source": source,
                    "section": name,
                    "source_kind": "physical_table_catalog",
                }
            )
            table["evidence_refs"].append(ref)
        table["column_names"] = list(dict.fromkeys(columns))

    def add_relationship_intent(self, left, right, quote):
        if left == right or left not in self.table_refs or right not in self.table_refs:
            raise InvalidPlanError("业务关联的两端必须是两张已经选中的不同候选表")
        start = self.request.text.find(quote)
        if start < 0:
            raise InvalidPlanError("业务关联必须逐字引用本次需求")
        joins = self.packet["graph_hints"]["joins"]
        joins.append(
            {
                "ref": f"request_join_{len(joins) + 1}",
                "left_table_ref": self.table_refs[left]["ref"],
                "right_table_ref": self.table_refs[right]["ref"],
                "purpose": quote,
                "expression_hint": {
                    "binding": "awaiting_graph",
                    "origin": "request",
                    "requirement_span": quote,
                    "start_char": start,
                    "end_char": start + len(quote),
                },
                "evidence_refs": ["input"],
            }
        )

    def add_step(self, op, args, inputs, refs):
        steps = self.packet["semantics"]["steps"]
        if any(i < 0 or i >= len(steps) for i in inputs):
            raise InvalidPlanError("计划引用未生成的中间步骤")
        steps.append(
            {
                "id": f"s{len(steps)}",
                "op": op,
                "inputs": [f"s{i}" for i in inputs],
                "args": args,
                "evidence_refs": refs,
            }
        )

    def finish(self, ids, rules):
        clarification = self.request.clarification_result
        if clarification:
            handoff = self.packet["request"]
            handoff.update(
                initial_request=self.request.initial_request, clarification_result=clarification.model_dump()
            )
            original = {"id": "initial_request", "origin": "需求原文", "source": "request.initial_request"}
            upstream = {
                "id": "clarification_result",
                "origin": "调用方上下文",
                "source": "request.clarification_result.content",
            }
            active, context = (
                (upstream, original)
                if clarification.answer_type == "rewritten_question"
                else (original, upstream)
            )
            # Existing step quotes and offsets point at 'input', including in saved replay templates.
            evidence = next(item for item in self.packet["evidence"] if item["id"] == "input")
            evidence.update(origin=active["origin"], source=active["source"])
            self.packet["evidence"].append(context)
            handoff["evidence_refs"].append(context["id"])
        state = {
            "ready_for_match": "awaiting_graph",
            "needs_clarification": "needs_clarification",
            "needs_source": "needs_source",
        }[self.packet["status"]]
        self.packet["match_trace"] = {"case_ids": ids, "rule_ids": rules, "binding_state": state}
        selected = set(rules)
        applied = []
        for rule in self.catalog.data["rules"]:
            if rule["id"] not in selected:
                continue
            refs = []
            for item in rule["evidence"]:
                cid = item["case"]
                lines = item["lines"]
                case = self.catalog.cases.get(cid, {})
                grounded = any(
                    b["start_line"] <= lines[0] and lines[1] <= b["end_line"]
                    for b in case.get("sql_blocks", [])
                )
                refs.append(self.cite(cid, lines, "SQL原文" if grounded else "报表配置"))
            applied.append(
                {
                    "id": rule["id"],
                    "when": rule["when"],
                    "action": rule["action"],
                    "guard": rule["guard"],
                    "evidence_refs": refs,
                }
            )
        self.packet["semantics"]["applied_rules"] = applied
        if self.request.parameters:
            self.packet["request"]["supplied_parameters"] = self.request.parameters
        return self.packet

    def replay(self, cid):
        template = self.catalog.directory / "templates" / f"{cid}.json"
        if template.is_file():
            packet = read_json(template)
            packet.pop("$schema", None)
            packet["request_id"] = self.packet["request_id"]
            packet["request"]["text"] = self.request.text
            packet["request"]["tenant"] = self.request.tenant
            packet["evidence"].extend(self.packet["evidence"])
            packet["request"]["evidence_refs"].insert(0, "input")
            self.packet = packet
            count = self.request.known_values.detail_count
            if cid == "17" and count is not None:
                self.calculate_detail_fee(count)
        else:
            self._replay_card(cid)
        self._add_source_blocks(cid)

    def _replay_card(self, cid):
        case = self.catalog.cases[cid]
        self.packet["semantics"].update(
            grain=case["grain"],
            mode="复现当前报表口径",
            auxiliary_lookups=[{"purpose": "文档所示下拉", "table": t} for t in case["option_tables_shown"]],
        )
        for t in self.catalog.tables(cid):
            self.add_table(cid, t)
        for idx in range(len(case["relation_hints"])):
            self.add_join(cid, idx)
        for idx in range(len(case["operations"])):
            # The cards document business operations, including independent branches.
            # Preserve their ordering, without asserting a false dependency between branches.
            self.add_operation(cid, idx, [])
        self.packet["open_items"] = list(case["scope_notes"])

    def _add_source_blocks(self, cid):
        extracted = self.catalog.extracted.get(cid, {})
        dictionary = extracted.get("output_dictionary")
        if dictionary:
            self.packet["semantics"]["output_dictionary"] = {
                "fields": dictionary["fields"],
                "evidence_refs": [self.cite(cid, dictionary["lines"], "报表配置")],
            }
        blocks = extracted.get("sql_blocks", [])
        if blocks:
            self.packet["semantics"]["parsed_sql_blocks"] = [
                {
                    **{
                        k: b.get(k, [])
                        for k in (
                            "tables",
                            "operations",
                            "projections",
                            "joins",
                            "scopes",
                            "optional_conditions",
                            "bound_parameters",
                        )
                    },
                    "role": b["role"],
                    "evidence_refs": [self.cite(cid, [b["start_line"], b["end_line"]])],
                }
                for b in blocks
                if b["role"] != "unused"
            ]

    def calculate_detail_fee(self, count):
        semantics = self.packet["semantics"]
        steps = {s["id"]: s["args"] for s in semantics["steps"]}
        try:
            amount = next(
                c["literal"] for c in steps["projected"]["ordered_columns"] if c["name"] == "手续费"
            )
            metric = next(
                m for m in steps["totals"]["metrics"] if m["op"] == "sum" and m["column"] == "手续费"
            )
            on_empty = metric["on_empty"]
        except (KeyError, StopIteration) as exc:
            raise InvalidPlanError("案例缺少手续费初算需要的定额或空集合计口径") from exc
        if type(amount) not in (int, float):
            raise InvalidPlanError("案例中的手续费定额必须是数值")
        # Multiply fractional currency as a decimal, then serialize it as a JSON number.
        total = count * amount if isinstance(amount, int) else float(count * Decimal(str(amount)))
        semantics["calculation_preview"].update(
            actual_n=count,
            fee_total=total if count else on_empty,
            fee_if_n_zero=on_empty,
            fee_expr_if_n_positive=f"{amount} × n",
            value_source="调用方提供的整行去重后的明细数",
        )

    def pending(self, status, messages):
        self.packet["status"] = status
        self.packet["open_items"] = list(messages)

    def add_case_analysis(self, cid):
        extracted = self.catalog.extracted.get(cid, {})
        for field in ("reasoning_steps", "reasoning_notes"):
            if field in extracted:
                self.packet["semantics"][field] = [
                    {
                        **record,
                        "evidence_refs": [
                            self.cite(
                                cid, [record["line"], record["line"] + record["text"].count("\n")], "报表配置"
                            )
                        ],
                    }
                    for record in extracted[field]
                ]

    def no_source(self, case):
        self.pending("needs_source", [case["condition"], "请补充报表实际使用的数据集或取数接口。"])
        self.cite(case["id"], case["evidence"]["lines"], "报表配置")
