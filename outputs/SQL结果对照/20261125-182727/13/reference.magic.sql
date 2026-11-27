with v_records as (
with v_trans_money as 
(select 
  client_no, 
  date_format(trans_date, '%Y-%m') trans_month, 
  sum(trans_money_in) trans_money
from tb_pregathering_detail 
where trans_date between #{st_date} and #{end_date}
group by client_no, date_format(trans_date, '%Y-%m')),
v_fee_into as 
(select
  a.client_no,
  date_format(a.fee_date, '%Y-%m') as fee_month,
  year(a.fee_date) as 年,
  month(a.fee_date) as 月,
  max(d.name) as 分公司名称,
  max(e.area_name) as 所属片区,
  max(c.book_name) as 所属小区,
  max(a.client_no) as 户号,
  max(a.meter_no) as 表计编号,
  sum(a.bill_money) as 耗用金额,
  sum(a.chgwater) as 耗用量
from tb_fee_info a left join tb_arc_client_info b on a.client_no=b.client_no
     left join tb_cpd_book c on b.book_no=c.book_no
     left join db_user_center.tb_sys_org d on b.region_no=d.id and d.tenant_id='851315'
     left join tb_cpd_area e on c.area_no=e.area_no
where a.fee_date between #{st_date} and #{end_date}
  ?{bjbh != null && bjbh != '',and b.meter_no = #{bjbh}}
  ?{hh != null && hh != '',and a.client_no = #{hh}}
  ?{qydm != null && qydm != '',and b.region_no = #{qydm}}
  ?{bc != null && bc != '',and b.book_no = #{bc}}
  ?{sfy != null && sfy != '',and a.bill_charge_worker = #{sfy}}
  ?{jfqd != null && jfqd != '',and c.area_no = #{jfqd}}
group by a.client_no, date_format(a.fee_date, '%Y-%m'))
select 
  row_number() over (order by a.client_no, a.fee_month asc) as 序号,
  a.年,
  a.月,
  a.分公司名称,
  a.所属片区,
  a.所属小区,
  a.户号,
  a.表计编号,
  a.耗用金额,
  a.耗用量,
  ifnull(b.trans_money,0) as 预存
from v_fee_into a
left join v_trans_money b on a.client_no=b.client_no and a.fee_month=b.trans_month
order by a.client_no, a.fee_month
)
select 序号,年,月,分公司名称,所属片区,所属小区,户号,表计编号,耗用金额,耗用量,预存 from v_records
union all 
select '合计：',null,null,null,null,null,null,null,sum(耗用金额),sum(耗用量),sum(预存) from v_records
