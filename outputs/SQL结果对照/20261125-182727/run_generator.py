"""Measure the running default ReportPrep -> SQL generator without supplying reference SQL."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[2]
def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def write(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)

def main():
    known = read(PROJECT/'data/knowledge.json')
    inputs = {c['id']:{'text':c['request'],'tenant':'851315'} for c in known['cases']}
    inputs.update(read(PROJECT/'evaluation/requests.json'))
    inputs['19'] = {'text':'请按原版复现 CF赤峰普票', 'report_name':known['negative_cases'][0]['title'],'tenant':'851315'}
    if (ROOT/'additional-requests.json').is_file():
        inputs.update(read(ROOT/'additional-requests.json'))
    ids = sys.argv[1:] or sorted(set(inputs)-{'03','17'})
    with httpx.Client(trust_env=False,timeout=httpx.Timeout(600, connect=10)) as client:
        for cid in ids:
            folder=ROOT/cid
            folder.mkdir(exist_ok=True)
            result=folder/'response.json'
            if result.is_file():
                continue
            payload=inputs[cid]
            write(folder/'request.json',payload)
            print('START',cid,datetime.now().isoformat(timespec='seconds'),flush=True)
            start=time.monotonic()
            try:
                for attempt in range(2):
                    r=client.post('http://127.0.0.1:8791/v1/generate-sql',json=payload)
                    answer=r.json()
                    if attempt==0 and (r.status_code>=500 or '已有命令行任务运行' in str(answer.get('message',''))):
                        write(folder/'first-error.json',answer)
                        time.sleep(2)
                        continue
                    break
                meta={'http':r.status_code,'attempts':attempt+1,'elapsed_seconds':round(time.monotonic()-start,1)}
            except (httpx.HTTPError,ValueError) as exc:
                answer={'status':'transport_error','message':type(exc).__name__}
                meta={'elapsed_seconds':round(time.monotonic()-start,1)}
            if isinstance(answer.get('sql'),str) and answer.get('status')=='ready':
                data=(answer['sql'].strip().rstrip(';')+';\n').encode()
                (folder/'generated.sql').write_bytes(data)
                meta['sql_sha256']=hashlib.sha256(data).hexdigest()
            write(folder/'measurement.json',meta)
            write(result,answer)
            print('END',cid,answer.get('status'),meta, str(answer.get('message') or answer.get('detail',''))[:105],flush=True)
if __name__=='__main__':
    main()

