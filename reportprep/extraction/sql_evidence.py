"""Parse copies of the section-three Magic queries. Evidence cites the source document."""

import hashlib
import re

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from .documents import Passage


DEFAULT_DATABASE = "db_yzl2_tenant_851315"
FENCED_QUERY = re.compile(
    r"^(?P<fence>`{3}|~{3})sql[ \t]*\n(?P<query>.*?)^(?P=fence)[ \t]*$", re.M | re.S | re.I
)
OPTIONAL = re.compile(r"\?\{([^,{}]+),([^{}]*)\}", re.S)
BINDING = re.compile(r"#\{([A-Za-z_]\w*)\}")


def _for_parser(raw: str) -> tuple[str, list[dict]]:
    # Include optional clauses for schema discovery, while retaining their guards.
    placeholders = BINDING.sub(lambda m: ":" + m[1], raw)
    placeholders = re.sub(r"\$\{schema:([A-Za-z_]\w*)\}", r"\1", placeholders)
    placeholders = re.sub(r"<foreach\b[^>]*>.*?</foreach>", "(?)", placeholders, flags=re.I | re.S)
    guards = [{"guard": m[1].strip(), "fragment": m[2].strip()} for m in OPTIONAL.finditer(placeholders)]
    sql = OPTIONAL.sub(lambda m: " " + m[2].strip(), placeholders)
    if re.search(r"[?#$]\{|<foreach", sql):
        raise ValueError("遇到尚未支持的 Magic 模板表达式")
    return sql, guards


def _role(label: str) -> str:
    if "未使用" in label:
        return "unused"
    if "itemsql" in label.lower():
        return "detail_aggregate"
    if "usersql" in label.lower():
        return "script_lookup"
    return "result"


def _shape(tree: exp.Expression, default_db: str) -> dict:
    tables = set()
    joins = []
    scopes = list(traverse_scope(tree))
    scope_ids = {id(scope): index for index, scope in enumerate(scopes)}
    scope_details = []
    for scope_id, scope in enumerate(scopes):
        physical = {
            alias: f"{resolved.db or default_db}.{resolved.name}"
            for alias, (_, resolved) in scope.selected_sources.items()
            if isinstance(resolved, exp.Table)
        }
        tables.update(physical.values())
        derived = {
            alias: scope_ids[id(resolved)]
            for alias, (_, resolved) in scope.selected_sources.items()
            if id(resolved) in scope_ids
        }
        where = scope.expression.args.get("where")
        group = scope.expression.args.get("group")
        scope_details.append(
            {
                "id": scope_id,
                "physical_sources": physical,
                "derived_sources": derived,
                "where": where.this.sql(dialect="mysql") if where else None,
                "group_by": [item.sql(dialect="mysql") for item in group.expressions] if group else [],
            }
        )
        if isinstance(scope.expression, exp.Select) and scope.expression.args.get("distinct"):
            # DISTINCT on the dictionary id or on extra columns can multiply report rows.
            # Literal projections do not affect the identity of a distinct row.
            expressions = [item.unalias() for item in scope.expression.selects]
            scope_details[-1]["distinct_keys"] = [
                item.sql(dialect="mysql") for item in expressions if not isinstance(item, (exp.Literal, exp.Null))
            ]
        for join in scope.expression.args.get("joins") or []:
            target = join.this.alias_or_name
            on = join.args.get("on")
            joins.append(
                {
                    "scope": scope_id,
                    "target": target or "(derived)",
                    "target_source": physical.get(target),
                    "kind": (join.side or join.kind or ("INNER" if on else "CROSS")).lower(),
                    "on": on.sql(dialect="mysql") if on else None,
                }
            )
    operations = []
    if any(u.args.get("distinct") is False for u in tree.find_all(exp.Union)):
        operations.append("union_all")
    for name, cls in (
        ("distinct", exp.Distinct),
        ("group_by", exp.Group),
        ("case", exp.Case),
        ("exists", exp.Exists),
        ("sum", exp.Sum),
        ("count", exp.Count),
        ("round", exp.Round),
        ("max", exp.Max),
        ("window", exp.Window),
    ):
        if tree.find(cls):
            operations.append(name)
    metrics = []
    for projection in tree.find_all(exp.Alias):
        expr = projection.this
        if expr.find(exp.AggFunc, exp.Case, exp.Mul, exp.Div, exp.Sub, exp.Literal):
            value = {"name": projection.alias, "expression": expr.sql(dialect="mysql")}
            if value not in metrics:
                metrics.append(value)
    return {
        "tables": sorted(tables),
        "joins": joins,
        "operations": operations,
        "projections": metrics,
        "scopes": scope_details,
    }


def read_blocks(section: Passage, default_db: str = DEFAULT_DATABASE) -> list[dict]:
    blocks = []
    previous_end = 0
    for match in FENCED_QUERY.finditer(section.text):
        raw = match["query"]
        labels = re.findall(r"^\*\*(.*?)\*\*$", section.text[previous_end : match.start()], re.M)
        label = labels[-1] if labels else ""
        line = section.line + section.text.count("\n", 0, match.start("query"))
        sql, guards = _for_parser(raw)
        tree = sqlglot.parse_one(sql, read="mysql")
        blocks.append(
            {
                "role": _role(label),
                "start_line": line,
                "end_line": line + len(raw.rstrip().splitlines()) - 1,
                "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                "bound_parameters": sorted(set(BINDING.findall(raw))),
                "optional_conditions": guards,
                **_shape(tree, default_db),
            }
        )
        previous_end = match.end()
    if not blocks:
        raise ValueError("第 3 节中没有 SQL 代码块")
    return blocks
