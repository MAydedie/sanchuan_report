"""Submit the original one-sentence requirements and the declared evaluation dates.
Only ordinary date parameters are sent to the model. Identifying bindings stay in the database."""
from pathlib import Path
from datetime import datetime
import re, sys, time
import httpx
from audit_sql import BASE, DOCS, IDS, bindings, write, sha

def main():
    ids=sys.argv[1:] or ['01','07','09','13','10','12','18','02','04','05','06','08','11','14','15','16']
    with httpx.Client(trust_env=False,timeout=httpx.Timeout(600,connect=10)) as client:
        for cid in ids:
            folder=BASE/cid/'original-request'
            folder.mkdir(parents=True,exist_ok=True)
            if (folder/'response.json').exists():continue
            source,=DOCS.glob(cid+'_*.md')
            content=source.read_text(encoding='utf-8-sig')
            section=re.search(r'^### 1\.1[^\n]*\n([\s\S]*?)(?=^###? )',content,re.M)
            question=section[1].strip().strip('*')
            params={k:v for k,v in bindings(cid).items() if k in {'st_date','end_date'}}
            req={'text':question,'tenant':'851315'}
            if params:req['parameters']=params
            write(folder/'request.json',req)
            tick=time.monotonic()
            for attempt in range(2):
                try:
                    res=client.post('http://127.0.0.1:8791/v1/generate-sql',json=req)
                    ans=res.json();status=res.status_code
                except (httpx.HTTPError,ValueError) as e:
                    ans={'status':'transport_error','message':type(e).__name__};status=None
                if attempt==0 and (status is None or status>=500 or '已有命令行任务运行' in str(ans.get('message',''))):
                    write(folder/'first-error.json',ans);time.sleep(2)
                    continue
                break
            info={'http':status,'attempts':attempt+1,'elapsed_seconds':round(time.monotonic()-tick,1)}
            if ans.get('status')=='ready' and isinstance(ans.get('sql'),str):
                b=(ans['sql'].strip().rstrip(';')+';\n').encode();(folder/'generated.sql').write_bytes(b);info['sql_sha256']=sha(b)
            write(folder/'measurement.json',info)
            write(folder/'response.json',ans)
            print(cid,ans.get('status'),info['elapsed_seconds'],str(ans.get('message') or ans.get('detail',''))[:65],flush=True)
if __name__=='__main__':main()

