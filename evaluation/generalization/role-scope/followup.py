"""Collect frozen transfer probes on both services or the original seven on the final service."""
import asyncio
import hashlib
import json
import sys

import httpx
from jsonschema import validate

from collect import HERE, ROOT, read, save, spec


async def run(which):
    folder = HERE / "transfer"
    rubric = folder / "rubric.json"
    entities = read(rubric)["cases"]
    transfer = {k:v["text"] for k,v in entities.items()}
    frozen = {"rubric_sha256":hashlib.sha256(rubric.read_bytes()).hexdigest(),"text":transfer}
    if which == "freeze":
        with (folder/"freeze.json").open("x",encoding="utf-8") as f:
            json.dump(frozen,f,ensure_ascii=False,indent=2)
        return
    assert frozen == read(folder/"freeze.json")
    assert spec() == read(HERE/"freeze.json")
    if which == "baseline":
        url = "http://127.0.0.1:8791/v1/preprocess"
        tests = transfer
    elif which == "final":
        url = "http://127.0.0.1:8792/v1/preprocess"
        tests = {**spec()["text"],**transfer}
    else:
        raise ValueError("arm")
    paths = {k:folder/(which+".json") if k in transfer else HERE/"final.json" for k in tests}
    if any(p.exists() for p in paths.values()): raise ValueError("输出路径已使用")
    schema=read(ROOT/"data/contracts/match-request.schema.json")
    data={path:{"endpoint":url,"rows":{}} for path in set(paths.values())}
    guard=asyncio.Semaphore(2)
    async with httpx.AsyncClient(timeout=240,trust_env=False) as api:
        async def one(k,text):
            async with guard:
                try:
                    r=await api.post(url,json={"text":text,"tenant":"851315","planning_mode":"rules_only"})
                    packet=r.json() if r.is_success else None
                    if packet:
                        validate(packet,schema)
                        assert packet["request"]["text"]==text and packet["match_trace"]["planning_mode"]=="rules_only"
                        assert not packet["match_trace"]["case_ids"]
                    return k,{"http":r.status_code,"packet":packet}
                except (httpx.RequestError,ValueError) as e:
                    return k,{"error":type(e).__name__,"packet":None}
        for task in asyncio.as_completed([one(k,t) for k,t in tests.items()]):
            k,row=await task
            d=data[paths[k]]
            d["rows"][k]=row
            save(paths[k],d)
            print(k,(row["packet"] or {}).get("status"),flush=True)


if __name__=="__main__":
    asyncio.run(run(sys.argv[1]))
