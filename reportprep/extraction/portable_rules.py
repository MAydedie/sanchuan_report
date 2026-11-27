"""Compile reviewed atomic business rules from the approved training sources.

Run offline: python -m reportprep.extraction.portable_rules --output data/portable_rules.json
Requirements are concepts separated by spaces (AND), with "|" indicating alternatives.
Stored report identifiers are used for citation during compilation only. Retrieval
does not see the report text, title, ground-truth SQL blocks, or a report-level plan.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

TRAINING = {"02", "03", "04", "05", "06", "08", "11", "14", "15", "16", "17"}
ROOT = Path(__file__).resolve().parents[2] / "data"

CONCEPTS = {
    "tier": r"阶梯|分档|[一二三123](?:级|档)(?:至|到|到第|至第)[一二三123](?:档|级)|[一1](?:到|至|[-~～])[三3]档|[一1]、[二2]、[三3][档级]|高低档",
    "bill": r"账单|帐单|每期水费|费用单|应收水费",
    "water": r"水量|用水量|吨数|立方米|多少水|用了多少",
    "money": r"水量费|水费|金额|多少钱|各多少钱|费用",
    "subtotal": r"小计|分档合计|三档合计",
    "total": r"合计|总计|加总|总数|总额|总和",
    "account": r"余额|欠费|账户结余|账上[的余]?钱|户账|帐户余款",
    "change_balance": r"余额(?:修改|变更|调整)|修改余额|调账|ZSZJ",
    "threshold": r"小于|低于|少于|不足|余额上限|低余额|负余额",
    "profile": r"户号|户名|地址|客户档案|用户档案|立户|客户信息|逐户|每户|按户|单户|客户基础",
    "new_account": r"立户|开户|建档日期|建户",
    "price": r"水价|算法名称|用水类别|价格名称|价格方案",
    "category": r"用水性质|性质分组|性质类别",
    "status": r"用户状态|户档状态|用户档案状态|账户状态",
    "meter_status": r"水表状态|表具状态|阀位|阀门状态",
    "meter": r"表身号|表具|水表编号|表具编号",
    "receipt": r"通知单|缴费通知|水费通知",
    "reading": r"抄表|抄见|底数|起止读数",
    "feesplit": r"水资源|污价|污水|污水费|费项|三项|分项",
    "staff_reader": r"抄表员|抄表人",
    "staff_cashier": r"收费员|收费人|收款人|收款员",
    "staff_operator": r"操作员|操作人|经办人|办理人员|经办人员|谁办理",
    "staff_applicant": r"申请人|谁申请|申请人员",
    "card": r"(?<!非)卡表|IC\s*卡|卡式水表|预付费卡",
    "replace_meter": r"换(?:过|了)?表|更换(?:水|旧)?表|换装水表|表具更换",
    "card_reissue": r"补卡|补(?:办|发)(?:一张)?(?:水|用水|IC)?卡|(?:用水卡|水卡|卡片)补(?:办|发)|补办旧卡",
    "charge_fee": r"手续费|工本费|补卡费",
    "old_card": r"旧卡|原卡号|旧的卡号",
    "payment": r"缴费|交费|实收|收费流水|收款流水|预存|充值",
    "prepay": r"预存|预收款|非卡表|水表缴费",
    "topup": r"(?<!非)卡表(?:充值|交费|缴费)|购水充值|充卡",
    "invoice": r"开票|发票|票据|税额|不含税|免税",
    "tax": r"税额|不含税|含税",
    "withdraw": r"第三方提现|提现手续费|提现金额",
    "refund": r"退费|退款",
    "branch": r"分公司|营业所",
    "zone": r"片区|区域|营业区域",
    "book": r"表册|抄表册",
    "date": r"日期|时间|区间|期间|从.+到|月初|月末|本月|今年|上月|今天|起止",
    "end_plus_day": r"结束(?:日|日期|时间).{0,4}(?:加|后延)(?:一|1)天|次日",
    "dedup": r"去重|去重复|不重复",
    "distinct_changed": r"按(?:户号|客户|用户|表号|卡号|日期|流水号)(?:唯一|单列|单独)?去重",
    "period_group": r"按(?:自然)?(?:月|日|年|周|季度)(?:份|度)?(?:分组|汇总|计算|统计|小计)|每(?:个)?月(?:的|分组|汇总|计算|统计)",
    "historical": r"原口径|原版|原表口径|沿用原|历史报表口径",
    "current": r"当前|实时|现在|此刻|目前",
    "frozen": r"冻结|可动用",
    "actual_date": r"实际.{0,4}(?:换表|发生).{0,2}(?:日期|日)|发生日|审批|审核|通过日",
    "bill_grain": r"每张账单|每期|各期|按账单|逐单|逐笔账单|分期账单",
}

# Scopes for one physical entry at a time, not a report retrieval index.
# Equal table names may have distinct business roles.
ANCHORS = {
    "02": [("bill|tier", "费用账单"), ("tier water|money", "阶梯计费用量明细")],
    "03": [("profile", "客户档案"), ("account", "账户余额")],
    "04": [
        ("receipt|reading", "抄表记录"),
        ("receipt", "通知单账单"),
        ("receipt feesplit", "按费项拆分的明细"),
    ],
    "05": [("change_balance", "预收款变动流水"), ("change_balance", "第二类余额调整流水")],
    "06": [("card replace_meter", "卡表换表流水"), ("card replace_meter", "卡表客户范围")],
    "08": [("payment invoice", "收费流水"), ("payment invoice", "收费明细"), ("invoice", "开票明细")],
    "11": [
        ("category profile", "客户用水性质"),
        ("category staff_cashier", "收到账单"),
        ("category water|feesplit", "分费项水量与金额"),
    ],
    "14": [("new_account", "立户档案")],
    "15": [("prepay", "水表预存流水"), ("topup", "卡表充值流水")],
    "16": [
        ("payment withdraw|refund", "收费或退费明细"),
        ("payment prepay", "预收入账流水"),
        ("topup withdraw", "充值流水"),
        ("topup account", "充值账务"),
    ],
    "17": [("card_reissue", "补卡业务流水")],
}

# Each position corresponds to one independently reviewed relationship in a card.
# Scope is determined by the business event and the role to resolve together.
RELATIONS = {
    "02": ["tier", "tier", "zone book"],
    "03": ["account profile", "meter_status"],
    "04": ["receipt|reading bill|receipt", "receipt feesplit", "staff_reader"],
    "05": ["change_balance staff_operator|staff_cashier", "change_balance staff_operator|staff_cashier"],
    "06": ["card replace_meter", "card replace_meter staff_applicant"],
    "08": ["invoice water", "invoice payment"],
    "11": ["category staff_cashier", "category", "category branch|zone"],
    "14": ["profile price", "category profile", "status profile"],
    "15": ["prepay account", "topup account"],
    "16": [
        "prepay withdraw|refund",
        "topup refund|withdraw",
        "prepay staff_cashier",
        "topup staff_cashier",
        "payment invoice",
    ],
    "17": ["card_reissue profile", "card_reissue price", "card_reissue price", "card_reissue staff_operator"],
}

# Additional reviewed edges with SQL source lines. These only join two named
# physical entities; there is no rule to replay a set of edges as a unit.
# cid, first/last evidence line, semantic scope, left/right endpoints, kind, purpose.
EDGES = [
    (
        "02",
        131,
        133,
        "tier",
        "tb_fee_info.fee_id+ltdno",
        "tb_water_info.fee_id+ltdno",
        "inner",
        "在阶梯账务中按账单号与分公司限定用水资料",
    ),
    (
        "02",
        131,
        135,
        "bill|tier profile",
        "tb_fee_info.client_no+ltdno",
        "tb_arc_client_info.client_no+ltdno",
        "left",
        "账单按本公司户号补客户档案",
    ),
    (
        "02",
        135,
        136,
        "profile|tier book|zone",
        "tb_arc_client_info.book_no+ltdno",
        "tb_cpd_book.book_no+ltdno",
        "left",
        "按相同公司限定表册编号",
    ),
    (
        "06",
        131,
        133,
        "card replace_meter profile",
        "tb_card_record.client_no",
        "tb_arc_client_info.client_no",
        "left",
        "卡表换表流水补客户档案",
    ),
    (
        "06",
        133,
        134,
        "card replace_meter price",
        "tb_arc_client_info.client_no",
        "tb_arc_client_price.client_no",
        "left",
        "卡表换表的客户价格候选",
    ),
    (
        "06",
        134,
        135,
        "card replace_meter price",
        "tb_arc_client_price.algorithm_no",
        "tb_alg_fee_price.algorithm_no",
        "left",
        "按卡表客户算法展示水价名称",
    ),
    (
        "14",
        158,
        159,
        "profile price",
        "tb_arc_client_price.algorithm_no",
        "tb_alg_fee_price.algorithm_no",
        "left",
        "主用水价方案连接价格定义",
    ),
]

# The action captures one decision, not a historical query plan. Scope boundaries
# and origin stay attached even when the measure is reused with a different grain.
# (source, lines, concepts, tables, op, action, guard[, excluded concepts])
MEASURES = [
    (
        "02",
        (124, 129),
        "tier water",
        "tb_water_detail tb_alg_step_fee_method_define",
        "conditional_sum",
        "按已命中的档位分别汇总 charge_water，NULL 水量按 0。",
        "目标分组来自当前需求，不能默认按片区／表册。",
    ),
    (
        "02",
        (125, 129),
        "tier money",
        "tb_water_detail tb_alg_step_fee_method_define",
        "conditional_sum",
        "按已命中的档位分别汇总 item1_money，NULL 水费按 0。",
        "仅此阶梯水费组成；不要用总费用 money 替代。",
    ),
    (
        "02",
        (124, 130),
        "tier",
        "tb_alg_step_fee_method_define",
        "coalesce",
        "命中算法定义后，step_order 为 NULL 时按第 1 档。",
        "未命中阶梯算法定义与命中后档位为空是两种情形。",
    ),
    (
        "02",
        (124, 130),
        "tier subtotal",
        "tb_water_detail tb_alg_step_fee_method_define",
        "conditional_sum",
        "小计仅对第 1、2、3 档的 item1_money 求和。",
        "要求增加其他档位的业务需重新确认。",
    ),
    (
        "02",
        (138, 139),
        "tier date",
        "tb_fee_info",
        "time_window",
        "阶梯用量的业务时间候选是费用账单 fee_date。",
        "上下界及结束日是否延展由当前条件确定。",
    ),
    (
        "02",
        (138, 139),
        "tier zone book end_plus_day",
        "tb_fee_info",
        "time_window",
        "区域表册阶梯历史采用包含两端的 BETWEEN 开始日和结束日加 1 天。",
        "仅需求明确该边界时可采用。",
        "bill_grain",
    ),
    (
        "02",
        (144, 146),
        "tier book zone",
        "tb_cpd_book tb_cpd_area",
        "group",
        "若要求按片区和表册分组，使用 area_no、book_no。",
        "逐户或逐账单不是该分组。",
        "bill_grain",
    ),
    (
        "03",
        (128, 134),
        "account",
        "tb_arc_customer_info",
        "project",
        "客户预收账户的 balance 是档案报表余额候选。",
        "余额、可用余额的同义程度受场景限制。冻结额与可动用金额需按新需求核对。",
        "change_balance prepay topup",
    ),
    (
        "03",
        (145, 149),
        "account threshold",
        "tb_arc_customer_info",
        "filter",
        "余额上限查询可用 balance < 阈值，参数未提供时原表不追加该筛选。",
        "若请求指定了负数、下限或不同符号，应按新请求判断。",
    ),
    (
        "03",
        (134, 141),
        "meter_status",
        "tb_base_meter tb_sys_dict_value",
        "lookup",
        "阀位 valve_position 按字典 wm_valve_position 显示状态。",
        "用于阀位状态，不能替代所有表具生命周期状态。",
    ),
    (
        "04",
        (157, 171),
        "receipt feesplit",
        "tb_fee_detail",
        "conditional_sum",
        "通知单的三类费项按 fee_id 分组，以 item_no=1/2/3 区分，各项金额为 money+bill_latefee-charge_money 的条件和。",
        "按费用编号合并分项后再按需求展示，不能推广为所有水费定义。",
    ),
    (
        "04",
        (150, 151),
        "receipt reading",
        "tb_cpd_copy_data",
        "order",
        "通知单合格抄表记录按 this_copy_date 排序。",
        "历史通知的抄表顺序，按账单周期等新要求另行确定。",
    ),
    (
        "05",
        (152, 162),
        "change_balance date",
        "tb_pregathering_detail",
        "time_window",
        "预收款余额修改流水按 settle_date 限定时间。",
        "仅预收款变动分支，不能放到账户余额快照。",
    ),
    (
        "05",
        (152, 158),
        "change_balance",
        "tb_pregathering_detail",
        "filter",
        "余额修改预收流水采用 pregathering_type='ZSZJ'。",
        "余额查询本身不能据此引入变动流水。",
    ),
    (
        "05",
        (173, 179),
        "change_balance",
        "tmp_donation_info",
        "filter",
        "另一类余额变动流水同样以 pregathering_type='ZSZJ' 识别。",
        "需要来源覆盖该变动分支，金额不可在合并前跨分支重复累加。",
    ),
    (
        "06",
        (137, 140),
        "card replace_meter",
        "tb_card_record",
        "filter",
        "卡表换表流水用 busi_type=4 识别，换表类型有参数时再按 change_type 过滤。",
        "仅卡表换表流水，不用于所有换表单。",
    ),
    (
        "06",
        (128, 139),
        "card replace_meter date",
        "tb_card_record",
        "time_window",
        "历史卡表换表用记录创建时间 created_date 筛选。",
        "创建时间与实际更换、审批通过时间的等价性未经证实。",
        "actual_date",
    ),
    (
        "08",
        (172, 185),
        "invoice payment",
        "tb_invoice_print_detail",
        "group",
        "开票明细先按 print_id 与 correlation_no 分组，再挂收费流水。",
        "不保证每笔收费只对应一张发票。",
    ),
    (
        "08",
        (175, 181),
        "invoice tax",
        "tb_invoice_print_detail tb_alg_fee_makeup_define",
        "derive",
        "原开票分组以 money-money/(1+tax_ratio/100) 提取税额，组内取 MAX 并保留两位。",
        "仅适用该含税金额与税率定义。",
    ),
    (
        "08",
        (179, 185),
        "invoice water",
        "tb_fee_info",
        "sum",
        "按开票分组对账单 chgwater 求和。",
        "与账单阶梯水量不是同一度量。",
    ),
    (
        "11",
        (156, 163),
        "category feesplit",
        "tb_water_detail",
        "conditional_sum",
        "用水性质统计中对 item1_money、item2_money、item3_money 分别求和，对应水费、污水费、水资源费。",
        "各金额字段需与当前价目组成核对。",
    ),
    (
        "14",
        (145, 168),
        "new_account date",
        "tb_arc_client_info",
        "time_window",
        "立户时间按 open_account_date 筛选。",
        "档案创建时间与立户日期分开。",
    ),
    (
        "14",
        (150, 159),
        "price profile",
        "tb_arc_client_price tb_alg_fee_price",
        "lookup",
        "用户主用水价来自 major_port=1 的客户算法再取价格表 price。",
        "按历史时期或多套价格查询需重新核定有效区间和主用限制。",
    ),
    (
        "15",
        (177, 185),
        "topup payment",
        "tb_card_record",
        "project",
        "卡表充值实收金额候选为 amount。",
        "只用于对应充值分支；退费与找零另核。",
        "refund",
    ),
    (
        "15",
        (194, 201),
        "topup date",
        "tb_card_record",
        "time_window",
        "历史单户卡表缴费筛 created_date 并要求 buy_date 非空。",
        "不得将建账时间直接替代其他分支业务日期。",
    ),
    (
        "16",
        (250, 262),
        "refund prepay",
        "tb_daily_chg tb_pregathering_detail",
        "derive",
        "预收分支的 YCTF 取负的 jr_trans_money_out，其他取 jr_trans_money_in。",
        "原分支限定；其他退费类型和卡表退费另核。",
    ),
    (
        "16",
        (269, 271),
        "withdraw prepay",
        "tb_daily_chg",
        "derive",
        "预存提现分支现金手续费为零，其余用 IFNULL(jr_trans_money_in,0) × 0.002。",
        "需核实本次渠道与费率；不能用作补卡手续费。",
    ),
    (
        "16",
        (331, 333),
        "withdraw topup",
        "tb_card_record",
        "derive",
        "卡表提现分支现金手续费为零，其余用 IFNULL(amount,0) × 0.002。",
        "原卡表提现分支适用。",
    ),
    (
        "16",
        (473, 475),
        "withdraw total",
        "tb_daily_chg tb_card_record",
        "sum",
        "两项提现指标各在汇总层求和后 ROUND 到两位。",
        "不能改成对每条手续费先行舍入。",
    ),
    (
        "17",
        (156, 163),
        "card_reissue",
        "tb_card_record",
        "filter",
        "补卡事件的流水类型为 busi_type=3。",
        "仅补卡；换表、售卡、充值等其他卡业务不得沿用。",
    ),
    (
        "17",
        (150, 156),
        "card_reissue old_card",
        "tb_card_record",
        "project",
        "补卡明细的旧卡号取 card_no。",
        "不要取当前客户的最新卡号。",
    ),
    (
        "17",
        (152, 162),
        "card_reissue date",
        "tb_card_record",
        "time_window",
        "补卡事件使用 created_date；原区间是原始起止值。",
        "其他业务时间或不同日界不继承。",
        "actual_date",
    ),
    (
        "17",
        (147, 155),
        "card_reissue charge_fee historical",
        "tb_card_record",
        "literal",
        "保留原报表口径时，每个去重后补卡展示明细的手续费为 30 元。",
        "原口径且计费基数相同；显式新单价、每月费或其他费种须另算。",
    ),
    (
        "17",
        (145, 155),
        "card_reissue dedup|historical",
        "tb_card_record",
        "distinct",
        "历史补卡按九项展示字段整行 DISTINCT。",
        "改变输出列可能改变去重后的笔数，不可简单 COUNT 流水行。",
        "distinct_changed",
    ),
    (
        "17",
        (170, 193),
        "card_reissue charge_fee total dedup|historical",
        "tb_card_record",
        "aggregate_append",
        "从同一去重明细分别计算 SUM(手续费) 和 COUNT(1)，再追加总计；空集 SUM 为 NULL、计数为 0。",
        "需要原明细及其总计且去重范围相同；仅求毛流水、按月统计或明确空集置零时另处理。",
        "distinct_changed period_group",
    ),
]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def compile_rules(directory=ROOT, exclude=()):
    directory = Path(directory)
    knowledge = read(directory / "knowledge.json")
    extracts = read(directory / "extraction_evidence.json")["cases"]
    physical = read(directory / "schema_catalog.json")["tables"]
    default_db = knowledge["context"]["default_database"]
    allowed = {default_db, knowledge["context"]["person_org_database"]}
    retained = TRAINING - set(exclude)
    if not retained or not set(exclude) <= TRAINING:
        raise ValueError("排除项需要属于训练集，并至少保留一个训练源")
    cases = {case["id"]: case for case in knowledge["cases"] if case["id"] in retained}
    if cases.keys() != retained:
        raise ValueError("训练案例来源不完整")
    documents = {}
    for cid, case in cases.items():
        source = directory / case["source"]
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != extracts[cid]["source_sha256"]:
            raise ValueError(f"来源文件指纹已变更 {cid}，请先重新核对规则")
        documents[cid] = raw.decode("utf-8-sig").splitlines()

    def fq(name):
        return name if "." in name else f"{default_db}.{name}"

    rules = []

    def add(cid, span, kind, label, scope, tables, guard, excludes="", **payload):
        groups = [group.split("|") for group in scope.split()]
        symbols = set(excludes.split()).union(*groups)
        if not symbols <= CONCEPTS.keys() or not groups:
            raise ValueError(f"无法识别的适用条件 {scope}")
        if not 0 < span[0] <= span[1] <= len(documents[cid]):
            raise ValueError(f"规则来源越界 {cid} {span}")
        names = [fq(t) for t in tables]
        if not set(names) <= physical.keys() or not {n.split(".")[0] for n in names} <= allowed:
            raise ValueError(f"规则包含未验证的表 {names}")
        documented = {t for b in cases[cid]["sql_blocks"] if "未用" not in b["role"] for t in b["tables"]}
        if not set(names) <= documented:
            raise ValueError(f"规则源文的活动 SQL 不支持表 {names}")
        data = dict(
            kind=kind,
            label=label,
            tables=names,
            requirements=groups,
            excludes=excludes.split(),
            guard=guard,
            **payload,
        )
        sig = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        ident = kind + "-" + hashlib.sha256(sig.encode()).hexdigest()[:14]
        data.update(id=ident, evidence=[{"source": cases[cid]["source"], "lines": list(span)}])
        rules.append(data)

    def relation(cid, span, scope, left, right, kind, purpose, guard):
        for side in (left, right):
            cols = side["column_or_key"].split("+")
            if not set(cols) <= physical[side["table"]]["columns"].keys():
                raise ValueError(f"关系端点无物理列 {side}")
        add(
            cid,
            span,
            "relation",
            purpose,
            scope,
            [left["table"], right["table"]],
            guard,
            left=left,
            right=right,
            join_kind=kind,
            purpose=purpose,
        )

    for cid, case in sorted(cases.items()):
        sql_blocks = [b for b in case["sql_blocks"] if "未用" not in b["role"]]
        for entry, (scope, label) in zip(case["entry_tables"], ANCHORS[cid], strict=True):
            source = next(b for b in sql_blocks if entry["table"] in b["tables"])
            # A source citation may span a query. No SQL text or other tables from that
            # query are attached to an individual anchor.
            add(
                cid,
                [source["start_line"], source["end_line"]],
                "anchor",
                label,
                scope,
                [entry["table"]],
                "作为当前业务对象的物理候选，尚需核定分支和行粒度。",
                role=label,
            )
        for hint, scope in zip(case["relation_hints"], RELATIONS[cid], strict=True):
            relation(
                cid,
                hint["source_lines"],
                scope,
                hint["from"],
                hint["to"],
                hint["kind"],
                hint["purpose"],
                "仅相应业务角色与两端实体均成立时可用；连接保留方向、租户限定与人员角色不可按同名表推断。",
            )
    for cid, first, last, scope, left, right, kind, purpose in EDGES:
        if cid in cases:
            sides = []
            for ref in (left, right):
                t, col = ref.split(".")
                sides.append({"table": fq(t), "column_or_key": col})
            relation(
                cid,
                (first, last),
                scope,
                *sides,
                kind,
                purpose,
                "来自指定业务口径；复合键的分公司限定不能省略。",
            )
    for cid, span, scope, tables, op, detail, guard, *excludes in MEASURES:
        if cid in cases:
            extra = (
                {"historical_rate": True}
                if op == "literal" or (op == "derive" and "withdraw" in scope)
                else {}
            )
            add(
                cid,
                span,
                "operation",
                detail,
                scope,
                tables.split(),
                guard,
                *excludes,
                op=op,
                detail=detail,
                **extra,
            )
    guards = []
    for item in knowledge["rules"]:
        if any(e["case"] in exclude for e in item["evidence"]):
            continue  # The combined prose may still describe the excluded source.
        citations = [
            {"source": cases[e["case"]]["source"], "lines": e["lines"]}
            for e in item["evidence"]
            if e["case"] in cases
        ]
        if citations:
            guards.append({**{k: item[k] for k in ("id", "when", "action", "guard")}, "evidence": citations})
    if len({r["id"] for r in rules}) != len(rules):
        raise AssertionError("存在重复原子，请合并证据")
    tags = {tag for r in rules for group in [*r["requirements"], r["excludes"]] for tag in group}
    return dict(
        format_version="1.0",
        default_database=default_db,
        allowed_databases=sorted(allowed),
        concept_patterns={k: v for k, v in CONCEPTS.items() if k in tags},
        guards=guards,
        rules=rules,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=ROOT / "portable_rules.json")
    parser.add_argument("--exclude-case", action="append", default=[])
    args = parser.parse_args()
    artifact = compile_rules(args.data, args.exclude_case)
    if args.exclude_case and args.output.resolve() == (args.data / "portable_rules.json").resolve():
        parser.error("留一试验需要指定独立输出文件")
    with NamedTemporaryFile("w", dir=args.output.parent, encoding="utf-8", delete=False) as stream:
        stage = Path(stream.name)
        try:
            json.dump(artifact, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            os.replace(stage, args.output)
        finally:
            stream.close()
            stage.unlink(missing_ok=True)
    print(f"{len(artifact['rules'])} 条原子规则，{len(artifact['guards'])} 条适用性说明")


if __name__ == "__main__":
    main()
