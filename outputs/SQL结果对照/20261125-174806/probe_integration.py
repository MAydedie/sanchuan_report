import json, pathlib, httpx, gzip
from reportprep.models import MatchRequest, PreprocessRequest
from reportprep.integrations.sql_generator import encode_plan
root=pathlib.Path(__file__).parent
with httpx.Client(timeout=380,trust_env=False) as client:
    def post(endpoint,payload):
        r=client.post('http://127.0.0.1:8791/v1/'+endpoint,json=payload)
        return r.json()
    sizes={}
    for cid,params in [('03',{'balance':0.01}),('17',{'st_date':'2024-01-01','end_date':'2024-01-31'})]:
        plan=json.loads((root/(cid+'-final-plan.json')).read_text(encoding='utf8'))
        inputs={'text':plan['request']['text'],'parameters':params}
        response=post('preprocess',inputs)
        packet=MatchRequest.model_validate(response)
        wire=encode_plan(packet,PreprocessRequest(**inputs))
        plain=gzip.decompress(wire)
        size=len(plain)
        selected=packet.model_dump(mode='json',exclude={'channels','$schema'})
        selected['request']['supplied_parameters']=params
        assert json.loads(plain)==selected
        sizes[cid]={'selected_utf8_bytes':size,'wire_gzip_bytes':len(wire),'reduction_percent':round(100*(1-len(wire)/size),1),'lossless_json_roundtrip':True}
    (root/'transport.json').write_text(json.dumps(sizes,ensure_ascii=False,indent=2),encoding='utf8')
    print('transport',sizes,flush=True)
    req=json.loads((root/'17-final-plan.json').read_text(encoding='utf8'))['request']['text']
    answer=post('generate-sql',{'text':req,'planning_mode':'rules_only'})
    (root/'17-rules-only.json').write_text(json.dumps(answer,ensure_ascii=False,indent=2),encoding='utf8')
    print('rule-only',answer['status'],answer.get('message','')[:280],flush=True)

