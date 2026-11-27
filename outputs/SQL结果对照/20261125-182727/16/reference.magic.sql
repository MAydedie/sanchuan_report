WITH dict_chargeWay AS (
    SELECT DISTINCT dict_value_actual, dict_value_display
    FROM tb_sys_dict_value
    WHERE dict_no='chargeWay'
),
dict_meterType AS (
    SELECT DISTINCT dict_value_actual AS OPT_CODE, dict_value_display AS OPT_NAME
    FROM tb_sys_dict_value
    WHERE dict_no='meter_type'
),
invoice_data AS (
        -- 开票信息预查，只查区间内已开票流水号
    select t2.jr_serialid AS serial_no
    from tb_daily_chg t2
    where exists(
    select 1
    from tb_invoice_print_detail t1
    inner JOIN tb_invoice_print_record t3 ON t1.print_id = t3.id
    where t1.correlation_no = t2.jr_serialid
      and t3.invoice_state = 2
      and t3.created_date between #{st_date} and #{end_date}
    )
    group by 1

    UNION ALL

    select t2.trade_no AS serial_no
    from tb_card_record t2
    where exists(
    select 1
    from tb_invoice_print_detail t1
    inner JOIN tb_invoice_print_record t3 ON t1.print_id = t3.id
    where t1.correlation_no = t2.trade_no
      and t3.invoice_state = 2
      and t3.created_date between #{st_date} and #{end_date}
    )
    group by 1
),
base AS (
    -- 第一部分：tb_daily_chg 预存数据
    SELECT 
        t13.OPT_NAME AS 水表类型,
        t1.jr_serialid AS 流水号,
        t2.client_no AS 户号,
        t2.client_name AS 户名,
        t4.mobile_phone AS 手机号,
        t2.address_full AS 地址,
        t1.created_date AS 缴费日期,
        '预存' AS 缴费类型,
        CASE WHEN t14.pregathering_type = 'YCTF' THEN -t1.jr_trans_money_out ELSE t1.jr_trans_money_in END AS 实收金额,
        t1.jr_trans_money_in,
        CASE WHEN t1.settle_way = 'RT' THEN t1.jr_trans_money_in - t1.jr_trans_money_out ELSE t1.jr_trans_money_in END AS money_in,
        0 AS 找零金额,
        t2.meter_no AS 表身号,
        t6.algorithm_name AS 用水类别,
        t14.last_balance AS 上期余额,
        t14.curr_balance AS 本期余额,
        t5.dict_value_display AS 结算方式,
        CASE WHEN t1.settle_way <> 'XJ' THEN t1.jr_serialid ELSE '' END AS 第三方流水,
        CASE WHEN t1.settle_way = 'XJ' THEN 0 ELSE IFNULL(t1.jr_trans_money_in,0)*0.002 END AS 第三方提现手续费,
        CASE WHEN t1.settle_way = 'XJ' THEN 0 ELSE IFNULL(t1.jr_trans_money_in,0)*0.998 END AS 第三方提现金额,
        CASE WHEN t1.settle_way = 'RT' THEN '退费' ELSE '未退费' END AS 退费状态,
        IF(inv.serial_no IS NOT NULL,'已开票','未开票') AS 票据状态,
        t9.real_name AS 收费员
    FROM tb_daily_chg t1 
    LEFT JOIN tb_pregathering_detail t14 ON t14.jr_serialid = t1.jr_serialid 
    LEFT JOIN (select client_no,address_full,client_name,consumer_no,book_no,meter_no,ltdno from tb_arc_client_info union all select client_no,address_full,client_name,consumer_no,book_no,meter_no,ltdno from tb_arc_client_info_cancel) t2 ON t2.client_no = t14.client_no 
    LEFT JOIN tb_arc_client_price t3 ON t2.client_no = t3.client_no 
    LEFT JOIN tb_arc_consumer_info t4 ON t4.consumer_no = t2.consumer_no 
    LEFT JOIN dict_chargeWay t5 ON t5.dict_value_actual = t1.charge_way
    LEFT JOIN tb_alg_fee_price t6 ON t6.algorithm_no = t3.algorithm_no AND t6.deleted = 0 AND (t6.end_date > NOW() OR t6.end_date IS NULL)
    LEFT JOIN db_user_center.tb_sys_user t9 ON t9.id = t14.charge_worker
    LEFT JOIN tb_base_meter t12 ON t2.meter_no = t12.meter_no 
    LEFT JOIN tb_base_meter_type t11 ON t11.type_no = t12.type_no AND t11.deleted = 0
    LEFT JOIN dict_meterType t13 ON t11.meter_type = t13.OPT_CODE
    LEFT JOIN invoice_data inv ON inv.serial_no = t1.jr_serialid
    WHERE t1.deal_type <> 5
    --   AND t1.jr_paybill_count = 0
      AND t1.jr_serialid <> '62119354363904'
      AND t1.created_date between #{st_date} and #{end_date}
      AND t14.pregathering_type NOT IN ('ZJ','ZSZJ','ZYETF','ZYECR','YEDK')
      AND t9.real_name <> 'admin'
      AND t14.tunerecord IS NULL
      AND IFNULL(t14.remark,'存') NOT LIKE '%旧表透支%'
      AND t1.deal_type <> '3'
      and t11.meter_type <> 'PC'
      and t1.jr_trans_money_in <> 0
?{pq != null && pq != '',and t2.ltdno = #{pq}}
?{sfy != null && sfy != '',and t14.charge_worker = #{sfy}}
?{skh != null && skh != '',and t1.card_no = #{skh}}
?{hh != null && hh != '',and t2.client_no = #{hh}}
?{hm != null && hm != '',and t2.client_name = #{hm}}
?{jfqd != null && jfqd != '',and t14.bill_charge_way = #{jfqd}}
?{ysxz != null && ysxz != '',and t6.algorithm_no = #{ysxz}}
?{bc != null && bc != '',and t2.book_no = #{bc}}
?{zffs != null && zffs != '',and t5.dict_value_actual = #{zffs}}
?{sbcj != null && sbcj != '',and t11.factory_code = #{sbcj}}
?{sblx != null && sblx != '',and t11.meter_type = #{sblx}}

    UNION ALL

    -- 第二部分 tb_card_record 预存
    SELECT 
        t13.OPT_NAME AS 水表类型,
        t1.trade_no AS 流水号,
        t2.client_no AS 户号,
        t2.client_name AS 户名,
        t4.mobile_phone AS 手机号,
        t2.address_full AS 地址,
        t1.buy_date AS 缴费日期,
        '预存' AS 缴费类型,
        t1.amount AS 实收金额,
        t1.amount,
        CASE WHEN t1.settle_way = 'RT' THEN t1.amount - t1.give_change ELSE t1.amount END AS money_in,
        0 AS 找零金额,
        t14.meter_no AS 表身号,
        t6.algorithm_name AS 用水类别,
        t14.jr_last_balance AS 上期余额,
        t14.jr_curr_balance AS 本期余额,
        t5.dict_value_display AS 结算方式,
        CASE WHEN t1.settle_way <> 'XJ' THEN t1.trade_no ELSE '' END AS 第三方流水,
        CASE WHEN t1.settle_way = 'XJ' THEN 0 ELSE IFNULL(t1.amount,0)*0.002 END AS 第三方提现手续费,
        CASE WHEN t1.settle_way = 'XJ' THEN 0 ELSE IFNULL(t1.amount,0)*0.998 END AS 第三方提现金额,
        CASE WHEN t1.settle_way = 'RT' THEN '退费' ELSE '未退费' END AS 退费状态,
        IF(inv.serial_no IS NOT NULL,'已开票','未开票') AS 票据状态,
        t9.real_name AS 收费员
    FROM tb_card_record t1 
    JOIN tb_fee_info t14 ON t14.fee_id = t1.fee_id 
    JOIN (select client_no,address_full,client_name,consumer_no,book_no,meter_no,ltdno from tb_arc_client_info union all select client_no,address_full,client_name,consumer_no,book_no,meter_no,ltdno from tb_arc_client_info_cancel) t2 ON t2.client_no = t1.client_no 
    JOIN tb_arc_client_price t3 ON t2.client_no = t3.client_no 
    JOIN tb_arc_consumer_info t4 ON t4.consumer_no = t2.consumer_no 
    LEFT JOIN dict_chargeWay t5 ON t5.dict_value_actual = t14.bill_charge_way
    LEFT JOIN tb_alg_fee_price t6 ON t6.algorithm_no = t3.algorithm_no AND t6.deleted = 0 AND (t6.end_date > NOW() OR t6.end_date IS NULL)
    LEFT JOIN db_user_center.tb_sys_user t9 ON t9.id = t1.charge_worker
    LEFT JOIN tb_base_meter t12 ON t14.meter_no = t12.meter_no 
    LEFT JOIN tb_base_meter_type t11 ON t11.type_no = t12.type_no AND t11.deleted = 0
    LEFT JOIN dict_meterType t13 ON t11.meter_type = t13.OPT_CODE
    LEFT JOIN invoice_data inv ON inv.serial_no = t1.trade_no
    WHERE t1.buy_date between #{st_date} and #{end_date}
      AND t14.fee_code IS NULL
      AND t9.real_name <> 'admin'
      and t11.meter_type = 'PC'
?{pq != null && pq != '',and t2.ltdno = #{pq}}
?{sfy != null && sfy != '',and t1.charge_worker = #{sfy}}
?{skh != null && skh != '',and t1.card_no = #{skh}}
?{hh != null && hh != '',and t2.client_no = #{hh}}
?{hm != null && hm != '',and t2.client_name = #{hm}}
?{jfqd != null && jfqd != '',and t14.bill_charge_way = #{jfqd}}
?{ysxz != null && ysxz != '',and t6.algorithm_no = #{ysxz}}
?{bc != null && bc != '',and t2.book_no = #{bc}}
?{zffs != null && zffs != '',and t5.dict_value_actual = #{zffs}}
?{sbcj != null && sbcj != '',and t11.factory_code = #{sbcj}}
?{sblx != null && sblx != '',and t11.meter_type = #{sblx}}


union all

  SELECT 
        t13.OPT_NAME AS 水表类型,
        t1.jr_serialid AS 流水号,
        t2.client_no AS 户号,
        t2.client_name AS 户名,
        t4.mobile_phone AS 手机号,
        t2.address_full AS 地址,
        t1.created_date AS 缴费日期,
        '预存' AS 缴费类型,
        CASE WHEN t14.pregathering_type = 'YCTF' THEN -t1.jr_trans_money_out ELSE t1.jr_trans_money_in END AS 实收金额,
        t1.jr_trans_money_in,
        CASE WHEN t1.settle_way = 'RT' THEN t1.jr_trans_money_in - t1.jr_trans_money_out ELSE t1.jr_trans_money_in END AS money_in,
        0 AS 找零金额,
        t2.meter_no AS 表身号,
        t6.algorithm_name AS 用水类别,
        t14.last_balance AS 上期余额,
        t14.curr_balance AS 本期余额,
        t5.dict_value_display AS 结算方式,
        CASE WHEN t1.settle_way <> 'XJ' THEN t1.jr_serialid ELSE '' END AS 第三方流水,
        CASE WHEN t1.settle_way = 'XJ' THEN 0 ELSE IFNULL(t1.jr_trans_money_in,0)*0.002 END AS 第三方提现手续费,
        CASE WHEN t1.settle_way = 'XJ' THEN 0 ELSE IFNULL(t1.jr_trans_money_in,0)*0.998 END AS 第三方提现金额,
        CASE WHEN t1.settle_way = 'RT' THEN '退费' ELSE '未退费' END AS 退费状态,
        IF(inv.serial_no IS NOT NULL,'已开票','未开票') AS 票据状态,
        t9.real_name AS 收费员
    FROM tb_daily_chg t1 
    LEFT JOIN tb_pregathering_detail t14 ON t14.jr_serialid = t1.jr_serialid 
    LEFT JOIN (select client_no,address_full,client_name,consumer_no,book_no,meter_no,ltdno from tb_arc_client_info union all select client_no,address_full,client_name,consumer_no,book_no,meter_no,ltdno from tb_arc_client_info_cancel) t2 ON t2.client_no = t14.client_no 
    LEFT JOIN tb_arc_client_price t3 ON t2.client_no = t3.client_no 
    LEFT JOIN tb_arc_consumer_info t4 ON t4.consumer_no = t2.consumer_no 
    LEFT JOIN dict_chargeWay t5 ON t5.dict_value_actual = t1.charge_way
    LEFT JOIN tb_alg_fee_price t6 ON t6.algorithm_no = t3.algorithm_no AND t6.deleted = 0 AND (t6.end_date > NOW() OR t6.end_date IS NULL)
    LEFT JOIN db_user_center.tb_sys_user t9 ON t9.id = t14.charge_worker
    LEFT JOIN tb_base_meter t12 ON t2.meter_no = t12.meter_no 
    LEFT JOIN tb_base_meter_type t11 ON t11.type_no = t12.type_no AND t11.deleted = 0
    LEFT JOIN dict_meterType t13 ON t11.meter_type = t13.OPT_CODE
    LEFT JOIN invoice_data inv ON inv.serial_no = t1.jr_serialid
    WHERE t1.deal_type <> 5
    --   AND t1.jr_paybill_count = 0
      AND t1.jr_serialid <> '62119354363904'
      AND t1.created_date between #{st_date} and #{end_date}
      AND t14.pregathering_type NOT IN ('ZJ','ZSZJ','ZYETF','ZYECR','YEDK')
      AND t9.real_name <> 'admin'
      AND t14.tunerecord IS NULL
      AND IFNULL(t14.remark,'存') NOT LIKE '%旧表透支%'
      AND t1.deal_type <> '3'
      and t11.meter_type = 'PC'
      and t1.jr_trans_money_in <> 0
      -- and t2.client_no in ('001006896','001041120','001051172','002002109','001030669','001026120','002000064','001078056','001079668')
      and t1.jr_serialid in ('63800491263232_001006896','63812287743232_001041120','63833909642496_001051172','63864439194880_002002109','63864703173888_001030669','	63905923482880_001026120','63925077558528_002000064','63933567354112_001078056','63956697629953_001079668')
?{pq != null && pq != '',and t2.ltdno = #{pq}}
?{sfy != null && sfy != '',and t14.charge_worker = #{sfy}}
?{skh != null && skh != '',and t1.card_no = #{skh}}
?{hh != null && hh != '',and t2.client_no = #{hh}}
?{hm != null && hm != '',and t2.client_name = #{hm}}
?{jfqd != null && jfqd != '',and t14.bill_charge_way = #{jfqd}}
?{ysxz != null && ysxz != '',and t6.algorithm_no = #{ysxz}}
?{bc != null && bc != '',and t2.book_no = #{bc}}
?{zffs != null && zffs != '',and t5.dict_value_actual = #{zffs}}
?{sbcj != null && sbcj != '',and t11.factory_code = #{sbcj}}
?{sblx != null && sblx != '',and t11.meter_type = #{sblx}}
)
SELECT 
    @row:=@row+1 AS seq,
    水表类型,
    流水号,
    户号,
    户名,
    手机号,
    地址,
    缴费日期,
    缴费类型,
    实收金额,
    money_in,
    找零金额,
    表身号,
    用水类别,
    上期余额,
    本期余额,
    结算方式,
    第三方流水,
    第三方提现手续费,
    第三方提现金额,
    退费状态,
    票据状态,
    收费员
FROM base, (SELECT @row:=0) AS init
UNION ALL
SELECT 
    '合计' AS seq,
    '合计' AS 水表类型,
    '' AS 流水号,
    '' AS 户号,
    '' AS 户名,
    '' AS 手机号,
    '' AS 地址,
    '' AS 缴费日期,
    '' AS 缴费类型,
    SUM(实收金额),
    SUM(money_in),
    SUM(找零金额),
    '' AS 表身号,
    '' AS 用水类别,
    SUM(上期余额),
    SUM(本期余额),
    '' AS 结算方式,
    '' AS 第三方流水,
    ROUND(SUM(第三方提现手续费),2),
    ROUND(SUM(第三方提现金额),2),
    '' AS 退费状态,
    '' AS 票据状态,
    '' AS 收费员
FROM base
