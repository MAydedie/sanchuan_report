with 主数据 as (
select
    t1.fee_id,
    t1.client_no 户号,
  t7.client_name 户名,
  t7.address 地址,
  t3.meter_no 表身号,
  sum(case when ifnull(t10.step_order,1)=1 then ifnull(t2.charge_water,0) else 0 end) 1级阶梯水量,
  sum(case when ifnull(t10.step_order,1)=1 then ifnull(t2.item1_money,0) else 0 end) 1级阶梯水费,
  sum(case when ifnull(t10.step_order,1)=2 then ifnull(t2.charge_water,0) else 0 end) 2级阶梯水量,
  sum(case when ifnull(t10.step_order,1)=2 then ifnull(t2.item1_money,0) else 0 end) 2级阶梯水费,
  sum(case when ifnull(t10.step_order,1)=3 then ifnull(t2.charge_water,0) else 0 end) 3级阶梯水量,
  sum(case when ifnull(t10.step_order,1)=3 then ifnull(t2.item1_money,0) else 0 end) 3级阶梯水费,
  sum(case when ifnull(t10.step_order,1) in (1,2,3) then ifnull(t2.item1_money,0) else 0 end) 小计水费
from tb_fee_info t1
inner join tb_water_detail    t2 on t2.fee_id=t1.fee_id and t2.ltdno=t1.ltdno
inner join tb_water_info      t3 on t3.fee_id=t1.fee_id and t3.ltdno=t1.ltdno
inner join tb_alg_step_fee_method_define t10 on t10.step_algorithm_no=t2.algorithm_no/*只统计阶梯水价数据*/
left  join tb_arc_client_info t7 on t7.client_no=t1.client_no and t7.ltdno=t1.ltdno
left  join tb_cpd_book        t8 on t8.book_no=t7.book_no and t8.ltdno=t7.ltdno
where 1=1
and t1.fee_date between #{st_date} and #{end_date}
?{client_no != null && client_no != '',and t1.client_no = #{client_no}}  
?{meter_no != null && meter_no != '',and t3.meter_no = #{meter_no}}  
?{client_address != null && client_address != '',and t7.client_address like #{client_address}}  
?{client_name != null && client_name != '',and t7.client_name like #{client_name}}  
group by
    t1.fee_id,
    t1.client_no,
  t7.client_name,
  t7.address,
  t3.meter_no
order by
    户号 asc
)
select
    CONCAT(#{st_date},'-',#{end_date}) 时间,
    t1.户号,
    t1.户名,
    t1.地址,
    t1.表身号,
    t1.1级阶梯水量,
    t1.1级阶梯水费,
    t1.2级阶梯水量,
    t1.2级阶梯水费,
    t1.3级阶梯水量,
    t1.3级阶梯水费,
    t1.小计水费
from 主数据 t1
union all
select
    '总计', 
    null 户号,
    null 户名,
    null 地址,
    null 表身号,
    sum(t1.1级阶梯水量) 1级阶梯水量,
    sum(t1.1级阶梯水费) 1级阶梯水费,
    sum(t1.2级阶梯水量) 2级阶梯水量,
    sum(t1.2级阶梯水费) 2级阶梯水费,
    sum(t1.3级阶梯水量) 3级阶梯水量,
    sum(t1.3级阶梯水费) 3级阶梯水费,
    sum(t1.小计水费) 小计水费
from 主数据 t1
