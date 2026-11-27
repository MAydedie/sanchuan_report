with v_records as (
with v_trans_money as 
(select 
  client_no, 
  date_format(trans_date, '%Y-%m-%d') trans_day, 
  sum(trans_money_in) trans_money
from tb_pregathering_detail 
where trans_date between #{st_date} and #{end_date}
group by client_no, date_format(trans_date, '%Y-%m-%d')),
v_cumulative_water as 
(select 
  client_no,
  fee_id,
  sum(charge_water) OVER (PARTITION BY client_no ORDER BY client_no,fee_date asc) AS cumulative_water
from tb_fee_info_eday 
where fee_date between date_format(#{st_date}, '%Y-%m-01') and #{end_date}
  and charge_water<>0),
v_setp as 
(select 
  client_no,max(memo_info) memo_info,
  date_format(date_add(copy_date, interval 1 month), '%Y-%m') step_month
from tb_cpd_step_water_detail 
group by client_no,date_format(date_add(copy_date, interval 1 month), '%Y-%m'))
select 
  row_number() over (order by a.fee_id asc) as 序号,
  date_format(a.fee_date, '%Y-%m-%d') as 账期,
  d1.name as 分公司名称,
  e1.area_name as 所属片区,
  d.book_name as 所属小区,
  a.client_no as 户号,
  a.meter_no as 表计编号,
  b.thisto as 本期表数,
  a.bill_money as 耗用金额,
  e.trans_money as 本期预存,
  a.bill_money as 本期金额,
  a.charge_water as 耗用量,
  f.cumulative_water as 本期累计量,
  null as 多人口签约,
  g.memo_info as 本期阶梯,
  h.balance-h.frozen_balance 可用余额
from tb_fee_info_eday a left join tb_cpd_copy_data_eday b on a.fee_id=b.fee_id
     left join tb_arc_client_info c on a.client_no=c.client_no
     left join tb_cpd_book d on c.book_no=d.book_no
     left join v_trans_money e on a.client_no=e.client_no and date_format(a.fee_date, '%Y-%m-%d')=e.trans_day
     left join v_cumulative_water f on a.client_no=f.client_no and a.fee_id=f.fee_id
     left join v_setp g on a.client_no=g.client_no and date_format(a.fee_date, '%Y-%m')=g.step_month
     left join db_user_center.tb_sys_org d1 on c.region_no=d1.id and d1.tenant_id='851315'
     left join tb_cpd_area e1 on d.area_no=e1.area_no
     left join tb_arc_customer_info h on c.customer_no=h.customer_no
where a.fee_date between #{st_date} and #{end_date}
  and a.charge_water<>0
  ?{bjbh != null && bjbh != '',and c.meter_no = #{bjbh}}
  ?{hh != null && hh != '',and a.client_no = #{hh}}
  ?{qydm != null && qydm != '',and c.region_no = #{qydm}}
  ?{bc != null && bc != '',and c.book_no = #{bc}}
  ?{sfy != null && sfy != '',and a.created_by = #{sfy}}
  ?{jfqd != null && jfqd != '',and d.area_no = #{jfqd}}
)
select 序号,账期,分公司名称,所属片区,所属小区,户号,表计编号,本期表数,耗用金额,本期预存,本期金额,耗用量,本期累计量,多人口签约,本期阶梯,可用余额 from v_records
union all 
select '合计：',null,null,null,null,null,null,null,sum(ifnull(耗用金额,0)),sum(ifnull(本期预存,0)),sum(ifnull(本期金额,0)),sum(ifnull(耗用量,0)),sum(ifnull(本期累计量,0)),null 多人口签约,null 本期阶梯,null 可用余额 from v_records
