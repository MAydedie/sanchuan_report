with base as (
SELECT 
row_number() over(order by t1.jr_serialid ) seq,
'水表' 水表类型,
t1.jr_serialid 流水号,
t2.meter_no 表身号,
'预存' 缴费类型,
t6.algorithm_name 结算方式,
t1.created_date 缴费日期,
t10.last_balance 上期余额,
t10.curr_balance 本期余额,
0 + cast(t1.jr_trans_money_in as char) 实收金额
FROM tb_daily_chg t1 
LEFT JOIN tb_pregathering_detail t10 on t10.jr_serialid = t1.jr_serialid  and t1.charge_way = t10.charge_way
LEFT JOIN tb_arc_client_info t2 on t10.client_no = t2.client_no 
LEFT JOIN tb_arc_client_price t3 on t2.client_no = t3.client_no 
LEFT JOIN tb_alg_fee_price t6 on t6.algorithm_no = t3.algorithm_no
WHERE t1.deal_type <> 5
and t1.jr_paybill_count = 0
and t1.created_date between #{st_date} and #{end_date}
?{hh != null && hh != '',and t10.client_no = #{hh}}  
?{skh != null && skh != '',and t2.meter_no = #{skh}}  
?{pq != null && pq != '',and t2.ltdno = #{pq}}  
?{bc != null && bc != '',and t2.book_no = #{bc}}  
?{jfqd != null && jfqd != '',and t1.charge_way like #{jfqd}}  
?{sfy != null && sfy != '',and t1.charge_worker like #{sfy}} 
union all
select
row_number() over(order by t1.created_date ) seq,
'卡表' 水表类型,
t1.trade_no 流水号,
t2.meter_no 表身号,
'预存' 缴费类型,
t5.dict_value_display 结算方式,
t1.created_date 缴费日期,
t14.jr_last_balance  上期余额,
t14.jr_curr_balance  本期余额,
0+cast(t1.amount as char) 实收金额
FROM tb_card_record t1 
left join tb_fee_info t14 on t14.fee_id  = t1.fee_id 
LEFT JOIN tb_arc_client_info t2 on t2.client_no = t1.client_no 
LEFT JOIN tb_arc_client_price t3 on t2.client_no = t3.client_no 
LEFT JOIN tb_arc_consumer_info t4 on t4.consumer_no = t2.consumer_no 
left join (SELECT
    distinct dict_value_actual,
    dict_value_display,dict_no,
    'sbzt' KEY_NAME
  FROM
    tb_sys_dict_value) t5 on t5.dict_value_actual = t14.bill_charge_way   and t5.dict_no='chargeWay'
where t1.created_date between #{st_date} and #{end_date}
?{hh != null && hh != '',and t14.client_no = #{hh}}  
?{skh != null && skh != '',and t14.meter_no = #{skh}}  
?{pq != null && pq != '',and t14.ltdno = #{pq}}  
?{bc != null && bc != '',and t14.book_no = #{bc}}  
?{jfqd != null && jfqd != '',and t7.bill_charge_way like #{jfqd}}  
?{sfy != null && sfy != '',and t7.bill_charge_worker like #{sfy}}  
and t1.buy_date is not null 
)
select
'' 序号,
水表类型,
流水号,
表身号,
缴费类型,
结算方式,
缴费日期,
上期余额,
本期余额,
实收金额
from base
union all
select
'总计',
'总计',
'',
'',
'',
'',
'',
'',
'',
round(sum(实收金额),2)
from base
