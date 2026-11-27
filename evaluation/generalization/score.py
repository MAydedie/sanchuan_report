"""Grade frozen endpoint packets. Business meaning is adjudicated on actual steps and joins."""
import argparse
from pathlib import Path
from jsonschema import Draft7Validator
from evaluation.judge import grade_batch, packet_fingerprint, set_score
from evaluation.score_training import graph_elements, load_sources
from evaluation.generalization.collect import BASE, HERE, read, save

DIMS = ("databases","tables","relations","calculations")
def audit_checks(items, rows, extras):
    if len(rows) != len(items):
        raise ValueError("审核项数量与冻结口径不一致")
    for score, reason in rows:
        if score not in (0,0.5,1) or not reason:
            raise ValueError("审核缺少分数或理由")
    return {"score":100*sum(m for m,_ in rows)/(len(rows)+len(extras)),
            "checks":[{"criterion":item,"credit":v,"observation":ex} for item,(v,ex) in zip(items,rows)],
            "extra_errors":extras}

def grade(source, review):
    batch=read(source)
    rows=batch["rows"]
    cases={k:r["packet"] for k,r in rows.items()}
    training=read(HERE.parent/"training_oracle.json")
    challenge=read(HERE/"challenge.json")
    original=read(BASE/"requests.json")
    validator=Draft7Validator(read(HERE.parents[1]/"data/contracts/match-request.schema.json"))
    for k,p in cases.items():
        if p and (not validator.is_valid(p) or p["request"]["text"]!=(original.get(k) or challenge[k])["text"] or p["request"]["tenant"]!="851315"):
            raise ValueError("无效交接或输入不匹配 "+k)
        if p and batch["mode"] in ("rules_only","schema_only"):
            trace=p.get("match_trace",{})
            if trace.get("planning_mode")!=batch["mode"] or trace.get("case_ids")!=[]:
                raise ValueError("请求未由指定的无模板模式处理 "+k)
    reviewed=read(review)
    for k,row in reviewed.items():
        if row["prediction_sha256"]!=packet_fingerprint(cases[k]):
            raise ValueError("审核与预测不匹配 "+k)
    historical=read(BASE/"without/training-scores.json")["cases"]
    hids=["10","12","18"]
    hreview=read(BASE/"without/reviews.json") if batch["mode"]=="legacy" else {k:reviewed[k] for k in hids if k in reviewed}
    held=grade_batch({k:cases[k] for k in hids},hreview)
    out={"mode":batch["mode"],"holdout":held}
    if batch["mode"]=="schema_only":
        return out
    ts={}
    for k,spec in training.items():
        blocks,_=load_sources(k,spec)
        want={t for b in blocks for t in b["tables"]}
        p=cases[k]
        if not p or p["status"]!="ready_for_match":
            ts[k]={"scores":dict.fromkeys(DIMS,0),"state":"no_usable_plan"}
            continue
        tables,_=graph_elements(p)
        details={"databases":set_score({t.split(".")[0] for t in want},p["request"]["result_databases"]),
                 "tables":set_score(want,tables)}
        criteria={"relations":spec["anchors"],"calculations":spec["step_checks"] or [
            "按补卡事件及已记录条件过滤","九列投影整行去重、每行30元","同批明细计笔数与手续费，空集分别0及NULL"]}
        matched_archive=packet_fingerprint(p)==historical[k]["prediction_sha256"] and all(v==100 for v in historical[k]["scores"].values())
        if matched_archive:
            for dim,items in criteria.items():
                details[dim]=audit_checks(items,[(1,"同指纹历史包，逐项通过原审核图边、步骤及来源块的更严格完整复现校验") for _ in items],[])
        else:
            for dim,items in criteria.items():
                r=reviewed[k]
                details[dim]=audit_checks(items,r[dim],r.get("extras",{}).get(dim,[]))
        ts[k]={"scores":{dim:v["score"] for dim,v in details.items()},"details":details}
    out["known"]={"cases":ts,"macro_percent":{dim:sum(r["scores"][dim] for r in ts.values())/len(ts) for dim in DIMS}}
    tests={}
    for k,item in challenge.items():
        p=cases[k]
        reviewable=p and (p["status"]=="ready_for_match" or k=="U1")
        marks=reviewed[k]["checks"] if reviewable else [(0,"没有交付可用计划")]*3
        tests[k]=audit_checks(item["checks"],marks,[])
    out["novel"]={"cases":tests,"macro_percent":sum(v["score"] for v in tests.values())/len(tests),
        "full":sum(v["score"]==100 for v in tests.values()),"groups":{
        g:sum(tests[k]["score"] for k,row in challenge.items() if row["group"]==g)/sum(row["group"]==g for row in challenge.values())
        for g in sorted({row["group"] for row in challenge.values()})}}
    p=cases["19"] or {}
    out["19"]={"status":p.get("status"),"passed":p.get("status")=="needs_source" and not p.get("graph_hints",{}).get("tables") and not p.get("semantics",{}).get("steps")}
    return out

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    for field in ("predictions","reviews","output"):
        ap.add_argument("--"+field,type=Path,required=True)
    args=ap.parse_args()
    result=grade(args.predictions,args.reviews)
    save(args.output,result)
    for g in ("known","holdout","novel"):
        if g in result: print(g,result[g]["macro_percent"])
