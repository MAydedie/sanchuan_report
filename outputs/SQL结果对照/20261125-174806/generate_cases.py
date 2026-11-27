import json, pathlib, datetime, hashlib, httpx
p = pathlib.Path(__file__).resolve().parent
for cid in __import__('sys').argv[1:] or ['03','17']:
    plan = json.loads((p/(cid+'-plan.json')).read_text(encoding='utf-8'))
    with httpx.Client(timeout=570, trust_env=False) as client:
        res = client.post('http://127.0.0.1:8791/v1/generate-sql',json={'text':plan['request']['text'],'planning_mode':'templates','tenant':'851315'})
    answer=res.json()
    stamp=datetime.datetime.now().strftime('%H%M%S%f')
    out=p/(cid+'-generation-'+stamp+'.json')
    out.write_text(json.dumps(answer,ensure_ascii=False,indent=2),encoding='utf-8')
    print(cid,res.status_code,answer.get('generationMode'),answer.get('status'),answer.get('attempts'),str(answer.get('message'))[:1450],flush=True)
    if answer.get('status')=='ready':
        sql=answer['sql'].strip()+';\n'
        target=p/(cid+'-generated.sql')
        if target.exists() and target.read_text(encoding='utf-8')!=sql:
            target=out.with_suffix('.sql')
        target.write_bytes(sql.encode('utf-8'))
        print(target.name,hashlib.sha256(target.read_bytes()).hexdigest(),flush=True)

