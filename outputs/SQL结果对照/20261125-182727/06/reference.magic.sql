select 
  a.client_no as 户号,
  b.client_name as 户名,
  b.address as 用水地址,
  g.algorithm_name 水价名称,
  a.meter_no as 原表身号,
  a.surplus_money as 原表行至,
  0 as 拆表行到,
  0 换表费用,
  a.new_meter_no as 新表身号,
  0 as 新表行至,
  a.created_date as 换表日期,
  u2.real_name as 申请人,
  null as 换表员
from tb_card_record a 
join tb_card_client t on a.client_no = t.client_no
left join tb_arc_client_info b on a.client_no=b.client_no
left join tb_arc_client_price f on b.client_no = f.client_no
LEFT JOIN tb_alg_fee_price g on g.algorithm_no = f.algorithm_no
  left join tb_base_meter c on b.meter_no=c.meter_no
  left join db_user_center.tb_sys_user u2 on a.created_by = u2.id
    where a.created_date between #{st_date} and #{end_date}
    and a.busi_type = 4
  ?{hblx != null && hblx != '',and a.change_type = #{hblx}}
