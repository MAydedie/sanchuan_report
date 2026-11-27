"""Fetch each original SELECT directly and retain only counts, headers and a multiset digest."""
from collections import Counter
from itertools import chain
import hashlib, json, re, runpy, subprocess, sys
import xml.etree.ElementTree as ET
from audit_sql import BASE, HELPER, IDS, NIL, bindings, read, reference, render_magic, start, statement, write

def scan(conn, cid):
    record=read(BASE/cid/'reference-result.json')
    _,blocks=reference(cid);params=bindings(cid);sql=render_magic(blocks[0],params)
    batch=[*start(record['mode']),*statement(sql,params),"SELECT 'finished' AS _audit_marker",'ROLLBACK']
    args,env=conn
    assert '--protocol=PIPE' in args and '--host=.' in args and any(x.startswith('--socket=SC_PREVIEW_') for x in args)
    header=None; counts=Counter(); total_rows=0; seen_end=False
    xml=ET.XMLPullParser(events=('start','end'));xml.feed('<results>')
    with subprocess.Popen(args,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
        proc.stdin.write(('\n;\n'.join(batch)+'\n;\n').encode('utf8'));proc.stdin.close()
        active=None
        for line in chain(proc.stdout,(None,)):
            if line is None:xml.feed('</results>');xml.close()
            else:xml.feed(re.sub(br'<\?xml[^?]*\?>',b'',line))
            for event,elem in xml.read_events():
                if event=='start' and elem.tag=='resultset':active=elem
                elif event=='end' and elem.tag=='row':
                    names=[f.get('name') for f in elem]
                    vals=[None if f.get(NIL)=='true' else f.text or '' for f in elem]
                    if names==['_audit_marker']:
                        assert vals==['finished'];seen_end=True
                    else:
                        assert not seen_end
                        if header is None:header=names
                        assert header==names
                        if any(isinstance(v,str) and v.strip().rstrip('：:') in {'合计','总计'} for v in vals):total_rows+=1
                        counts[hashlib.sha256(json.dumps(vals,ensure_ascii=False,separators=(',',':')).encode()).digest()]+=1
                    active.remove(elem)
        stderr=proc.stderr.read().decode('utf8',errors='replace')
        if proc.wait():raise RuntimeError(stderr[:250])
    assert seen_end and counts.total()==record['rows']
    digest=hashlib.sha256()
    for key,n in sorted(counts.items()):digest.update(key+n.to_bytes(8,'big'))
    result={'direct_select_rows':counts.total(),'textual_total_rows':total_rows,'non_total_rows':counts.total()-total_rows,
            'distinct_raw_rows':len(counts),'column_names_if_nonempty':header,'row_multiset_sha256':digest.hexdigest()}
    write(BASE/cid/'reference-fetch.json',result)
    print(cid,result['direct_select_rows'],total_rows,flush=True)
if __name__=='__main__':
    conn=runpy.run_path(str(HELPER))['local_connection']()
    for cid in sys.argv[1:] or IDS:
        if not (BASE/cid/'reference-fetch.json').exists():scan(conn,cid)

