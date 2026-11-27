with base as (
select 
distinct t2.client_no 户号,
t2.client_name 户名,
t2.address 地址,
t1.card_no 旧卡号,
t3.algorithm_name 用水类别,
30 手续费,
t1.created_date 补卡时间,
t9.real_name 操作员,
t1.remark 补卡备注
from tb_card_record t1
join tb_arc_client_info t2 on t1.client_no = t2.client_no
join tb_arc_client_price t4 on t4.client_no = t2.client_no
JOIN tb_alg_fee_price t3 on t3.algorithm_no = t4.algorithm_no
JOIN db_user_center.tb_sys_user t9 on t9.id = t1.created_by
where t1.busi_type = 3
and t1.created_date between #{st_date} and #{end_date}
and t3.algorithm_name <> '低保水费'
  ?{address != null && address != '',and t2.address = #{address}}
  ?{hh != null && hh != '',and t2.client_no = #{hh}}
  ?{hm != null && hm != '',and t1.client_name = #{hm}}
  ?{kh != null && kh != '',and t2.card_no = #{kh}}
  ?{czy != null && czy != '',and t1.created_by = #{czy}}
  ?{yslx != null && yslx != '',and t2.water_model = #{yslx}}
)
select 
户号,
户名,
地址,
旧卡号,
用水类别,
手续费,
补卡时间,
操作员,
补卡备注
from base 
union all
select
'合计' 户号,
'' 户名,
'' 地址,
'' 旧卡号,
'' 用水类别,
sum(手续费),
'' 补卡时间,
count(1),
'' 补卡备注
from base
