with 主数据 as (
select
    f.factory_name 厂家,
    count(distinct case when e.meter_type = 'NB' then t.client_no else null end) 远传表收费户数,
    count(distinct case when e.meter_type = 'ME' then t.client_no else null end) 机械表收费户数,
    count(distinct case when e.meter_type = 'PC' then t.client_no else null end) 卡表收费户数,
    sum(distinct case when e.meter_type = 'NB' then t1.bill_money else 0 end) 远传表收费金额,
    sum(distinct case when e.meter_type = 'ME' then t1.bill_money else 0 end) 机械表收费金额,
    sum(distinct case when e.meter_type = 'PC' then t1.bill_money else 0 end) 卡表收费金额
from tb_arc_client_info t
join tb_fee_info t1 on t.client_no = t1.client_no
join tb_base_meter a on t.meter_no = a.meter_no and a.deleted=0
join tb_base_meter_type e on a.type_no=e.type_no and e.deleted=0
join tb_base_factory f on e.factory_code=f.factory_code and f.deleted=0
where 1=1
-- and t1.fee_date between '2026-05-01' and '2026-05-02'
AND t1.bill_charge_date between #{st_date} and #{end_date}
?{sblx != null && sblx != '',and e.meter_type = #{sblx}}
?{pq != null && pq != '',and t.ltdno = #{pq}}  
?{sfy != null && sfy != '',and t1.bill_charge_worker = #{sfy}}
?{bc != null && bc != '',and t.book_no = #{bc}}
group by
    f.factory_code
)
select
    厂家,
    远传表收费户数,
    机械表收费户数,
    卡表收费户数,
    远传表收费金额,
    机械表收费金额,
    卡表收费金额
from 主数据 t1
union all
select
    '总计',
    sum(远传表收费户数) 远传表收费户数,
    sum(机械表收费户数) 机械表收费户数,
    sum(卡表收费户数) 卡表收费户数,
    sum(远传表收费金额) 远传表收费金额,
    sum(机械表收费金额) 机械表收费金额,
    sum(卡表收费金额) 卡表收费金额
from 主数据 t1
