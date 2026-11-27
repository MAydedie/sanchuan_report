"""wkb 报表需求理解预填（默认关）。

把 rule_engine.prepare_one 的「intent 拆词 + planner 组包」两次模型调用，
在确定性条件全部满足时替换为纯代码决策：
- 复用仓内已验证的保守意图提取 _stated_intent（冲突/费率/多周期一律 None）；
- 表候选须能被需求原文锚定（物理表名或业务描述逐字出现）；
- 合成计划走既有 Choice/Step 校验与 _materialize，字段/连接/剩余口径交图谱核对。

开关 WKB_REPORT_PREFILL 缺省 off；off 时本模块不改变任何行为。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

_SWITCH = "WKB_REPORT_PREFILL"
_RULES = Path(__file__).parent / "rules" / "报表需求理解" / "判据.json"
_CACHE: dict | None = None


def 启用() -> bool:
    """开关缺省 off；仅显式 on/1/true（不区分大小写）时启用。"""
    return os.environ.get(_SWITCH, "").strip().lower() in {"on", "1", "true"}


def 载入判据() -> dict | None:
    """读判据表；文件缺失或非法 JSON 时返回 None（一律走原路径）。"""
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = json.loads(_RULES.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return _CACHE


def 预填计划(engine, request, facets):
    """命中判据 P1 时返回纯代码合成的 MatchRequest；否则 None（走原模型路径）。"""
    if not 启用():
        return None
    spec = 载入判据()
    if spec is None:
        return None
    p1 = next((r for r in spec.get("规则", []) if r.get("id") == "P1"), None)
    if not p1 or p1.get("状态") != "启用":
        return None

    from reportprep.services.original_fallback import _stated_intent
    from reportprep.services.plans import PlanBuilder
    from reportprep.services.rule_engine import Choice, Step, evidence
    from reportprep.services.rule_retrieval import candidates

    text = request.text
    # P2 红线：intent 拆词永不单独窄化；仅在确定性提取可完整替代时整体跳过。
    intent = _stated_intent(text)
    if intent is None:
        return None

    tables, rules = candidates(engine.schema, engine.library, text, facets, [])
    if not tables:
        return None

    grounded = {}
    atom_support = {}
    for tag, t in tables.items():
        name = t["table"]
        if name.split(".", 1)[1] in text or (len(t["description"]) >= 2 and t["description"] in text):
            grounded[tag] = []
    for r in rules:
        if r["kind"] == "anchor" and any(m in text for m in r["match_terms"]):
            for tag, t in tables.items():
                if t["table"] in r["tables"]:
                    grounded.setdefault(tag, [])
                    atom_support.setdefault(tag, []).append(r)
    if not grounded:
        return None

    op, quote, grain = intent
    selected = dict(list(grounded.items())[:5])
    packet = PlanBuilder.base_packet(request, engine.library.default_db)
    packet["match_trace"] = {
        "case_ids": [],
        "rule_ids": [],
        "selection": engine.mode,
        "binding_state": "awaiting_graph",
        "planning_mode": engine.mode,
        "diagnostics": [],
    }
    if request.parameters:
        packet["request"]["supplied_parameters"] = request.parameters
    plan = Choice(
        grain=grain,
        tables=selected,
        steps=[Step(op=op, quote=quote, detail=quote)],
        open_items=[
            "wkb 预填：粒度与运算取自需求原文的确定性提取；涉及字段、连接键与剩余运算口径请图谱核对。"
        ],
    )
    result = engine._materialize(request, packet, tables, {}, {}, plan)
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
    result.match_trace["selection"] = "wkb_prefill"
    result.match_trace["candidate_count"] = len(tables)
    result.match_trace["wkb"] = {
        "prefill": True,
        "rule_id": "P1",
        "judgement_source": "wkb/rules/报表需求理解/判据.json",
    }
    return result
