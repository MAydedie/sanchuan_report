with base as(
select 
now() 时间,
t1.client_no 户号,
t1.client_name 户名,
t1.address 地址,
t1.meter_no 表号,
t5.name 水厂,
t4.area_name 片区,
t3.book_name 表册,
t2.balance - t2.frozen_balance 可用余额,
t2.balance 账户余额
from tb_arc_client_info t1
join tb_arc_customer_info t2 on t1.customer_no  = t2.customer_no
join tb_cpd_book t3 on t1.book_no = t3.book_no 
join tb_cpd_area t4 on t3.area_no  = t4.area_no
join db_user_center.tb_sys_org t5 on t1.ltdno = t5.id
where 1=1
?{pq != null && pq != '',and t4.area_no = #{pq}}  
?{hh != null && hh != '',and t1.client_no = #{hh}}  
?{hm != null && hm != '',and t1.client_name = #{hm}}  
?{bsh != null && bsh != '', AND t1.meter_no = #{bsh}} 
?{bc != null && bc != '',and t3.book_no = #{bc}}  
?{sc != null && sc != '',and t5.id = #{sc}} 
?{dz != null && dz != '',and t1.address = #{dz}}   
)
select
时间,
户号,
户名,
地址,
表号,
水厂,
片区,
表册,
可用余额,
账户余额
from base
union all
select 
'合计' 时间,
'' 户号,
'' 户名,
'' 地址,
'' 表号,
'' 水厂,
'' 片区,
'' 表册,
sum(可用余额),
sum(账户余额)
from base
