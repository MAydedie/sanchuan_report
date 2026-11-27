"""Send questions without labels. Preserve every response, including HTTP failures."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "runs/20261125-dual-final"

def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def save(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)

async def run(args):
    forms = read(BASE / "requests.json")
    challenges = read(HERE / "challenge.json")
    entries = {**forms, **challenges}
    if args.mode=="schema_only":
        entries = {k:forms[k] for k in ("10","12","18")}
    if args.cases:
        if len(set(args.cases)) != len(args.cases) or not set(args.cases).issubset(entries):
            raise ValueError("指定的评测案例有重复或超出该模式范围")
        entries = {key: entries[key] for key in args.cases}
    out = args.output
    if out.exists():
        raise ValueError("使用新路径，保留原始预测")
    old = read(BASE / "without/predictions.json")
    data = {"fingerprints":{f:hashlib.sha256((HERE/f).read_bytes()).hexdigest() for f in ("challenge.json","protocol.md")},
            "mode":args.mode, "endpoint":args.url, "rows":{}}
    slots = asyncio.Semaphore(args.jobs)
    stop = asyncio.Event()
    async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
        async def one(k,v):
            if args.mode=="legacy" and k in forms:
                return k, {"origin":"archived_without", "packet":old[k]}
            async with slots:
                if stop.is_set():
                    return k, {"origin":"not_sent_after_failures","packet":None}
                payload={"text":v["text"],"tenant":"851315"}
                if args.mode!="legacy":
                    payload["planning_mode"]=args.mode
                try:
                    r = await client.post(args.url + "/v1/preprocess",json=payload)
                    p = r.json() if r.status_code==200 else None
                    return k, {"origin":"live","http":r.status_code,"packet":p}
                except (httpx.RequestError, ValueError) as e:
                    return k, {"origin":"live","error":type(e).__name__,"packet":None}
        failures=0
        for task in asyncio.as_completed([one(k,v) for k,v in entries.items()]):
            k,row=await task
            data["rows"][k]=row
            save(out,data)
            p=row["packet"] or {}
            print(k,row.get("http","archive"),p.get("status","error"),flush=True)
            trace = p.get("match_trace") or {}
            failed = (
                not p
                or trace.get("degradation_reason") in {"provider_failure", "model_output_failure"}
                or any("模型没有返回" in q or "模型服务不可用" in q for q in p.get("open_items", []))
            )
            failures=failures+1 if failed else 0
            if args.stop_after_errors and failures>=args.stop_after_errors:
                stop.set()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=("legacy","templates","rules_only","schema_only"),required=True)
    parser.add_argument("--url",choices=("http://127.0.0.1:8791","http://127.0.0.1:8792"),required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--jobs",type=int,choices=range(1,9),default=3)
    parser.add_argument("--stop-after-errors",type=int,default=0)
    parser.add_argument("--cases", nargs="+", help="仅运行指定的冻结案例，不传则使用完整套题")
    asyncio.run(run(parser.parse_args()))
