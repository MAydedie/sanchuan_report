"""Collect measured responses for every case, compare delivered candidates, and publish a local audit."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import runpy
from audit_sql import BASE, DOCS, HELPER, IDS, bindings, checked, compare_pair, read, reference, render_magic, sha, write

STATUS={'ready':'已生成','needs_clarification':'需澄清','insufficient_evidence':'依据不足','error':'技术错误','transport_error':'接口异常'}
OLD=BASE.parent/'20261125-174806'

def problem(ans):
    msg=ans.get('message') or ans.get('detail')
    if not msg or msg=='请补充问题中的必要信息。':
        msg=next(iter(ans.get('questions') or (ans.get('evidence') or {}).get('unresolved') or [msg or '']), '')
    return str(msg).split('；')[0].strip()[:220]

def bound_for_sql(ans, p):
    values=dict(p)
    equivalent={'start_date':'st_date','start_time':'st_date','begin_date':'st_date','end_time':'end_date',
        'startDate':'st_date','endDate':'end_date','startTime':'st_date','endTime':'end_date'}
    for param in ans.get('parameters',[]):
        n=param['name']
        if n in values:continue
        if equivalent.get(n) in p:values[n]=p[equivalent[n]]
        elif param.get('required') is False:values[n]=None
    return values

def collect():
    conn=runpy.run_path(str(HELPER))['local_connection']()
    previous=read(OLD/'comparison.json')
    baseline={}
    dataset=read(OLD/'03-final-normal.json')['dataset']
    for cid,gold_label in [('03','全量无筛选'),('17','真实备份全日期')]:
        row=next(s for s in previous['scenarios'] if s['case']==cid and s['scenario']==gold_label)
        assert row['equal'] and row['data']=='local_chifeng_backup'
        old_response=read(OLD/(cid+'-final-normal.json'))
        assert old_response['dataset']==dataset
        assert sha((old_response['sql'].strip()+';\n').encode())==previous['candidates'][cid]['generated_sha256']
        baseline[cid]={'case':cid,'title':next(DOCS.glob(cid+'_*.md')).stem[3:],'source':'previous_verified',
            'reference_rows':row['reference_rows'],'generated_rows':row['generated_rows'],'reference_only':row['reference_only'],'generated_only':row['generated_only'],
            'equal':row['equal'],'status':'ready','reference_mode':'default','info':'上轮同一备份的实测；17 号的 1 行为合计。' if cid=='17' else '上轮同一备份全量 9 列逐值对照。'}
    for cid in IDS:
        folder=BASE/cid
        required=[folder/'original-request/request.json', folder/'original-request/response.json',folder/'original-request/measurement.json',folder/'reference-result.json',folder/'reference-fetch.json']
        if not all(f.is_file() for f in required):
            raise SystemExit('等待案例 '+cid+' 的实测证据')
        req,ans,meta,ref,direct=[read(f) for f in required]
        assert ref['rows']==direct['direct_select_rows'] and ref['status']=='ok'
        src,blocks=reference(cid)
        section=re.search(r'^### 1\.1[^\n]*\n([\s\S]*?)(?=^###? )',src.read_text(encoding='utf-8-sig'),re.M)
        assert req['text']==section[1].strip().strip('*') and sha(blocks[0].encode())==ref['source_sha256']
        status=ans.get('status','error')
        assert ans.get('dataset',dataset)==dataset
        record={'case':cid,'title':ref['title'],'source':'current_measurement','status':status,'http':meta['http'],
            'reference_rows':ref['rows'],'reference_total_label_rows':direct['textual_total_rows'],'reference_mode':ref['mode'],
            'parameters':ref['parameters'],'scope':ref['scope'],'reason':problem(ans),'generated_rows':None,'reference_only':None,'generated_only':None,'equal':None,
            'evidence':cid+'/original-request/response.json'}
        if status=='ready' and ans.get('sql'):
            p=bindings(cid);gen=ans['sql'].strip().rstrip(';')
            assert sha((gen+';\n').encode())==meta['sql_sha256']
            try:record.update(compare_pair(conn,render_magic(blocks[0],p),gen,p,bound_for_sql(ans,p),ref['mode']))
            except Exception as error:record['comparison_error']=str(error)[:400]
            if cid=='04':record['full_print_report_verified']=False
        else:assert not ans.get('sql'),cid
        if (folder/'response.json').is_file():
            alt=read(folder/'response.json'); record['additional_request']={'status':alt.get('status','error'),'reason':problem(alt),'evidence':cid+'/response.json'}
            if alt.get('status')=='ready' and alt.get('sql'):
                p=bindings(cid)
                try:record['additional_request']['comparison']=compare_pair(conn,render_magic(blocks[0],p),alt['sql'].strip().rstrip(';'),p,bound_for_sql(alt,p),ref['mode'])
                except Exception as error:record['additional_request']['comparison_error']=str(error)[:400]
        baseline[cid]=record
    n=read(BASE/'19/response.json')
    src,blocks=reference('19');assert not blocks and not n.get('sql')
    baseline['19']={'case':'19','title':src.stem[3:],'source':'current_measurement','status':'no_reference','api_status':n['status'],
        'reference_rows':None,'generated_rows':None,'reference_only':None,'generated_only':None,'equal':None,'info':n.get('message'),'evidence':'19/response.json'}
    full=[baseline[f'{i:02}'] for i in range(1,20)]
    fresh=[r for r in full if r['case'] in IDS]
    hist=Counter(r['status'] for r in fresh)
    report={'as_of':datetime.now().astimezone().isoformat(timespec='seconds'),'origin':'http://127.0.0.1:8791/v1/generate-sql',
        'source_docs':str(DOCS),'dataset':dataset,'source_version':'完整 19 案例；原 SQL 第 3 节，输入取第 1.1 节审定原问；19 为空壳。',
        'engine':'MySQL 8.0.43, local named pipe, InnoDB consistent read-only snapshot; incoming SQL never modified to match the reference.',
        'new_cases_with_reference':len(fresh),'new_delivery_by_status':dict(hist),'new_reference_rows':sum(r['reference_rows'] for r in fresh),
        'new_delivered':sum(r['status']=='ready' for r in fresh),'new_measured_pairs':sum(r['equal'] is not None for r in fresh),
        'new_result_matches':sum(r['equal'] is True for r in fresh),'all_references':18,'all_measured_equal':sum(r['equal'] is True for r in full),'cases':full}
    write(BASE/'results.json',report)
    return report

def display(v):
    return f'{v:,}' if isinstance(v,int) else '—'

def markdown(doc):
    fresh=[r for r in doc['cases'] if r['case'] in IDS]
    states='、'.join(str(doc['new_delivery_by_status'].get(k,0))+' 项'+STATUS[k] for k in ('needs_clarification','insufficient_evidence','error') if doc['new_delivery_by_status'].get(k))
    rows=['# 赤峰 19 份报表的 SQL 结果对照','',
        f"本次补测上次未覆盖的 17 份。16 份有原 SQL，另 1 份是空壳。16 份在指定参数下共返回 **{doc['new_reference_rows']:,} 行**，其中包含各自的合计行，不同报表之间可重复。每个原查询都用 COUNT 和直接读取全部结果两种方式核过行数。",
        '',f"同一套生成器和图谱交付了 **{doc['new_delivered']}/16** 份 SQL。接口返回情况为{states}。当前有 {doc['new_measured_pairs']} 份新增案例具备双侧结果；其余的行差不适用。",
        '',"| 案例 | 原查询行数 | 生成查询行数 | 仅原查询 | 仅生成查询 | 接口结果 |",
        "| --- | ---: | ---: | ---: | ---: | --- |"]
    for r in doc['cases']:
        cid=r['case']
        if cid in ('03','17'):link='../'+OLD.name+'/结果对照.md';status='上次逐行一致'
        elif cid=='19':link='19/response.json';status='无取数 SQL'
        else:link=r['evidence'];status=STATUS.get(r['status'],r['status'])
        title=r['title'];extra='（兼容会话）' if r.get('reference_mode')=='legacy_group' else ''
        rows.append(f"| {cid} {title} | {display(r['reference_rows'])}{extra} | {display(r['generated_rows'])} | {display(r['reference_only'])} | {display(r['generated_only'])} | [{status}]({link}) |")
    rows+=['','### 查询条件与判定','','- 数据源为本机赤峰备份。所有语句都在只读、可重复读事务中执行。每份原 SQL 的源码指纹、传入参数、直接读取的行数、列名和结果摘要保存在对应案例目录。若生成器给出 SQL，候选与原文须在同一快照运行，人名与户号只在本地绑定。',
        '- 参数按报表口径选择。01 查 2026-07-01，08、16 查 2026-06-01，15 查 2017-08-20 的一个本地样本户，18 绑定本地一户。其余需起止日期的报表查 2000-01-01 至 2026-11-25 日终，10 为实时余额。日期筛选以每个案例原文中的字段为准。',
        '- 08、09、13 在服务器默认分组规则下实际报 MySQL 1055。另开只读会话，仅在该会话关闭 ONLY_FULL_GROUP_BY，随后执行原 SQL 得到表内数字。数据库全局设置保持原值。',
        '- 04 的 0 行指水费通知单主查询。按本地样本户执行，余额参数 0 仅用于备注显示。原报表的正式编号与可用余额另由两个业务服务提供，本次未取得其正式返回。19 的资料登记数据集数为 0。',
        '- 原查询返回一行时可能只有合计。每案的 reference-fetch.json 单记包含“合计/总计”标记的行数。“—”表示缺少可比较结果；0 表示实际执行后计数为零。',
        '- 当前 SQL 生成器为 03、17 启用了历史报表结构编译。其他案例仍使用通用图谱检索和规则审核。入口逐案实际返回的状态、澄清内容和证据缺口均可在表内打开。',
        '','### 各案例接口诊断','']
    for r in fresh:
        cid=r['case'];reason=(r.get('comparison_error') or r.get('reason') or '见原始响应。').replace('\n',' ')
        rows.append(f"- **{cid} {r['title']}**　{reason} [原始响应]({cid}/original-request/response.json) · [原查询实测]({cid}/reference-result.json)")
    index=(DOCS/'00_索引与说明.md').as_posix()
    rows.extend(['','[逐项数值和状态](results.json) · [原始报表索引](<'+index+'>)',''])
    (BASE/'全案例结果对照.md').write_text('\n'.join(rows),encoding='utf8')
if __name__=='__main__':
    doc=collect();markdown(doc);print({k:doc[k] for k in ('new_delivery_by_status','new_reference_rows','new_delivered','new_measured_pairs','all_measured_equal')})

