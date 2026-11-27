select
row_number() over(order by t1.client_no ) 序号,
t1.client_no 户号,
t1.client_name 户名,
t1.address_full 地址,
t2.balance 可用余额,
t1.meter_no 表身号,
t5.dict_value_display 水表状态,
null 是否启用应急用水,
null 应急用水时间
from tb_arc_client_info t1
left join tb_arc_customer_info t2 on t2.customer_no = t1.customer_no
left join tb_base_meter t4 on t4.meter_no = t1.meter_no
left join (SELECT
    distinct dict_value_actual,
    dict_value_display,dict_no,
    'sbzt' KEY_NAME
  FROM
    tb_sys_dict_value) t5 on t5.dict_value_actual = t4.valve_position and t5.dict_no='wm_valve_position'
left join tb_base_meter_type t6 on t6.type_no = t4.type_no and t6.deleted = 0
where 1=1
-- limit 1
?{hh != null && hh != '',and t1.client_no = #{hh}}  
?{hm != null && hm != '',and t1.client_name = #{hm}}  
?{address != null && address != '',and t1.address = #{address}}  
?{bsh != null && bsh != '',and t1.meter_no = #{bsh}}  
?{balance != null && balance != '',and t2.balance < #{balance}}  
?{sbzt != null && sbzt != '',and t4.valve_position = #{sbzt}}  
?{sbcj != null && sbcj != '',and t6.factory_code = #{sbcj}} 
