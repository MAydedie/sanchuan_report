with kp as (
select
print_id,
correlation_no,
t.created_date,
round(max(case when t.item_no = 1 then t.money / (1 + t1.tax_ratio/100) else 0 end),2) money_1,
round(max(case when t.item_no = 2 then t.money else 0 end),2) money_2,
round(max(case when t.item_no = 3 then t.money else 0 end),2) money_3,
round(max(case when t1.tax_ratio <> 0 then t.money - t.money /(1 + t1.tax_ratio/100) else 0 end),2) money_tax,
sum(t2.chgwater) chgwater
from tb_invoice_print_detail t
left join tb_alg_fee_makeup_define t1 on t.item_no = t1.item_no 
left join tb_fee_info t2 on t.fee_id = t2.fee_id
group by
print_id,
correlation_no
)
SELECT
row_number() over(order by t1.jr_trans_date ) seq,
t4.area_name 片区,
t2.village_no 小区编码,
t2.client_name 户名,
t2.client_no 户号,
t2.address_full 地址,
t2.meter_no 表号,
t5.algorithm_name 用水类别,
t1.jr_serialid 交易流水号,
t1.created_date 缴费日期,
t1.jr_trans_money_in 缴费金额,
t6.money_1 不含税金额,
t6.money_tax 税额,
t6.money_2 污水费,
t6.money_3 不征增值税自来水,
t6.chgwater 总合计吨数,
t6.created_date 开票时间,
'正常' 开票状态
FROM tb_daily_chg t1
JOIN tb_daily_chg_detail t10 on t10.jr_serialid = t1.jr_serialid 
JOIN tb_arc_client_info t2 on t2.client_no = t10.client_no 
LEFT JOIN tb_arc_client_price t11 on t2.client_no = t11.client_no 
LEFT JOIN tb_cpd_book t3 on t3.book_no = t2.book_no 
LEFT JOIN tb_cpd_area t4 on t4.area_no = t3.area_no 
LEFT JOIN tb_alg_fee_price t5 on t5.algorithm_no = t11.algorithm_no
LEFT JOIN kp t6 on t6.correlation_no = t1.jr_serialid
left join tb_check_client t7 on t10.client_no = t7.client_no
-- where t1.created_date  between '2025-05-01' and '2026-06-30'
where t1.created_date  between #{st_date} and #{end_date}
  ?{pq != null && pq != '',and t3.area_no = #{pq}}
  ?{jfqd != null && jfqd != '',and t1.charge_way = #{jfqd}}
  ?{ysxz != null && ysxz != '',and t2.water_model = #{ysxz}}
  ?{bc != null && bc != '',and t2.book_no = #{bc}}
  ?{zffs != null && zffs != '',and t1.settle_way = #{zffs}}
  ?{sfy != null && sfy != '',and t1.created_by = #{sfy}}
  ?{skh != null && skh != '',and t7.wm_card_no = #{skh}}
  ?{hh != null && hh != '',and t1.client_no = #{hh}}
