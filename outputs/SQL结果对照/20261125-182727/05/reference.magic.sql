with v_records as (
select
  row_number() over (order by 操作时间 asc) as id,
  户号,
  户名,
  用水地址,
  表身号,
  用水性质,
  上期余额,
  本期余额,
  备注,
  操作人,
  操作时间
from (select a.client_no                            as 户号,
             b.client_name                          as 户名,
             address_full                           as 用水地址,
             meter_no                               as 表身号,
             f.fee_item_group_name                  as 用水性质,
             last_balance                           as 上期余额,
             curr_balance                           as 本期余额,
             a.remark                               as 备注,
             e.real_name                            as 操作人,
             DATE_FORMAT(a.settle_date, '%Y-%m-%d') as 操作时间
      from tb_pregathering_detail a
               left join tb_arc_client_info b on a.client_no = b.client_no
               left join tb_arc_client_price c on a.client_no = c.client_no and major_port = 1
               left join db_user_center.tb_sys_user e on a.charge_worker = e.id and e.tenant_id = '851315'
               left join tb_alg_water_type f on substr(c.algorithm_no, 1, 1) = f.fee_item_group_no
      where a.pregathering_type = 'ZSZJ'
        and a.settle_date between #{st_date} and #{end_date}
        ?{hh != null && hh != '',and a.client_no = #{hh}}
        ?{hm != null && hm != '',and b.client_name = #{hm}}
        ?{czr != null && czr != '',and a.charge_worker = #{czr}}
      union all
      select a.client_no                            as 户号,
             b.client_name                          as 户名,
             address_full                           as 用水地址,
             meter_no                               as 表身号,
             f.fee_item_group_name                  as 用水性质,
             last_balance                           as 上期余额,
             curr_balance                           as 本期余额,
             a.remark                               as 备注,
             e.real_name                            as 操作人,
             DATE_FORMAT(a.settle_date, '%Y-%m-%d') as 操作时间
      from tmp_donation_info a
               left join tb_arc_client_info b on a.client_no = b.client_no
               left join tb_arc_client_price c on a.client_no = c.client_no and major_port = 1
               left join db_user_center.tb_sys_user e on a.charge_worker = e.id and e.tenant_id = '851315'
               left join tb_alg_water_type f on substr(c.algorithm_no, 1, 1) = f.fee_item_group_no
      where a.pregathering_type = 'ZSZJ'
        and a.settle_date between #{st_date} and #{end_date}
        ?{hh != null && hh != '',and a.client_no = #{hh}}
        ?{hm != null && hm != '',and b.client_name = #{hm}}
        ?{czr != null && czr != '',and a.charge_worker = #{czr}}
     ) tb
)
select id,户号,户名,用水地址,表身号,用水性质,上期余额,本期余额,备注,操作人,操作时间 from v_records
union all 
select '合计：',null,null,null,null,null,sum(上期余额),sum(本期余额),null,null,null from v_records
