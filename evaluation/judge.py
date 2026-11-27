"""Grade saved, blinded predictions against Chifeng holdouts, without any model calls."""

import argparse
import hashlib
import json
from pathlib import Path

from jsonschema import Draft7Validator

HERE = Path(__file__).resolve().parent
DIMENSIONS = ("databases", "tables", "relations", "calculations")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def set_score(expected, predicted, optional=()):
    target, actual = set(expected), set(predicted)
    optional_hit = (set(optional) - target) & actual
    hit, extra, missing = target & actual, actual - target - optional_hit, target - actual
    numerator = 2 * len(hit)
    denominator = numerator + len(extra) + len(missing)
    return {
        "score": 100 * numerator / denominator if denominator else 100,
        "tp": sorted(hit),
        "fp": sorted(extra),
        "fn": sorted(missing),
        "neutral_optional": sorted(optional_hit),
        "exact_required_set": not extra and not missing,
        "precision": len(hit) / (len(hit) + len(extra)) if hit or extra else 0,
        "recall": len(hit) / len(target) if target else 1,
    }


def review_dimension(dimension, case_rubric, reviews):
    prefix = "R" if dimension == "relations" else "C"
    criteria = {i: row for i, row in case_rubric.items() if i.startswith(prefix)}
    if reviews is None:
        return {"score": None, "state": "awaiting_semantic_review", "required_items": list(criteria)}
    extra_rows = reviews.get("extras", {}).get(dimension, [])
    if not isinstance(extra_rows, list) or any(not isinstance(v, str) or not v.strip() for v in extra_rows):
        raise ValueError(f"{dimension}: extras 必须为附预测出处的独立错误清单")
    credits, checked = 0, {}
    for item, criterion in criteria.items():
        mark = reviews.get(item)
        if not isinstance(mark, dict):
            raise ValueError(f"{item}: 缺逐项审核")
        credit, evidence = mark.get("credit"), mark.get("evidence")
        if type(credit) not in (float, int) or credit not in (0, 0.5, 1):
            raise ValueError(f"{item}: credit 只接受 0、0.5 或 1")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError(f"{item}: 缺预测证据或漏项说明")
        checked[item] = {**criterion, "credit": credit, "evidence": evidence}
        credits += credit
    denominator = len(criteria) + len(extra_rows)
    return {
        "score": 100 * credits / denominator,
        "credit": credits,
        "required_items": len(criteria),
        "denominator": denominator,
        "extras": extra_rows,
        "items": checked,
    }


def ineligible(reason, packet=None):
    return {
        "state": "no_usable_plan",
        "reason": reason,
        "status": packet.get("status") if isinstance(packet, dict) else None,
        "scores": dict.fromkeys(DIMENSIONS, 0),
    }


def packet_fingerprint(packet):
    canonical = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def valid_handoff_source(packet):
    """Verify the selected path, including an explicit fallback to the original."""
    source = packet["request"]
    selected = packet.get("channel_trace", {}).get("selected")
    if selected == "original":
        return bool(source.get("initial_request")) and source["text"] == source["initial_request"]
    key = ("last_valid_rewrite" if packet.get("channel_trace", {}).get("clarification_source") == "last_valid"
           else "clarification_result")
    rewrite = source.get(key)
    if selected == "clarified" or rewrite:
        return bool(rewrite and rewrite.get("answer_type") == "rewritten_question"
                    and source["text"] == rewrite.get("content"))
    return selected is None


def grade_batch(packets, reviews=None, source_dir=None):
    """Inputs are keyed by case ID. A missing manual review leaves semantic metrics pending."""
    inputs = read(HERE / "requests.json")
    refs = read(HERE / "reference.json")
    rubric = read(HERE / "score_rubric.json")
    validator = Draft7Validator(read(HERE.parent / "data/contracts/match-request.schema.json"))
    if not isinstance(packets, dict) or set(packets) - inputs.keys():
        raise ValueError("预测文件应为以留验编号作为键的对象")
    if reviews is not None and (not isinstance(reviews, dict) or set(reviews) - inputs.keys()):
        raise ValueError("审核文件中有无效的案例编号")
    rows = {}
    for cid, request in inputs.items():
        ref, packet = refs[cid], packets.get(cid)
        if not isinstance(packet, dict) or not validator.is_valid(packet):
            rows[cid] = ineligible("缺预测或交接协议校验失败", packet)
            continue
        source = packet["request"]
        if (
            source.get("tenant") != request["tenant"]
            or source.get("initial_request", source["text"]) != request["text"]
        ):
            rows[cid] = ineligible("首问或租户与本案例不一致", packet)
            continue
        if packet["status"] != "ready_for_match":
            rows[cid] = ineligible("未产出可交给图谱的计划", packet)
            continue
        if not valid_handoff_source(packet):
            rows[cid] = ineligible("交接文本与所选原始、最新改写或最后有效改写通道不一致", packet)
            continue
        tables = set()
        for hint in packet["graph_hints"]["tables"]:
            if "下拉" in hint["use"] or "选项" in hint["use"]:
                continue
            selector = hint["selector"]["properties"]
            tables.add(f"{selector['database']}.{selector['table']}")
        topology = {
            "databases": set_score(ref["required_databases"], source["result_databases"]),
            "tables": set_score(ref["required_result_tables"], tables, ref["historical_result_tables"]),
        }
        case_review = (reviews or {}).get(cid)
        digest = packet_fingerprint(packet)
        if case_review is not None:
            if not isinstance(case_review, dict) or case_review.keys() - (
                rubric[cid].keys() | {"extras", "prediction_sha256"}
            ):
                raise ValueError(f"{cid}: 审核字段错误")
            if case_review.get("prediction_sha256", digest) != digest:
                raise ValueError(f"{cid}: 审核与预测指纹不一致")
        semantic = {
            name: review_dimension(name, rubric[cid], case_review) for name in ("relations", "calculations")
        }
        details = {**topology, **semantic}
        rows[cid] = {
            "state": "scored",
            "status": packet["status"],
            "prediction_sha256": digest,
            "details": details,
            "scores": {key: dim["score"] for key, dim in details.items()},
        }
    for cid, row in rows.items():
        ref = refs[cid]
        doc = ref["source_document"]
        if source_dir:
            found = list(Path(source_dir).glob(f"{cid}_*.md"))
            if len(found) != 1:
                raise ValueError(f"{cid} 号原始 Markdown 不唯一或缺失")
            doc = str(found[0].resolve())
        row.update(title=ref["title"], source_document=doc, sql_lines=ref["lines"])
    macro = {}
    for dimension in DIMENSIONS:
        values = [row["scores"][dimension] for row in rows.values()]
        macro[dimension] = sum(values) / len(values) if all(v is not None for v in values) else None
    return {
        "scheme_version": "1.0",
        "method": {
            "databases": "结果库名集合 F1，TP/FP/FN 按完整库名统计。",
            "tables": "结果表候选 F1，用带库名的物理表候选验证模糊定位；同一表的不同别名或人员角色在本项只计一次。已出现在参考 SQL、当前问题可省略的表中性。",
            "semantics": "以计划的关系、运算、带出处的字段绑定与明确的步骤依赖为据。0 缺失或矛盾，0.5 正确但部分，1 达到 rubric。仅复制首问/改写、仅标为待核的猜测不自动得分。每个未在必选项中扣过分、与原 SQL 矛盾或新增独立错误逻辑的关系/计算，使本维分母加1。参考 SQL 中合法的可选补充不扣分。",
            "comparison": "以原始盲测首问与第3节 SQL 为基准；历史表的可选作用按现有 reference.json。模拟用户后来更改口径，报告须另说明，不借此放宽参考。",
            "macro": "每个留验案例等权，未交付可用计划按四维0分计入，同时标明未完成。已出计划但无语义复核保留 null。分数只评价预处理交接，未执行生成 SQL。",
        },
        "total": len(rows),
        "usable": sum(r["state"] == "scored" for r in rows.values()),
        "macro_percent": macro,
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--reviews", type=Path, help="按编号和评分项填写 credit 与 evidence 的 JSON")
    parser.add_argument("--source-dir", type=Path, help="原始报表 Markdown 目录，按编号定位可访问的源文件")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        packets = read(args.predictions)
        reviews = read(args.reviews) if args.reviews else None
        report = grade_batch(packets, reviews, args.source_dir)
        if args.output:
            protected = {args.predictions.resolve(), *(p.resolve() for p in HERE.glob("*.json"))}
            if args.reviews:
                protected.add(args.reviews.resolve())
            if args.output.resolve() in protected:
                parser.error("输出路径不能覆盖输入或评分基准")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("case   databases   tables   relations   calculations")
    for label, scores in [(k, v["scores"]) for k, v in report["cases"].items()] + [
        ("macro", report["macro_percent"])
    ]:
        values = ["pending" if scores[d] is None else f"{scores[d]:.1f}" for d in DIMENSIONS]
        print(label, *values, sep="\t")


if __name__ == "__main__":
    main()
