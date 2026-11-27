with base as (
select 
t7.area_name 分公司,
t8.real_name 收费员,
t5.fee_item_group_name 用水性质,
sum(t3.charge_water) 水量,
sum(t3.money) 实收金额,
sum(t3.item1_money) 水费,
sum(t3.item2_money) 污水费,
sum(t3.item3_money) 水资源费
from tb_arc_client_info t1
join tb_fee_info t2 on t1.client_no = t2.client_no
join tb_water_detail t3 on t2.fee_id = t3.fee_id
JOIN tb_arc_client_price t4 on t4.client_no = t1.client_no 
join tb_alg_water_type t5 on substr(t4.algorithm_no,1,1) = t5.fee_item_group_no
join tb_cpd_book t6 on t1.book_no = t6.book_no and t1.ltdno = t6.ltdno
join tb_cpd_area t7 on t6.area_no = t7.area_no 
JOIN db_user_center.tb_sys_user t8 on t8.id = t2.bill_charge_worker
where 1=1
-- and t2.fee_date > '2026-05-01'
AND t1.created_date between #{st_date} and #{end_date}
?{pq != null && pq != '',and t6.area_no = #{pq}}  
?{hh != null && hh != '',and t1.client_no = #{hh}}  
?{bc != null && bc != '',
    AND t6.book_name like concat('%',#{bc},'%')
}
?{sfy != null && sfy != '',and t2.bill_charge_worker = #{sfy}}
?{ysxz != null && ysxz != '',and t5.fee_item_group_no = #{ysxz}}
group by t7.area_no,t8.id,t5.fee_item_group_no
order by t7.area_no,t8.id,t5.fee_item_group_no
)
select 
分公司,
收费员,
用水性质,
水量,
实收金额,
水费,
污水费,
水资源费
from base 
union all
select 
'合计',
'',
'',
sum(水量),
sum(实收金额),
sum(水费),
sum(污水费),
sum(水资源费)
from base
