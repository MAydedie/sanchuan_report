"""Read-only comparison on the same local Chifeng backup used for reports 03 and 17."""
from collections import Counter
from dataclasses import dataclass
import argparse, hashlib, json, re, runpy, subprocess
from pathlib import Path
import xml.etree.ElementTree as ET
import sqlglot
from sqlglot import exp

BASE=Path(__file__).resolve().parent
PROJECT=BASE.parents[2]
WORKSPACE=PROJECT.parents[1]
DOCS=WORKSPACE/'许哥需求澄清/sanchuan_demo_re/sanchuan_demo_re/赤峰-19报表_V1.0'
HELPER=WORKSPACE/'三川规则资料/赤峰/赤峰-19报表_V1.0/代码查看sql/17/补卡报表.py'
TENANT='db_yzl2_tenant_851315'
FENCE=re.compile(r'^(?:\x60{3}|~{3})sql[ \t]*\n(.*?)^(?:\x60{3}|~{3})[ \t]*$',re.I|re.M|re.S)
GUARD=re.compile(r"\?\{\s*(\w+)\s*!=\s*null\s*&&\s*\1\s*!=\s*''\s*,((?:#\{\w+\}|[^{}])*)\}",re.S)
TOKENS=re.compile(r"'(?:''|\\.|[^'\\])*'|\"(?:\"\"|\\.|[^\"\\])*\"|\x60(?:\x60\x60|[^\x60])*\x60|--[ \t][^\n]*|/\*[\s\S]*?\*/|(?<!:):([A-Za-z_]\w*)")
NIL='{http://www.w3.org/2001/XMLSchema-instance}nil'
IDS=[f'{i:02}' for i in range(1,20) if i not in (3,17,19)]
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def write(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    tmp.replace(p)
def sha(b):return hashlib.sha256(b).hexdigest()

@dataclass(frozen=True)
class Sample:
    sql:str
    label:str

def bindings(cid):
    p={'st_date':'2000-01-01','end_date':'2026-11-25 23:59:59'}
    if cid in ('04','10'):p={}
    if cid=='01':p.update(st_date='2026-07-01',end_date='2026-07-01 23:59:59')
    if cid in ('08','16'):p.update(st_date='2026-06-01',end_date='2026-06-01 23:59:59')
    if cid=='15':
        p.update(st_date='2017-08-20',end_date='2017-08-20 23:59:59',
            hh=Sample("SELECT client_no FROM tb_card_record WHERE created_date BETWEEN '2017-08-20' AND '2017-08-20 23:59:59' AND client_no IS NOT NULL ORDER BY created_date DESC,client_no LIMIT 1",'本机所选卡表流水户号'))
    if cid=='18':p['client_no']=Sample('SELECT client_no FROM tb_fee_info WHERE client_no IS NOT NULL ORDER BY fee_date DESC,fee_id LIMIT 1','本机所选账单户号')
    if cid=='04':p={'clientNo':Sample('SELECT client_no FROM tb_cpd_copy_data WHERE client_no IS NOT NULL ORDER BY (copy_mark=4) DESC,client_no LIMIT 1','本机所选抄表户号'),'availableBalance':0}
    return p

def value(v):
    if isinstance(v,Sample):return '('+v.sql+')'
    if v is None:return 'NULL'
    if type(v) in (int,float):return str(v)
    return "CONVERT(X'"+str(v).encode().hex()+"' USING utf8mb4)"

def reference(cid):
    path,=DOCS.glob(cid+'_*.md')
    text=path.read_text(encoding='utf-8-sig')
    section=re.search(r'^## 3\.[^\n]*\n(.*?)(?=^## |\Z)',text,re.M|re.S)
    return path,FENCE.findall(section[1]) if section else []

def render_magic(raw,params):
    sql=GUARD.sub(lambda m:' '+m[2] if params.get(m[1]) is not None and params[m[1]]!='' else '',raw)
    sql=re.sub(r'#\{(\w+)\}',r':\1',sql).strip().rstrip(';')
    if any(s in sql for s in ['?{','#{','$'+'{','<foreach']):raise ValueError('存在未处理动态模板')
    return sql

def statement(sql,params):
    names=[]
    def bind(m):
        if not m[1]:return m[0]
        names.append(m[1]);return '?'
    actual=TOKENS.sub(bind,sql);missing=set(names)-params.keys()
    if missing:raise ValueError('未绑定参数 '+'、'.join(sorted(missing)))
    variables=['SET @q_'+n+' = '+value(params[n]) for n in sorted(set(names))]
    using=' USING '+', '.join('@q_'+n for n in names) if names else ''
    return [*variables,'SET @report_sql = '+value(actual),'PREPARE report_stmt FROM @report_sql','EXECUTE report_stmt'+using,'DEALLOCATE PREPARE report_stmt']

def start(mode):
    sql=['SET NAMES utf8mb4','USE \x60'+TENANT+'\x60']
    if mode=='legacy_group':sql.append("SET SESSION sql_mode = REPLACE(@@session.sql_mode,'ONLY_FULL_GROUP_BY','')")
    return sql+['SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ','START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY']

class MysqlError(RuntimeError):
    def __init__(self,stderr):
        m=re.search(r'ERROR (\d+) \(([^)]+)\)(?: at line \d+)?:\s*(.*)',stderr)
        self.number=int(m[1]) if m else None
        super().__init__(('MySQL '+m[1]+'，'+m[3][:410]) if m else '客户端异常')

def execute(conn,sql):
    cmd,env=conn;assert '--protocol=PIPE' in cmd and '--host=.' in cmd and any(x.startswith('--socket=SC_PREVIEW_') for x in cmd)
    p=subprocess.run(cmd,env=env,input=('\n;\n'.join(sql)+'\n;\n').encode(),capture_output=True,timeout=400)
    if p.returncode:raise MysqlError(p.stderr.decode('utf8',errors='replace'))
    xml=re.sub(br'<\?xml[^?]*\?>',b'',p.stdout)
    return [[[(f.get('name'),None if f.get(NIL)=='true' else f.text or '') for f in r.findall('field')] for r in s.findall('row')] for s in ET.fromstring(b'<all>'+xml+b'</all>').findall('resultset')]

def checked(sql,candidate=False):
    parsed=sqlglot.parse(sql,read='mysql')
    if len(parsed)!=1 or not isinstance(parsed[0],exp.Query):raise ValueError('需要单条 SELECT/UNION')
    tree=parsed[0]
    if tree.find(exp.Into) or tree.find(exp.DDL) or tree.find(exp.DML):raise ValueError('结果查询含写入语句')
    if candidate and any(t.db and t.db not in [TENANT,'db_user_center'] for t in tree.find_all(exp.Table)):raise ValueError('候选 SQL 超出报表业务库')
    return tree

def count(conn,sql,params,mode):
    tree=checked(sql)
    wrapped='SELECT COUNT(*) AS row_count FROM (\n'+sql+'\n) AS report_rows'
    try:return int(execute(conn,[*start(mode),*statement(wrapped,params),'ROLLBACK'])[0][0][0][1])
    except MysqlError as e:
        if e.number!=1060:raise
    names=tree.named_selects
    if not names or '*' in names:raise ValueError('重名结果列需要单独确认')
    wrapped='WITH report_rows ('+','.join('r'+str(i) for i in range(len(names)))+') AS (\n'+sql+'\n) SELECT COUNT(*) AS row_count FROM report_rows'
    return int(execute(conn,[*start(mode),*statement(wrapped,params),'ROLLBACK'])[0][0][0][1])

def baseline(conn,cid):
    folder=BASE/cid;folder.mkdir(exist_ok=True)
    src,blocks=reference(cid)
    if not blocks:return {'case':cid,'status':'no_source','title':src.stem[3:]}
    raw=blocks[0];known=read(PROJECT/'data/extraction_evidence.json')['cases'].get(cid)
    if known:assert sha(raw.encode())==next(b['sha256'] for b in known['sql_blocks'] if b['role']=='result')
    (folder/'reference.magic.sql').write_bytes(raw.encode())
    p=bindings(cid)
    answer={'case':cid,'title':src.stem[3:],'reference':str(src),'source_sha256':sha(raw.encode()),'scope':'主查询，另依赖余额、编号服务及脚本组装通知单' if cid=='04' else '完整取数 SQL（全部页）',
        'parameters':{k:v.label if isinstance(v,Sample) else v for k,v in p.items()},'modes':{}}
    sql=render_magic(raw,p)
    for mode in ['default','legacy_group']:
        try:
            n=count(conn,sql,p,mode);answer.update(status='ok',rows=n,mode=mode)
            answer['modes'][mode]={'rows':n};break
        except (MysqlError,ValueError,subprocess.TimeoutExpired) as e:
            answer['modes'][mode]={'error':str(e)[:450]};answer['status']='reference_error'
            if not isinstance(e,MysqlError) or e.number not in [1055,1140] or mode!='default':break
    return answer

def compare_pair(conn,ref,gen,params,gen_params,mode):
    gold=checked(ref);candidate=checked(gen,True)
    results=execute(conn,[*start(mode),*statement(ref,params),"SELECT 'ref' AS _boundary",*statement(gen,gen_params),"SELECT 'gen' AS _boundary",'ROLLBACK'])
    sides=[[],[]];pos=0
    for block in results:
        if block and block[0][0][0]=='_boundary':
            assert block==[[('_boundary',('ref','gen')[pos])]];pos+=1
        else:sides[pos].extend(block)
    assert pos==2
    headers=[[k for k,_ in side[0]] if side else tree.named_selects for side,tree in zip(sides,(gold,candidate))]
    a,b=[[tuple(v for _,v in row) for row in side] for side in sides]
    h1,h2=headers;aligned=h1==h2
    if not aligned and len(set(h1))==len(h1)==len(h2) and set(h1)==set(h2):
        idx=[h2.index(n) for n in h1];b=[tuple(row[i] for i in idx) for row in b];aligned=True
    ca,cb=Counter(a),Counter(b);ordered=gold.args.get('order') is not None
    return {'reference_rows':len(a),'generated_rows':len(b),'net_rows':len(b)-len(a),'reference_only':(ca-cb).total() if aligned else None,
        'generated_only':(cb-ca).total() if aligned else None,'reference_columns':h1,'generated_columns':h2,'same_columns_and_order':h1==h2,
        'ordered_query':ordered,'same_row_order':a==b if ordered and aligned else None,'equal':h1==h2 and ca==cb and (not ordered or a==b)}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('cases',nargs='*');parser.add_argument('--retry',action='store_true');a=parser.parse_args()
    conn=runpy.run_path(str(HELPER))['local_connection']()
    for cid in a.cases or IDS:
        target=BASE/cid/'reference-result.json'
        if target.exists() and not a.retry:continue
        try:out=baseline(conn,cid)
        except Exception as e:out={'case':cid,'status':'measurement_error','message':str(e)[:390]}
        write(target,out);print(cid,out['status'],out.get('rows'),out.get('mode'),str(out.get('modes') or out.get('message',''))[:230],flush=True)
if __name__=='__main__':main()

