SELECT
	DATE_FORMAT( NOW(), '%Y-%m-%d' ) AS print_date,
	fi.client_no,
    fi.client_name,
	fi.client_address,
	wi.prevto,
	wi.thisto,
	wi.used_water,
    wi.charge_water,
	CASE WHEN fi.jr_serialid IS NULL OR fi.jr_serialid = '' THEN fi.bill_money + fi.bill_latefee ELSE 0 END AS money,
	IF(#{availableBalance} = 0,'',CONCAT('余额:',#{availableBalance})) AS remark,
	fi.fee_id,
    ai.balance,
    cd.copy_user
 FROM
	tb_cpd_copy_data cd
	INNER JOIN tb_arc_client_info ci ON cd.client_no = ci.client_no
	INNER JOIN tb_arc_customer_info ai ON ci.customer_no = ai.customer_no
	INNER JOIN tb_fee_info fi ON cd.fee_id = fi.fee_id
	INNER JOIN tb_water_info wi ON fi.fee_id = wi.fee_id 
WHERE
	cd.client_no = #{clientNo} 
	AND cd.copy_mark = 4
ORDER BY cd.this_copy_date
