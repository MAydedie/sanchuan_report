WITH report_detail AS (
SELECT DISTINCT t2.client_no AS `户号`,
       t2.client_name AS `户名`,
       t2.address AS `地址`,
       t1.card_no AS `旧卡号`,
       t3.algorithm_name AS `用水类别`,
       30 AS `手续费`,
       t1.created_date AS `补卡时间`,
       t9.real_name AS `操作员`,
       t1.remark AS `补卡备注`
FROM `db_yzl2_tenant_851315`.`tb_card_record` AS `t1`
INNER JOIN `db_yzl2_tenant_851315`.`tb_arc_client_info` AS `t2` ON t1.client_no = t2.client_no
INNER JOIN `db_yzl2_tenant_851315`.`tb_arc_client_price` AS `t4` ON t4.client_no = t2.client_no
INNER JOIN `db_yzl2_tenant_851315`.`tb_alg_fee_price` AS `t3` ON t3.algorithm_no = t4.algorithm_no
INNER JOIN `db_user_center`.`tb_sys_user` AS `t9` ON t9.id = t1.created_by
WHERE `t1`.`busi_type` = 3
  AND `t1`.`created_date` BETWEEN :st_date AND :end_date
  AND `t3`.`algorithm_name` <> '低保水费'
  AND ((NULLIF(CAST(:address AS CHAR), '') IS NULL OR t2.address = :address) AND (NULLIF(CAST(:hh AS CHAR), '') IS NULL OR t2.client_no = :hh) AND (NULLIF(CAST(:czy AS CHAR), '') IS NULL OR t1.created_by = :czy) AND (NULLIF(CAST(:yslx AS CHAR), '') IS NULL OR t2.water_model = :yslx))
)
SELECT d.`户号` AS `户号`, d.`户名` AS `户名`, d.`地址` AS `地址`, d.`旧卡号` AS `旧卡号`, d.`用水类别` AS `用水类别`, d.`手续费` AS `手续费`, d.`补卡时间` AS `补卡时间`, d.`操作员` AS `操作员`, d.`补卡备注` AS `补卡备注`
FROM report_detail AS d
UNION ALL
SELECT '合计' AS `户号`, '' AS `户名`, '' AS `地址`, '' AS `旧卡号`, '' AS `用水类别`, SUM(d.`手续费`) AS `手续费`, '' AS `补卡时间`, COUNT(*) AS `操作员`, '' AS `补卡备注`
FROM report_detail AS d;
