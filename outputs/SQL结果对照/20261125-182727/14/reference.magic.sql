with v_records as (
select 
  row_number() over (order by a.id asc) as 序号,
  a.client_no as 户号,
  a.client_name as 户名,
  a.meter_no as 表身号,
  a.address as 用水地址,
  e.tel_no 手机号码,
  a.open_account_date as 立户日期,
  f2.describes as 用户状态,
  a.book_no as 表册,
  f1.fee_item_group_name 用水性质,
  f3.describes 账户类型,
  b1.price 用户水价,
  null 税票类型,
  c.algorithm_no 优惠水价,
  null 免收组成,
  a.prevto as 上期行至,
  a.thisto as 本期行至,
  DATE_FORMAT(a.created_date, '%Y-%m-%d') as 创建时间
from tb_arc_client_info a
  left join tb_arc_client_price b on a.client_no=b.client_no and b.major_port=1
  left join tb_alg_fee_price b1 on b.algorithm_no=b1.algorithm_no
  left join tb_arc_preferential_client c on a.client_no=c.client_no
  left join tb_arc_free_client d on a.client_no=d.client_no
  left join tb_arc_consumer_info e on a.consumer_no=e.consumer_no
  left join tb_cpd_book f on a.book_no=f.book_no
  left join tb_base_meter g on a.meter_no=g.meter_no
  left join tb_alg_water_type f1 on substr(b.algorithm_no,1,1) = f1.fee_item_group_no
  left join tb_sys_user_state_define f2 on a.user_state = f2.user_state
  left join tb_sys_account_type f3 on e.account_type=f3.account_type and a.ltdno=f3.ltdno
where a.open_account_date between #{st_date} and #{end_date}
  ?{pc != null && pc != '',and f.area_no = #{pc}}
  ?{bc != null && bc != '',and a.book_no = #{bc}}
  ?{ysxz != null && ysxz != '',and b1.fee_item_group_no = #{ysxz}}
  ?{ckzt != null && ckzt != '',and f.state = #{ckzt}}
)
select 序号,户号,户名,表身号,用水地址,手机号码,立户日期,用户状态,表册,用水性质,账户类型,用户水价,税票类型,优惠水价,免收组成,上期行至,本期行至,创建时间 from v_records
