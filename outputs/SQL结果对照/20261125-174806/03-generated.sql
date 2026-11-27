SELECT row_number() over(order by t1.client_no) AS `序号`,
       t1.client_no AS `户号`,
       t1.client_name AS `户名`,
       t1.address_full AS `地址`,
       t2.balance AS `可用余额`,
       t1.meter_no AS `表身号`,
       t5.dict_value_display AS `水表状态`,
       null AS `是否启用应急用水`,
       null AS `应急用水时间`
FROM `db_yzl2_tenant_851315`.`tb_arc_client_info` AS `t1`
LEFT JOIN `db_yzl2_tenant_851315`.`tb_arc_customer_info` AS `t2` ON t2.customer_no = t1.customer_no
LEFT JOIN `db_yzl2_tenant_851315`.`tb_base_meter` AS `t4` ON t4.meter_no = t1.meter_no
LEFT JOIN (SELECT DISTINCT src.`dict_value_actual` AS `dict_value_actual`, src.`dict_value_display` AS `dict_value_display`, src.`dict_no` AS `dict_no` FROM `db_yzl2_tenant_851315`.`tb_sys_dict_value` AS src) AS `t5` ON t5.dict_value_actual = t4.valve_position AND t5.dict_no = 'wm_valve_position'
LEFT JOIN `db_yzl2_tenant_851315`.`tb_base_meter_type` AS `t6` ON t6.type_no = t4.type_no AND t6.deleted = 0
WHERE ((NULLIF(CAST(:hh AS CHAR), '') IS NULL OR t1.client_no = :hh) AND (NULLIF(CAST(:hm AS CHAR), '') IS NULL OR t1.client_name = :hm) AND (NULLIF(CAST(:address AS CHAR), '') IS NULL OR t1.address = :address) AND (NULLIF(CAST(:bsh AS CHAR), '') IS NULL OR t1.meter_no = :bsh) AND (NULLIF(CAST(:balance AS CHAR), '') IS NULL OR t2.balance < :balance) AND (NULLIF(CAST(:sbzt AS CHAR), '') IS NULL OR t4.valve_position = :sbzt) AND (NULLIF(CAST(:sbcj AS CHAR), '') IS NULL OR t6.factory_code = :sbcj));
