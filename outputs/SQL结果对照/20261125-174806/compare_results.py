"""Re-run the two frozen SQL candidates and their independent Magic reference reports.
All authentic records stay in memory. No tables, views or other database objects are created.
Run using ReportPrep's .venv interpreter. With --case 03/17, save a separate partial report.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
from itertools import chain
import json
from pathlib import Path
import re
import runpy
import subprocess
import xml.etree.ElementTree as ET

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

LAB = Path(__file__).resolve().parent
PROJECT = LAB.parents[2]
TENANT = "db_yzl2_tenant_851315"
HELPER = PROJECT.parents[1] / "三川规则资料/赤峰/赤峰-19报表_V1.0/代码查看sql/17/补卡报表.py"
NULL_ATTRIBUTE = "{http://www.w3.org/2001/XMLSchema-instance}nil"
GUARD = re.compile(r"\?\{\s*(\w+)\s*!=\s*null\s*&&\s*\1\s*!=\s*''\s*,((?:#\{\w+\}|[^{}])*)\}")
BIND = re.compile(r"(?<!:):([A-Za-z_]\w*)")
FEES = {"03": "可用余额", "17": "手续费"}
PINNED = {"03": "f83d726528d3d5d637537637b37d28ffb96ec741a83a0df3ed48184409471453",
          "17": "02e2e65f95c813c4aebdeb5494362b1a4e44bbcac9d1a1c854291cb5770e6a5f"}

def digest(data):
    return hashlib.sha256(data).hexdigest()

@dataclass(frozen=True)
class Sample:
    sql: str

def reference(case):
    source = PROJECT / 'data' / 'sources' / (case + '.md')
    section = re.search(r'^## 3\.[^\n]*\n(.*?)(?=^## |\Z)', source.read_text(encoding='utf8'), re.M | re.S).group(1)
    blocks = re.findall(r'^\x60{3}sql[ \t]*\n(.*?)^\x60{3}', section, re.M | re.S | re.I)
    assert len(blocks) == 1
    raw = blocks[0]
    extracted = json.loads((PROJECT/'data/extraction_evidence.json').read_text(encoding='utf8'))['cases'][case]
    assert digest(raw.encode()) == next(b['sha256'] for b in extracted['sql_blocks'] if b['role']=='result')
    (LAB/(case+'-reference.magic.sql')).write_bytes(raw.encode())
    return raw

def resolve_magic(raw, params):
    def expand(match):
        value = params.get(match[1])
        return ' ' + match[2] if value is not None and value != '' else ''
    sql = GUARD.sub(expand, raw)
    sql = re.sub(r'#\{(\w+)\}', r':\1', sql)
    if '?{' in sql or '#{' in sql:
        raise ValueError('Unsupported Magic syntax')
    return sql.strip().rstrip(';')

def mysql_value(value):
    if isinstance(value, Sample):
        return '(' + value.sql + ')'
    if value is None:
        return 'NULL'
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return str(value)
    return "CONVERT(X'" + str(value).encode('utf8').hex() + "' USING utf8mb4)"

def fixtures(case):
    if case=='03':
        return {
            'tb_arc_client_info': (['client_no','customer_no','client_name','address_full','address','meter_no'],
                [('A01','C01','样本甲','完整甲区一号','甲区','M1'),('A02','C02','样本乙','完整乙区二号','乙区','M2'),
                 ('A03','MISSING','样本丙','完整丙区三号','丙区','M3')]),
            'tb_arc_customer_info': (['customer_no','balance'], [('C01',0),('C02',3)]),
            'tb_base_meter': (['meter_no','valve_position','type_no'], [('M1','ON','T1'),('M2','OFF','T2')]),
            'tb_base_meter_type': (['type_no','factory_code','deleted'], [('T1','FAC',0),('T2','FAC',1)]),
            'tb_sys_dict_value': (['id','dict_no','dict_value_actual','dict_value_display'],
                [(1,'wm_valve_position','ON','开启'),(2,'wm_valve_position','ON','开启'),
                 (3,'wm_valve_position','OFF','关闭'),(4,'other_dictionary','ON','其他字典')]),
        }
    # Two eligible events on the inclusive endpoints, identical price mappings,
    # an excluded price, an adjacent out-of-range event, a different business type
    # and an absent operator. All identifiers/addresses below are invented.
    return {
      'tb_card_record': (['client_no','card_no','created_date','created_by','remark','busi_type'], [
        ('F1','OLD-A','2024-01-01 00:00:00',1,None,3), ('F1','OLD-B','2024-01-31 23:59:59',1,'',3),
        ('F1','EARLY','2023-12-31 23:59:59',1,'early',3), ('F1','LATE','2024-02-01 00:00:00',1,'late',3),
        ('F2','LOW','2024-01-10 00:00:00',1,'excluded',3), ('F1','TYPE','2024-01-14 00:00:00',1,'type',1),
        ('F1','NO-USER','2024-01-15 00:00:00',99,'no user',3)]),
      'tb_arc_client_info': (['client_no','client_name','address','water_model'], [('F1','样本甲','甲区','W1'),('F2','样本乙','乙区','W2')]),
      'tb_arc_client_price': (['client_no','algorithm_no'], [('F1','A'),('F1','A'),('F1','B'),('F2','B')]),
      'tb_alg_fee_price': (['algorithm_no','algorithm_name'], [('A','居民水费'),('B','低保水费')]),
      'tb_sys_user': (['id','real_name'], [(1,'样本经办人')]),
    }

def fixture_query(tree, case):
    data = fixtures(case)
    used = set()
    for scope in traverse_scope(tree):
        for _, (_, source) in scope.selected_sources.items():
            if isinstance(source, exp.Table):
                name = source.name
                assert name in data, name
                used.add(name)
                source.set('this', exp.to_identifier('fixture_' + name))
                source.set('db', None)
                source.set('catalog', None)
    assert used == set(data)
    ctes = []
    for table,(cols,rows) in data.items():
        projections = []
        for row in rows:
            terms = []
            for name,value in zip(cols,row):
                literal = mysql_value(value)
                if name=='created_date':
                    literal = 'CAST(' + literal + ' AS DATETIME)'
                terms.append(literal + ' AS \x60' + name + '\x60')
            projections.append('SELECT ' + ', '.join(terms))
        ctes.append('fixture_'+table+' AS ('+' UNION ALL '.join(projections)+')')
    sql = tree.sql(dialect='mysql', comments=False)
    if sql.upper().startswith('WITH '):
        return 'WITH '+', '.join(ctes)+', '+sql[5:]
    return 'WITH '+', '.join(ctes)+' '+sql

def checked_query(sql, case, fixture):
    trees = sqlglot.parse(sql, read='mysql')
    assert len(trees)==1 and isinstance(trees[0], (exp.Select,exp.Union))
    tree=trees[0]
    assert not tree.args.get('order'), 'Add ordered comparison before using this runner for an ordered report'
    names = tree.named_selects
    assert len(set(names))==len(names)==9
    bindings = {x.name for x in tree.find_all(exp.Placeholder)}
    if fixture:
        sql = fixture_query(tree, case)
    positional = [m[1] for m in BIND.finditer(sql)]
    assert set(positional)==bindings
    return BIND.sub('?', sql), names, positional

def prepared(name, sql, bindings):
    # Server-side placeholders inherit their operand types and collations.
    # User variables in the SELECT itself have different MySQL collation rules.
    using = ' USING ' + ', '.join('@p_'+p for p in bindings) if bindings else ''
    return ['SET @report_statement = '+mysql_value(sql), 'PREPARE '+name+' FROM @report_statement',
            'EXECUTE '+name+using, 'DEALLOCATE PREPARE '+name]

def rowcounter(connection, batch, names, fee, case):
    args, env = connection
    assert '--protocol=PIPE' in args and '--host=.' in args and any(s.startswith('--socket=SC_PREVIEW_') for s in args)
    counters, totals = [Counter(), Counter()], [[], []]
    position = 0
    xml = ET.XMLPullParser(events=('start','end'))
    xml.feed('<results>')
    with subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        proc.stdin.write(batch.encode('utf8')); proc.stdin.close()
        active = None
        # Parse each resultset incrementally and discard individual XML rows.
        for line in chain(proc.stdout, (None,)):
            if line is None:
                xml.feed('</results>')
                xml.close()
            else:
                xml.feed(re.sub(br'<\?xml[^?]*\?>', b'', line))
            for event, element in xml.read_events():
                if event=='start' and element.tag=='resultset':
                    active=element
                elif event=='end' and element.tag=='row':
                    if [f.attrib['name'] for f in element] == ['_comparison_boundary']:
                        assert element[0].text == ('reference_end','candidate_end')[position]
                        position += 1
                        active.remove(element)
                        continue
                    assert [field.attrib['name'] for field in element]==names, 'Unexpected runtime column labels/order'
                    vals=[]
                    for field in element:
                        val = None if field.get(NULL_ATTRIBUTE)=='true' else (field.text or '')
                        if field.attrib['name']==fee and val is not None:
                            val = format(Decimal(val).normalize(),'f')
                        vals.append(val)
                    counters[position][tuple(vals)]+=1
                    if case=='17' and vals[0]=='合计':
                        totals[position].append({'fee':vals[5], 'detail_count':vals[7]})
                    active.remove(element)
        error = proc.stderr.read().decode('utf8',errors='replace')
        if proc.wait():
            # Display error code, never the statement or row values.
            raise RuntimeError(re.search(r'ERROR \d+(?: \([^)]+\))?',error)[0] if 'ERROR ' in error else 'Local MySQL client error')
    assert position==2
    return counters, totals

def result_digest(counter):
    h=hashlib.sha256()
    entries = []
    for row,count in counter.items():
        key=digest(json.dumps(row,ensure_ascii=False,separators=(',',':')).encode('utf8'))
        entries.append((key,count))
    for key,count in sorted(entries):
        h.update((key+':'+str(count)+'\n').encode('ascii'))
    return h.hexdigest()

def compare(connection, case, raw, generated, label, params, fixture=False, expected=None):
    ref, columns, p1 = checked_query(resolve_magic(raw,params),case,fixture)
    sql, labels, p2 = checked_query(generated,case,fixture)
    assert columns==labels
    variables = ['SET @p_'+p+' = '+mysql_value(params.get(p)) for p in sorted(set(p1+p2))]
    commands = ["SET NAMES utf8mb4","USE \x60"+TENANT+"\x60","SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ",
                "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY", *variables,
                *prepared('report_ref',ref,p1), "SELECT 'reference_end' AS _comparison_boundary",
                *prepared('report_generated',sql,p2),
                "SELECT 'candidate_end' AS _comparison_boundary", 'ROLLBACK']
    # A disabled final Magic filter may leave a '--' comment at end of the original statement.
    counters, totals = rowcounter(connection,'\n;\n'.join(commands)+'\n;\n',columns,FEES[case],case)
    baseline, candidate = counters
    a,b=(baseline-candidate).total(),(candidate-baseline).total()
    d1,d2=result_digest(baseline),result_digest(candidate)
    matched=(baseline==candidate)
    if case=='03' and expected is not None:
        assert baseline.total()==candidate.total()==expected, label
        if params.get('sbzt')=='ON':
            assert all(row[6]=='开启' for row in baseline), label
    elif expected is not None:
        count,fee=expected
        assert totals==[[{'fee':fee,'detail_count':str(count)}]]*2 and baseline.total()==count+1 and candidate.total()==count+1, label
    res = {'case':case,'scenario':label,'data':'constructed_fixture' if fixture else 'local_chifeng_backup',
           'reference_rows':baseline.total(),'generated_rows':candidate.total(),'reference_only':a,'generated_only':b,
           'distinct_reference_rows':len(baseline),'equal':matched,'column_names_and_order':columns,
           'reference_digest':d1,'generated_digest':d2,'totals':totals[0] if case=='17' else None}
    print(case,label,baseline.total(),candidate.total(),a,b,'OK' if matched else 'DIFFERENT',flush=True)
    return res

def scenarios(case):
    if case=='03':
        tb=TENANT+'.tb_arc_client_info'
        def sample(col):
            return Sample('SELECT '+col+' FROM '+tb+" WHERE "+col+" IS NOT NULL AND CAST("+col+" AS CHAR) <> '' ORDER BY client_no LIMIT 1")
        return [('全量无筛选',{},False,None),('余额小于0',{'balance':0},False,None),('余额小于0.01',{'balance':Decimal('0.01')},False,None),
                ('空字符串不启用余额筛选',{'balance':''},False,None),('指定真实户号',{'hh':sample('client_no')},False,None),
                ('户名精确匹配',{'hm':sample('client_name')},False,None),('地址精确匹配',{'address':sample('address')},False,None),
                ('按表身号',{'bsh':sample('meter_no')},False,None),('不存在的户号',{'hh':'_REPORTPREP_NO_MATCH_20261125_'},False,None),
                ('水表状态',{'sbzt':Sample("SELECT valve_position FROM "+TENANT+".tb_base_meter WHERE valve_position IS NOT NULL ORDER BY meter_no LIMIT 1")},False,None),
                ('水表厂家',{'sbcj':Sample("SELECT factory_code FROM "+TENANT+".tb_base_meter_type WHERE factory_code IS NOT NULL AND factory_code <> '' ORDER BY type_no LIMIT 1")},False,None),
                ('字典重复去重、无表具客户保留',{},True,3),
                ('状态与厂家正向匹配',{'sbzt':'ON','sbcj':'FAC'},True,1),
                ('过滤地址与展示完整地址区分',{'address':'完整甲区一号'},True,0)]
    dates={'st_date':'2024-01-01 00:00:00','end_date':'2024-01-31 23:59:59'}
    return [('真实备份全日期',{'st_date':'1900-01-01 00:00:00','end_date':'2099-12-31 23:59:59'},False,None),
            ('两端纳入、价格去重、低保排除',dates,True,(2,'60')),('指定户号地址经办人用水性质',dict(dates,hh='F1',address='甲区',czy=1,yslx='W1'),True,(2,'60')),
            ('仅排除的低保户',dict(dates,hh='F2'),True,(0,None)),
            ('单一时间点包含起止',dict(dates,end_date=dates['st_date']),True,(1,'30')),
            ('空可选筛选',dict(dates,hh='',address=None),True,(2,'60')),
            ('无匹配经办人',dict(dates,czy=88),True,(0,None))]

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--case',choices=['03','17']); ap.add_argument('--controls',action='store_true'); opts=ap.parse_args()
    helper=runpy.run_path(str(HELPER)); conn=helper['local_connection']()
    if opts.controls:
        changed = [('03','故意将余额小于改为小于等于','t2.balance < :balance','t2.balance <= :balance',{'balance':0},False),
                   ('17','故意将每笔30元改为31元','30 AS `手续费`','31 AS `手续费`',
                    {'st_date':'2024-01-01 00:00:00','end_date':'2024-01-31 23:59:59'},True)]
        checks=[]
        for cid,label,old,new,params,fixture in changed:
            data=(LAB/(cid+'-generated.sql')).read_bytes()
            assert digest(data)==PINNED[cid]
            sql=data.decode().strip().rstrip(';')
            assert sql.count(old)==1
            result=compare(conn,cid,reference(cid),sql.replace(old,new),label,params,fixture)
            assert not result['equal']
            checks.append(result)
        (LAB/'negative-controls.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf8')
        return
    summary={'as_of':datetime.now().astimezone().isoformat(timespec='seconds'),'connection':'local MySQL named pipe, REPEATABLE READ, READ ONLY',
             'method':'Compare all ordered columns in actual rows as a multiset including duplicates and NULL; decimals by numeric value. Every pair shares one consistent snapshot. No outer ORDER BY in these reports. Hashes are supplemental to exact tuple comparison.',
             'server':helper['select_rows'](conn,'SELECT VERSION() AS v;')[0]['v'],'candidates':{},'scenarios':[]}
    dest=LAB/(('comparison-'+opts.case) if opts.case else 'comparison')
    for cid in ([opts.case] if opts.case else ['03','17']):
        data=(LAB/(cid+'-generated.sql')).read_bytes()
        assert digest(data)==PINNED[cid], 'Frozen candidate hash changed'
        raw=reference(cid)
        summary['candidates'][cid]={'generated_sha256':digest(data),'source_sql_sha256':digest(raw.encode()),'text_identical':data.decode().strip()==raw.strip()}
        for label,params,fixture,expected in scenarios(cid):
            result=compare(conn,cid,raw,data.decode().strip().rstrip(';'),label,params,fixture,expected)
            summary['scenarios'].append(result)
            dest.with_suffix('.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    if not all(r['equal'] for r in summary['scenarios']): raise SystemExit(2)

if __name__=='__main__':
    main()

