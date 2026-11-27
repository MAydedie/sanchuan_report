with v_records as (
select 
  row_number() over (order by a.id asc) as 序号,
  a.client_no as 户号,
  b.client_name as 户名,
  b.address as 用水地址,
  b.meter_position as 水表位置,
  a.old_meter_no as 原表身号,
  a.new_meter_no as 新表身号,
  c.caliber as 原表口径,
  a.oldto as 原表行至,
  a.newto as 新表行至,
  d.oldto as 拆表行到,
  case when a.old_balance<0 then a.old_balance end as 换表欠费金额,
  case when a.old_balance>0 then a.old_balance end as 换表剩余金额,
  e.describes as 换表类型,
  a.approve_date as 换表日期,
  u1.real_name as 换表员,
  u2.real_name as 申请人,
  '' as 缴费金额,
  '' as 换表余额,
  '' as 稽查换表日期,
  a.check_task_date 换表审批时间,
  f.algorithm_no 水价编码,
  g.algorithm_name 水价名称,
  g.price 单价
from tb_cpd_change_meter a 
left join tb_arc_client_info b on a.client_no=b.client_no
left join tb_arc_client_price f on b.client_no = f.client_no
LEFT JOIN tb_alg_fee_price g on g.algorithm_no = f.algorithm_no and g.deleted = 0 and (g.end_date > now() or g.end_date is null)
  left join tb_base_meter c on b.meter_no=c.meter_no
  left join tb_cpd_remove_meter d on a.remove_id=d.id
  left join tb_sys_change_type e on a.change_type=e.change_type
  left join db_user_center.tb_sys_user u1 on a.construction_worker_id=u1.id
  left join db_user_center.tb_sys_user u2 on a.request_worker=u2.id
    where a.approve_date between #{st_date} and #{end_date}
    and a.meter_change_date is not null
  ?{hblx != null && hblx != '',and a.change_type = #{hblx}}
  ?{pq != null && pq != '',and b.ltdno = #{pq}}
)
select 
序号,
户号,
户名,
用水地址,
水表位置,
原表身号,
新表身号,
原表口径,
原表行至,
新表行至,
拆表行到,
换表欠费金额,
换表剩余金额,
换表类型,
换表日期,
换表员,
申请人,
缴费金额,
换表余额,
稽查换表日期,
换表审批时间,
水价编码,
水价名称,
单价
from v_records
