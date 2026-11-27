"""Freeze rubric and requests; send only the text, tenant and planning mode."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

import httpx
from jsonschema import validate

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
EVAL = ROOT / "evaluation"
ORIGINAL = EVAL / "runs/20261125-dual-final/requests.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def spec():
    orig = read(ORIGINAL)
    files = [ORIGINAL, HERE / "new.json", EVAL / "reference.json", EVAL / "score_rubric.json"]
    return {
        "sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        "text": {**{k:orig[k]["text"] for k in ("10", "12", "18")},
                 **{k:v["text"] for k,v in read(HERE / "new.json")["cases"].items()}},
        "planning_mode":"rules_only", "tenant":"851315"}


async def run(arm):
    frozen = HERE / "freeze.json"
    current = spec()
    if arm == "freeze":
        if frozen.exists(): raise ValueError("已经冻结")
        save(frozen, current)
        return
    if current != read(frozen): raise ValueError("输入或评分标准变化")
    port = 8791 if arm == "baseline" else 8792
    url = f"http://127.0.0.1:{port}/v1/preprocess"
    out = HERE / (arm + ".json")
    if out.exists(): raise ValueError("已存在该臂结果")
    slots = asyncio.Semaphore(2)
    data = {"endpoint":url,"input_sha256":hashlib.sha256(frozen.read_bytes()).hexdigest(),"rows":{}}
    schema = read(ROOT / "data/contracts/match-request.schema.json")
    async with httpx.AsyncClient(timeout=240, trust_env=False) as api:
        async def one(k,text):
            async with slots:
                try:
                    r = await api.post(url, json={"text":text,"tenant":current["tenant"],"planning_mode":current["planning_mode"]})
                    p = r.json() if r.is_success else None
                    if p:
                        validate(p, schema)
                        assert p["request"]["text"] == text and p["match_trace"]["case_ids"] == []
                        assert p["match_trace"]["planning_mode"] == current["planning_mode"]
                    return k, {"http":r.status_code,"packet":p}
                except (httpx.RequestError, ValueError) as err:
                    return k, {"error":type(err).__name__,"packet":None}
        for work in asyncio.as_completed([one(k,v) for k,v in current["text"].items()]):
            k,row=await work
            data["rows"][k]=row
            save(out,data)
            print(k,(row["packet"] or {}).get("status"),flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm",choices=["freeze","baseline","candidate"])
    asyncio.run(run(parser.parse_args().arm))
