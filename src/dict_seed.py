"""权威数据字典初始化脚本（幂等生成 schema/dictionary.json 与创世 schema/changelog.jsonl）。

所有字段、模型作用角色（implementation_role）与代码消费模块（consumed_by）均严格对照
src/schema.py、src/preprocess.py、src/queue_scenarios.py、src/milp_solver.py、
src/validator_des.py 与 src/strategy_eval.py 源码如实标注，绝不虚标。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pandas as pd

from src.dict_models import (
    validate_field_payload,
    validate_policy_payload,
    now_iso_cn,
)
from src.dict_store import DEFAULT_SCHEMA_DIR, REPO_ROOT, DictionaryStore


def _build_units() -> list[dict[str, Any]]:
    return [
        {"code": "CNY_YUAN", "label_cn": "元", "dimension": "currency", "to_base_multiplier": 1.0, "warning_hint": "单位为【元】，填写单价、筛选费或按天罚金时请勿按万元缩放"},
        {"code": "CNY_WAN", "label_cn": "万元", "dimension": "currency", "to_base_multiplier": 10000.0, "warning_hint": "⚠️ 注意：本列单位为【万元】（非元）！填错将导致营收或ROI偏差10,000倍"},
        {"code": "CALENDAR_DAYS", "label_cn": "自然日", "dimension": "time", "to_base_multiplier": 1.0, "warning_hint": "全系统统一自然日口径（含周末与节假日），勿混填工作日"},
        {"code": "YEARS", "label_cn": "年", "dimension": "time", "to_base_multiplier": 365.0, "warning_hint": "按自然年折算（1年=365自然日）"},
        {"code": "MONTHS", "label_cn": "月", "dimension": "time", "to_base_multiplier": 30.0, "warning_hint": "按30自然日/月折算"},
        {"code": "RATIO_0_1", "label_cn": "小数比例(0~1)", "dimension": "ratio", "to_base_multiplier": 1.0, "warning_hint": "请填小数（如 15% 填 0.15，95% 填 0.95），勿直接填 15 或 95"},
        {"code": "PERCENT_0_100", "label_cn": "百分比(%)", "dimension": "ratio", "to_base_multiplier": 0.01, "warning_hint": "输出展示百分比（如 88.3 表示 88.3%）"},
        {"code": "BASE_UOM", "label_cn": "基础计量单位", "dimension": "quantity", "to_base_multiplier": 1.0, "warning_hint": "必须与主数据表的 uom 基础单位完全一致"},
        {"code": "BASE_UOM_PER_DAY", "label_cn": "基础单位/自然日", "dimension": "quantity", "to_base_multiplier": 1.0, "warning_hint": "每日平均消耗或需求速率"},
        {"code": "SETS", "label_cn": "套/台", "dimension": "quantity", "to_base_multiplier": 1.0, "warning_hint": "最终成品计数单位"},
        {"code": "UNITS_COUNT", "label_cn": "台/个/批/次", "dimension": "capacity", "to_base_multiplier": 1.0, "warning_hint": "物理设备台数、缓冲点个数或拼罐容量单位"},
        {"code": "STORAGE_UOM", "label_cn": "库区容量单位", "dimension": "capacity", "to_base_multiplier": 1.0, "warning_hint": "必须与 05 库区表 capacity_uom 一致（如托/格位/洁净架位）"},
        {"code": "DIMENSIONLESS", "label_cn": "无量纲系数", "dimension": "none", "to_base_multiplier": 1.0, "warning_hint": "纯比值或无量纲系数"},
        {"code": "NONE", "label_cn": "文本/编码/无单位", "dimension": "none", "to_base_multiplier": 1.0, "warning_hint": ""},
    ]


def _build_enums() -> list[dict[str, Any]]:
    return [
        {"id": "enum.item_type", "name_cn": "物料层级类型", "values": [
            {"code": "FG", "label_cn": "最终成品", "description": "直接面向客户或发射任务交付的整机/单机"},
            {"code": "INT", "label_cn": "中间自制半成品", "description": "装配或加工过程中形成的部组件、PCBA或结构件"},
            {"code": "RAW", "label_cn": "外购原材料/元器件", "description": "底层采购的芯片、连接器、光学镜头、化工胶或金属毛坯"},
        ]},
        {"id": "enum.business_track", "name_cn": "所属业务轨道", "values": [
            {"code": "BATCH_CONSTELLATION", "label_cn": "商业星座脉动批产", "description": "高节拍、批量化星座配套业务（进入情景 A/B1/B2）"},
            {"code": "CUSTOM_HIGH_REL", "label_cn": "高可靠小批定制", "description": "宇航级单星/科研定制任务（仅进入情景 B1/B2，情景 A 自动剔除）"},
            {"code": "SHARED_PLATFORM", "label_cn": "跨轨共用平台件", "description": "经过质量兼容认可、同时服务批产与定制的底层/中层共用物料"},
        ]},
        {"id": "enum.quality_grade", "name_cn": "质量与抗辐射等级", "values": [
            {"code": "SPACE_RADHARD", "label_cn": "宇航抗辐射级", "description": "高等级宇航器件，严禁与工业 COTS 混入同一认证兼容组"},
            {"code": "MIL_HIGH_REL", "label_cn": "军品高可靠级", "description": "高可靠筛选级或军标级物料"},
            {"code": "COTS_SCREENED", "label_cn": "商业筛选级(COTS)", "description": "商业航天批产常用的工业/车规二次筛选级器件"},
            {"code": "MECH_STD", "label_cn": "标准结构/机械级", "description": "金属毛坯、机加工结构件"},
            {"code": "STD", "label_cn": "通用标准工业级", "description": "通用制造模型默认质量等级"},
        ]},
        {"id": "enum.fulfillment_mode", "name_cn": "交付策略模式", "values": [
            {"code": "MTS", "label_cn": "备库生产(MTS)", "description": "成品端强制设置现货库存缓冲区"},
            {"code": "MTO", "label_cn": "按单装配(MTO)", "description": "成品端禁囤库，依赖上游解耦点保障 CTT 交期"},
            {"code": "ETO", "label_cn": "按单设计定制(ETO)", "description": "宇航高可靠定制，成品及未冻结层严格零库存"},
            {"code": "NA", "label_cn": "非成品不适用", "description": "仅用于 INT/RAW 中间件与原材料"},
        ]},
        {"id": "enum.design_freeze_status", "name_cn": "技术状态冻结标志", "values": [
            {"code": "FROZEN", "label_cn": "技术已冻结", "description": "图纸与工艺定型，允许进入缓冲候选集"},
            {"code": "PENDING_ECN", "label_cn": "仍在改版/待ECN", "description": "存在工程变更风险，强制锁定为零库存轨"},
        ]},
        {"id": "enum.regime_override", "name_cn": "三轨分流覆盖开关", "values": [
            {"code": "AUTO", "label_cn": "系统自动判定", "description": "按冻结状态、视界需求门槛与超长交期自动分流"},
            {"code": "FLOW_FDU", "label_cn": "轨道1:前瞻流量缓冲", "description": "按 FDU 与红黄绿区公式动态补货"},
            {"code": "DISCRETE_RESERVE", "label_cn": "轨道2:离散整数战略储备", "description": "按整数波次储备套数建库，脱离 ADU/FDU 连续公式"},
            {"code": "ZERO_STOCK_ETO", "label_cn": "轨道3:严格零库存", "description": "强制不设库，仅沿 BOM 透传前置时间"},
        ]},
        {"id": "enum.lt_category", "name_cn": "提前期分档类别", "values": [
            {"code": "SHORT", "label_cn": "短周期", "description": "如 <15 天"},
            {"code": "MEDIUM", "label_cn": "中周期", "description": "如 15~60 天"},
            {"code": "LONG", "label_cn": "长周期", "description": "如 60~180 天"},
            {"code": "ULTRA_LONG", "label_cn": "宇航超长周期", "description": "如 >180 天的宇航抗辐射芯片流片与筛选"},
        ]},
        {"id": "enum.supply_variability_tier", "name_cn": "供应稳定性评级", "values": [
            {"code": "LOW", "label_cn": "低波动/稳定", "description": "交期准时率高、良率稳定"},
            {"code": "MEDIUM", "label_cn": "中波动", "description": "存在常规排产拥堵或进口报关波动"},
            {"code": "HIGH", "label_cn": "高波动/高风险", "description": "存在明显筛选拒收、流片跳票或试验返工长尾"},
        ]},
        {"id": "enum.expiry_action", "name_cn": "效期到期处置方式", "values": [
            {"code": "NONE", "label_cn": "无效期限制", "description": "金属、线束、标准结构件等无明显货架期约束"},
            {"code": "SCRAP", "label_cn": "到期强制报废", "description": "如特种胶粘剂、电芯，触发严格最大库龄约束"},
            {"code": "RETEST", "label_cn": "超期复验延寿", "description": "如宇航器件满2年复验延寿，计提慢周转复验费并卡装星Date Code上限"},
        ]},
        {"id": "enum.lot_matching_rule", "name_cn": "批号一致性规则", "values": [
            {"code": "ANY", "label_cn": "无批号限制", "description": "可跨批号混装"},
            {"code": "SAME_LOT", "label_cn": "同批号配套", "description": "要求同晶圆批次或同生产批配套（预留参考字段）"},
            {"code": "DIFF_LOT", "label_cn": "强制异批号", "description": "热备份双通道隔离防共因失效（预留参考字段）"},
        ]},
        {"id": "enum.unit_purpose", "name_cn": "发射交付用途分类", "values": [
            {"code": "FM", "label_cn": "正样飞行件(FM)", "description": "正式装星上天产品"},
            {"code": "QM", "label_cn": "鉴定件(QM)", "description": "地面力学/热环境鉴定试验件"},
            {"code": "EM", "label_cn": "电性件(EM)", "description": "桌面联试与接口验证样件"},
            {"code": "SPARE", "label_cn": "发射场备份件", "description": "任务级备份单机"},
        ]},
        {"id": "enum.dist_type", "name_cn": "提前期拟合概率分布", "values": [
            {"code": "LOGNORMAL", "label_cn": "对数正态分布", "description": "右偏非负分布，适合大多数采购与制造交期"},
            {"code": "GAMMA", "label_cn": "伽马分布", "description": "多工序排队叠加型右偏长尾分布"},
            {"code": "TRIANGULAR", "label_cn": "三角分布", "description": "有清晰上下界与最可能天数的稳定工序"},
        ]},
        {"id": "enum.data_quality_flag", "name_cn": "历史实绩数据质量标记", "values": [
            {"code": "CLEAN", "label_cn": "干净可用", "description": "已确认或已剥离缺料等待的真实周期"},
            {"code": "CONTAINS_SHORTAGE_WAIT", "label_cn": "含未剥离等料时间", "description": "记录混有上游缺料停线时间，需人工二次清理"},
            {"code": "ANOMALY_EXCLUDE", "label_cn": "极端异常剔除", "description": "如不可抗力封港停电，不进入常态建模"},
        ]},
        {"id": "enum.sizing_basis", "name_cn": "库容占用核算水位", "values": [
            {"code": "PEAK_OH", "label_cn": "峰值在手(红区+绿区)", "description": "补货到货波峰占容，推荐作为库容防爆仓标准"},
            {"code": "TOG", "label_cn": "绿区顶(红+黄+绿)", "description": "最保守口径，把在途也折算预留货位"},
            {"code": "AOH", "label_cn": "稳态平均在手(红+0.5绿)", "description": "按平均占容评估，宽松口径"},
        ]},
        {"id": "enum.protection_policy", "name_cn": "瓶颈保护策略", "values": [
            {"code": "PROTECT_DIRECT_INPUTS", "label_cn": "强制保护直接喂料子件", "description": "沿BOM自动将物理可存、已冻结直接子件纳入必设保护集 V^crit"},
            {"code": "CAP_FEEDING_LT", "label_cn": "限制喂料等待上限", "description": "用 CVaR 约束瓶颈前直供来料的透传等待时间 <= max_feeding_lt_days"},
            {"code": "PROTECT_OUTPUT", "label_cn": "瓶颈下游输出缓存", "description": "预留保护策略枚举"},
        ]},
        {"id": "enum.time_calendar_basis", "name_cn": "全系统时间日历口径", "values": [
            {"code": "CALENDAR_DAYS", "label_cn": "自然日(365天/年)", "description": "强烈推荐全表统一自然日"},
            {"code": "WORKING_DAYS", "label_cn": "工作日", "description": "如按工作日须确保需求与交期全部同步转换"},
        ]},
        {"id": "enum.fdu_calibration_mode", "name_cn": "FDU 前瞻需求校准模式", "values": [
            {"code": "PURE_FORWARD", "label_cn": "纯前瞻计划口径", "description": "直接取未来滚动计划总量除以视界天数"},
            {"code": "GAMMA_CALIBRATED", "label_cn": "计划兑现率校准口径(推荐)", "description": "乘以历史计划兑现系数 gamma，防止市场画大饼导致缓冲虚胖"},
            {"code": "BLENDED", "label_cn": "历史+前瞻混合闭环(Blended)", "description": "加权融合过往实际消耗与未来滚动计划"},
        ]},
        {"id": "enum.risk_measure_mode", "name_cn": "尾部交期风险度量模式", "values": [
            {"code": "CVAR", "label_cn": "条件风险价值(CVaR尾部均值)", "description": "纯线性凸结构，计算快且同时管住最坏尾部超期幅度"},
            {"code": "EXACT_VAR", "label_cn": "精确场景违约机会约束(VaR)", "description": "引入场景 0-1 变量要求联合准时概率达标"},
        ]},
        {"id": "enum.ltf_mode", "name_cn": "提前期系数(LTF)计算模式", "values": [
            {"code": "FIXED_TIER", "label_cn": "按物料分档固定系数", "description": "零额外整型变量，求解极快"},
            {"code": "SOS2_PIECEWISE", "label_cn": "分段线性连续折线(SOS2)", "description": "消除跨档跳变导致的提前期越长红区反而缩小畸变"},
        ]},
        {"id": "enum.shelf_life_enforce_mode", "name_cn": "效期校核口径开关", "values": [
            {"code": "PEAK_OH", "label_cn": "按峰值在手校核", "description": "通用基线预留参数"},
            {"code": "AOH", "label_cn": "按平均在手校核", "description": "通用基线预留参数"},
        ]},
    ]


def _build_domains() -> list[dict[str, Any]]:
    return [
        {"id": "master_bom", "name": "物料主数据与 BOM 结构", "order": 1, "description": "物料属性、质量防火墙、冻结状态、BOM 单耗与良率"},
        {"id": "demand_plan", "name": "需求计划与发射排期", "order": 2, "description": "成品滚动计划、波次误差、发射排期、相关性分组"},
        {"id": "leadtime_supply", "name": "提前期与供应波动", "order": 3, "description": "四段交期、双峰返工跳跃、供应商联动、历史交期日志"},
        {"id": "warehouse_physical", "name": "库容与保质期红线", "order": 4, "description": "特种受控库区、硬报废与复验/Date Code 双通道规则"},
        {"id": "ait_capacity", "name": "AIT 瓶颈设备与产能", "order": 5, "description": "热真空/振动台/暗室拼罐参数、混线与隔离配置"},
        {"id": "policy_stress", "name": "全局策略与黑天鹅压测", "order": 6, "description": "WACC、LTF/VF 档位、CVaR 置信度、双黑天鹅开关"},
        {"id": "derived_metrics", "name": "核心衍生计算指标", "order": 7, "description": "有效毛单耗、FDU、池化 CV、直接材料现金、AOH、DLT"},
        {"id": "output_reports", "name": "决策输出账单与诊断", "order": 8, "description": "table1–table5、table4b、table4c、pareto_frontier"},
    ]


def _build_cross_rules() -> list[dict[str, Any]]:
    return [
        {
            "id": "RULE_LT_P90_GE_P50",
            "name_cn": "提前期90分位不得小于中位数",
            "template_scope": "both",
            "severity": "ERROR",
            "rule_type": "numeric_order",
            "target_objects": ["aero.04a_leadtime_bimodal_params", "gen.04b_leadtime_params"],
            "target_fields": ["mfg_or_sup_lt_p50", "mfg_or_sup_lt_p90", "lt_min_days", "lt_p50_days", "lt_p90_days", "lt_max_days"],
            "expression_desc": "航天表 4A 中 mfg_or_sup_lt_p90 >= mfg_or_sup_lt_p50；通用表 4B 中 lt_min_days <= lt_p50_days <= lt_p90_days <= lt_max_days。",
            "remediation_hint": "请检查是否将 P50 与 P90 填反，或右偏样本中慢交期分位录入错误。",
            "enabled": True,
        },
        {
            "id": "RULE_JUMP_MAX_GE_MIN",
            "name_cn": "双峰返工跳跃上限不得小于下限",
            "template_scope": "aerospace",
            "severity": "ERROR",
            "rule_type": "numeric_order",
            "target_objects": ["aero.04a_leadtime_bimodal_params"],
            "target_fields": ["jump_extra_lt_min_days", "jump_extra_lt_max_days"],
            "expression_desc": "表 4A 中 jump_extra_lt_max_days >= jump_extra_lt_min_days。",
            "remediation_hint": "请确认整批拒收或试验返工额外延误的最小天数与最大天数顺序正确。",
            "enabled": True,
        },
        {
            "id": "RULE_BOM_DAG_ACYCLIC",
            "name_cn": "BOM 结构不得存在环路或自环",
            "template_scope": "both",
            "severity": "ERROR",
            "rule_type": "dag_acyclic",
            "target_objects": ["aero.02_bom_edges", "gen.02_bom_edges"],
            "target_fields": ["parent_item_id", "child_item_id"],
            "expression_desc": "表 2 BOM 父子连线必须构成有向无环图（DAG），不得出现自环（父=子）或循环引用。",
            "remediation_hint": "根据提示的环路料号检查 PLM 导出 BOM 中是否存在返修替代回指或错位挂接。",
            "enabled": True,
        },
        {
            "id": "RULE_FG_ALL_PLANNED",
            "name_cn": "成品需求计划与主数据 FG 集合双向对齐",
            "template_scope": "both",
            "severity": "ERROR",
            "rule_type": "fg_coverage",
            "target_objects": ["aero.01_items_master", "aero.03a_fg_plan_and_economics", "gen.01_items_master", "gen.03a_fg_demand_summary"],
            "target_fields": ["item_id", "item_type"],
            "expression_desc": "表 1 中全部 item_type == FG 的成品在表 3A 中均须有计划行，且表 3A 不得引用非 FG 料号。",
            "remediation_hint": "在表 3A 补全缺失成品的前瞻计划，或删除误填的半成品/原料计划行。",
            "enabled": True,
        },
        {
            "id": "RULE_ALL_ITEMS_HAVE_LT",
            "name_cn": "主数据所有物料均须具备提前期参数",
            "template_scope": "both",
            "severity": "ERROR",
            "rule_type": "lt_coverage",
            "target_objects": ["aero.01_items_master", "aero.04a_leadtime_bimodal_params", "gen.01_items_master", "gen.04b_leadtime_params"],
            "target_fields": ["item_id"],
            "expression_desc": "表 1 中每个物料编码在表 4A（航天）或表 4B（通用）中均须有对应的提前期参数行。",
            "remediation_hint": "为缺失的物料编码补充交期参数（哪怕是虚拟件也应填 0 或极小周期）。",
            "enabled": True,
        },
        {
            "id": "RULE_SCRAP_SHELF_LIFE_VALID",
            "name_cn": "硬报废物料保质期须严格大于最低剩余效期",
            "template_scope": "both",
            "severity": "ERROR",
            "rule_type": "shelf_life_valid",
            "target_objects": ["aero.01_items_master", "gen.01_items_master"],
            "target_fields": ["expiry_action", "shelf_life_days", "min_remaining_shelf_life_days"],
            "expression_desc": "当 expiry_action == SCRAP 时，必须满足 shelf_life_days > min_remaining_shelf_life_days 且 shelf_life_days < 9000。",
            "remediation_hint": "核对物理保质期天数是否大于客户/下道工序允收期；无效期约束物料请改设 expiry_action = NONE。",
            "enabled": True,
        },
        {
            "id": "RULE_UNIT_YUAN_VS_WAN_SANITY",
            "name_cn": "元与万元量纲错填预警",
            "template_scope": "aerospace",
            "severity": "WARNING",
            "rule_type": "unit_sanity",
            "target_objects": ["aero.03a_fg_plan_and_economics", "aero.01_items_master", "aero.02_bom_edges"],
            "target_fields": ["unit_selling_price", "unit_gross_margin", "purchase_price"],
            "expression_desc": "表 3A 中 unit_selling_price（万元）折算成元后若小于其估算底层直接材料成本，或 unit_gross_margin > unit_selling_price，触发黄灯警报。",
            "remediation_hint": "重点复核表 3A 是否误将【元】当成【万元】填入（或反过来将采购价按万元填报）。",
            "enabled": True,
        },
        {
            "id": "RULE_HORIZON_VS_LT_WAVE",
            "name_cn": "前瞻计划视界过短防空窗预警",
            "template_scope": "aerospace",
            "severity": "WARNING",
            "rule_type": "horizon_check",
            "target_objects": ["aero.03a_fg_plan_and_economics", "aero.01_items_master"],
            "target_fields": ["horizon_days", "wave_cycle_days", "nominal_lt_days"],
            "expression_desc": "表 3A 中 horizon_days < max(nominal_lt_days, wave_cycle_days) 时触发黄灯预警。",
            "remediation_hint": "建议将前瞻视界拉长至至少覆盖 1 个完整发射波次及本层补货周期。",
            "enabled": True,
        },
        {
            "id": "RULE_CORR_MATRIX_PSD",
            "name_cn": "需求相关性矩阵半正定性校验",
            "template_scope": "aerospace",
            "severity": "WARNING",
            "rule_type": "matrix_psd",
            "target_objects": ["aero.03c_demand_correlation"],
            "target_fields": ["corr_group_a", "corr_group_b", "correlation_rho"],
            "expression_desc": "表 3C 拼装成的相关性矩阵若存在负特征值，虽可由最近 PSD 投影自动修正，但说明人工填报存在逻辑自相矛盾，报黄灯提示。",
            "remediation_hint": "检查三角相关性（如 A-B 高度正相关、A-C 正相关但 B-C 却填负相关）并校准。",
            "enabled": True,
        },
        {
            "id": "RULE_UNUSED_FIELD_POPULATED",
            "name_cn": "代码当前未消费预留字段填报提醒",
            "template_scope": "both",
            "severity": "WARNING",
            "rule_type": "unused_field_notice",
            "target_objects": ["aero.01_items_master", "aero.02_bom_edges", "aero.03b_mission_launch_schedule", "aero.04b_leadtime_history_log", "gen.04a_leadtime_history"],
            "target_fields": ["alt_item_group", "lot_matching_rule", "is_single_source", "export_control_flag", "retest_lt_days", "booking_lead_days"],
            "expression_desc": "标记为 reserved_unused 的字段或 reference_only 表若被填入非默认业务值，发出黄灯提示告知该项暂未接入优化求解约束。",
            "remediation_hint": "仅作档案留存无需处理；若希望将其纳入约束，请联系算法团队升级模型并更新字典消费角色。",
            "enabled": True,
        },
    ]


def _build_objects() -> list[dict[str, Any]]:
    return [
        # --- 商业航天 10 张输入表 ---
        {"id": "aero.01_items_master", "domain_id": "master_bom", "name": "01_items_master", "display_name_cn": "物料主数据表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/01_items_master.csv", "owner_dept": "供应链计划部牵头（质量/研发/财务/仓储协同）", "primary_key": ["item_id"], "code_binding": "src.schema.ItemSpec", "consumption_status": "partial", "description": "全厂物料静态主数据、质量防火墙、冻结状态、ECN呆滞率、DPA抽检、双通道效期、库容单耗及瓶颈归属"},
        {"id": "aero.02_bom_edges", "domain_id": "master_bom", "name": "02_bom_edges", "display_name_cn": "BOM 父子结构与良率表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/02_bom_edges.csv", "owner_dept": "总体/研发/工艺部（PLM/ERP）", "primary_key": ["parent_item_id", "child_item_id"], "code_binding": "src.schema.BomEdge", "consumption_status": "partial", "description": "物料父子装配套接单耗、装配工艺损耗率与入厂筛选通过率（alt_item_group 与 lot_matching_rule 当前仅作档案留存）"},
        {"id": "aero.03a_fg_plan_and_economics", "domain_id": "demand_plan", "name": "03a_fg_plan_and_economics", "display_name_cn": "成品前瞻计划与财务经济性表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/03a_fg_plan_and_economics.csv", "owner_dept": "市场/项目管理部 + 财务部", "primary_key": ["item_id"], "code_binding": "src.schema.FgPlanSpec", "consumption_status": "active", "description": "成品滚动计划总量、兑现校准系数、波次误差标准差、交付窗口 CTT、售价及毛利"},
        {"id": "aero.03b_mission_launch_schedule", "domain_id": "demand_plan", "name": "03b_mission_launch_schedule", "display_name_cn": "未来发射任务与波次排期表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/03b_mission_launch_schedule.csv", "owner_dept": "型号总师办 / 项目管理部", "primary_key": ["mission_id"], "code_binding": "src.schema.MissionSpec", "consumption_status": "reference_only", "description": "由 schema.py 读入供台账留存，当前 DES 仿真以 03a 波次与 FDU 自动生成节拍，本表明细暂未直接驱动仿真"},
        {"id": "aero.03c_demand_correlation", "domain_id": "demand_plan", "name": "03c_demand_correlation", "display_name_cn": "成品/星座需求相关性矩阵表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/03c_demand_correlation.csv", "owner_dept": "市场部 + 咨询顾问共同标定", "primary_key": ["corr_group_a", "corr_group_b"], "code_binding": "src.schema.SupplyChainDataset.corr_matrix", "consumption_status": "partial", "description": "刻画不同商业星座及定制任务之间的同步延期相关性（自动经最近 PSD 投影校验）"},
        {"id": "aero.04a_leadtime_bimodal_params", "domain_id": "leadtime_supply", "name": "04a_leadtime_bimodal_params", "display_name_cn": "四段提前期与双峰返工参数表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/04a_leadtime_bimodal_params.csv", "owner_dept": "采购部 + AIT 生产测试部", "primary_key": ["item_id"], "code_binding": "src.schema.LeadTimeParams", "consumption_status": "partial", "description": "商务审批、制造/采购分位、入厂筛选周期及整批拒收/试验返工跳跃参数"},
        {"id": "aero.04b_leadtime_history_log", "domain_id": "leadtime_supply", "name": "04b_leadtime_history_log", "display_name_cn": "历史交期与返工实绩日志表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/04b_leadtime_history_log.csv", "owner_dept": "采购 SRM + 车间 MES", "primary_key": ["record_id"], "code_binding": None, "consumption_status": "reference_only", "description": "⚠️ 当前代码未自动读取本表（仅供线下人工标定 04a_leadtime_bimodal_params 参考留存）"},
        {"id": "aero.05_warehouse_zones", "domain_id": "warehouse_physical", "name": "05_warehouse_zones", "display_name_cn": "特种受控库区库容表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/05_warehouse_zones.csv", "owner_dept": "仓储物流部 / 器材库", "primary_key": ["warehouse_zone_id"], "code_binding": "src.schema.WarehouseZoneSpec", "consumption_status": "partial", "description": "氮气防静电柜、千级洁净室、低温危化库等物理容量上限与超容外租折旧成本"},
        {"id": "aero.06_ait_drum_resources", "domain_id": "ait_capacity", "name": "06_ait_drum_resources", "display_name_cn": "AIT 瓶颈设备与隔离配置表（商业航天）", "object_kind": "input_csv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/06_ait_drum_resources.csv", "owner_dept": "AIT 试验中心 + 生产制造部", "primary_key": ["drum_resource_id"], "code_binding": "src.schema.DrumResourceSpec", "consumption_status": "partial", "description": "热真空罐、振动台、光学暗室的拼罐容量、批产/定制测试节拍、一次通过率与情景 B2 隔离年费"},
        {"id": "aero.07_global_policy_and_stress", "domain_id": "policy_stress", "name": "07_global_policy_and_stress", "display_name_cn": "全局策略与黑天鹅压测参数表（商业航天）", "object_kind": "policy_kv", "template_scope": "aerospace", "relative_path": "assets/aerospace_templates/07_global_policy_and_stress.csv", "owner_dept": "企业高管 + 咨询顾问拍板", "primary_key": ["param_key"], "code_binding": "src.schema.parse_policy_table", "consumption_status": "active", "description": "Key-Value 形态全局策略表，承载 WACC、LTF/VF 档位、CVaR 置信水平与黑天鹅 1/2 冲击强度"},

        # --- 通用基线 9 张输入表 ---
        {"id": "gen.01_items_master", "domain_id": "master_bom", "name": "01_items_master", "display_name_cn": "物料主数据表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/01_items_master.csv", "owner_dept": "计划部牵头（财务/仓储/IE 协同）", "primary_key": ["item_id"], "code_binding": "src.schema.ItemSpec", "consumption_status": "partial", "description": "通用离散制造主数据模板（26列），由 load_generic_dataset 适配为统一内部模型"},
        {"id": "gen.02_bom_edges", "domain_id": "master_bom", "name": "02_bom_edges", "display_name_cn": "BOM 父子结构表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/02_bom_edges.csv", "owner_dept": "研发 / 工程部（PLM/ERP）", "primary_key": ["parent_item_id", "child_item_id"], "code_binding": "src.schema.BomEdge", "consumption_status": "partial", "description": "通用制造 BOM 单耗与标准工艺损耗率表"},
        {"id": "gen.03a_fg_demand_summary", "domain_id": "demand_plan", "name": "03a_fg_demand_summary", "display_name_cn": "成品需求与CTT汇总表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/03a_fg_demand_summary.csv", "owner_dept": "销售部 + 需求计划部", "primary_key": ["item_id"], "code_binding": "src.schema.FgPlanSpec", "consumption_status": "partial", "description": "成品日均需求、标准差与 MTO 客户容忍时间表"},
        {"id": "gen.03b_fg_demand_history", "domain_id": "demand_plan", "name": "03b_fg_demand_history", "display_name_cn": "成品历史日度需求明细表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/03b_fg_demand_history.csv", "owner_dept": "S&OP / 订单中心", "primary_key": ["date", "item_id"], "code_binding": "src.schema.SupplyChainDataset.corr_matrix", "consumption_status": "active", "description": "通用基线日度客户订单流水，load_generic_dataset 读取本表计算成品间需求相关矩阵"},
        {"id": "gen.04a_leadtime_history", "domain_id": "leadtime_supply", "name": "04a_leadtime_history", "display_name_cn": "历史工单与PO提前期日志（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/04a_leadtime_history.csv", "owner_dept": "生产 MES + 采购 SRM", "primary_key": ["record_id"], "code_binding": None, "consumption_status": "reference_only", "description": "⚠️ 当前通用加载器未直接读取本表，仅供线下剥离等料等待并标定 04b 参数参考"},
        {"id": "gen.04b_leadtime_params", "domain_id": "leadtime_supply", "name": "04b_leadtime_params", "display_name_cn": "提前期分布参数表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/04b_leadtime_params.csv", "owner_dept": "采购 / 生产计划", "primary_key": ["item_id"], "code_binding": "src.schema.LeadTimeParams", "consumption_status": "partial", "description": "通用基线提前期分位参数表（注：lt_min_days 与 lt_max_days 当前代码未消费）"},
        {"id": "gen.05_warehouse_zones", "domain_id": "warehouse_physical", "name": "05_warehouse_zones", "display_name_cn": "分库区库容约束表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/05_warehouse_zones.csv", "owner_dept": "仓储物流部（WMS）", "primary_key": ["warehouse_zone_id"], "code_binding": "src.schema.WarehouseZoneSpec", "consumption_status": "partial", "description": "通用库区库容上限、安全满仓率及单位超容诊断成本表"},
        {"id": "gen.06_drum_resources", "domain_id": "ait_capacity", "name": "06_drum_resources", "display_name_cn": "瓶颈产线保护规则表（通用基线）", "object_kind": "input_csv", "template_scope": "generic", "relative_path": "assets/data_templates/06_drum_resources.csv", "owner_dept": "生产部 / IE 工业工程", "primary_key": ["drum_resource_id"], "code_binding": "src.schema.DrumResourceSpec", "consumption_status": "partial", "description": "通用瓶颈设备前投料保护规则表"},
        {"id": "gen.07_global_policy_params", "domain_id": "policy_stress", "name": "07_global_policy_params", "display_name_cn": "全局策略参数表（通用基线）", "object_kind": "policy_kv", "template_scope": "generic", "relative_path": "assets/data_templates/07_global_policy_params.csv", "owner_dept": "供应链管理者", "primary_key": ["param_key"], "code_binding": "src.schema.parse_policy_table", "consumption_status": "partial", "description": "通用基线 16 项策略参数（兼容 default_lambda_cost 与 confidence_level_alpha 旧命名）"},

        # --- 核心衍生计算指标组 (1 组) ---
        {"id": "derived.node_metrics", "domain_id": "derived_metrics", "name": "node_metrics", "display_name_cn": "核心衍生计算与缓冲指标组", "object_kind": "derived_metric_group", "template_scope": "both", "relative_path": "src/preprocess.py -> src/milp_solver.py", "owner_dept": "算法与优化引擎", "primary_key": ["item_id"], "code_binding": "src.preprocess.PreprocessedNode", "consumption_status": "active", "description": "汇总预处理期与求解器产出的 18 个核心中间及决策指标，支撑输出账单全链路溯源"},

        # --- 输出决策账单 8 张表 ---
        {"id": "out.table1_financial_efficiency", "domain_id": "output_reports", "name": "table1_financial_efficiency", "display_name_cn": "表1：效率归一化财务总账", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table1_financial_efficiency.csv", "owner_dept": "系统自动输出", "primary_key": ["情景"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "横比情景 A / B1 / B2 的营收、营运资金、亿元营收资金占用、DIO、年化总成本及样本外准时率"},
        {"id": "out.table2_complexity_tax", "domain_id": "output_reports", "name": "table2_complexity_tax", "display_name_cn": "表2：混线复杂度税拆解账", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table2_complexity_tax.csv", "owner_dept": "系统自动输出", "primary_key": ["维度"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "定量拆解 B1 混线相对 B2 双模隔离多付出的资金、排队延时、假解耦与交期损失"},
        {"id": "out.table3_custom_incremental_roi", "domain_id": "output_reports", "name": "table3_custom_incremental_roi", "display_name_cn": "表3：定制业务增量真实 ROI 账", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table3_custom_incremental_roi.csv", "owner_dept": "系统自动输出", "primary_key": ["对比维度"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "测算引入高可靠定制业务在扣减全部供应链增量代价后的真实净贡献与保本临界毛利率"},
        {"id": "out.table4_delivery_diagnostics", "domain_id": "output_reports", "name": "table4_delivery_diagnostics", "display_name_cn": "表4：成品交付窗口诊断表", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table4_delivery_diagnostics.csv", "owner_dept": "系统自动输出", "primary_key": ["情景", "成品编码"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "各成品样本外 2,000 场景准时率、均值/P90/CVaR 交期及物理无解交期缺口诊断"},
        {"id": "out.table4b_buffer_plan_detail", "domain_id": "output_reports", "name": "table4b_buffer_plan_detail", "display_name_cn": "表4B：逐料号解耦定位与缓冲参数明细", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table4b_buffer_plan_detail.csv", "owner_dept": "系统自动输出", "primary_key": ["情景", "物料编码"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "逐料号输出三轨分类、设库开关 x、TOR/TOY/TOG 缓冲水位、离散储备套数、AOH 资金、FDR 及效期预警"},
        {"id": "out.table4c_warehouse_zones", "domain_id": "output_reports", "name": "table4c_warehouse_zones", "display_name_cn": "表4C：特种受控库区峰值利用表", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table4c_warehouse_zones.csv", "owner_dept": "系统自动输出", "primary_key": ["情景", "库区编码"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "各库区有效可用容量、优化后峰值占容、利用率及超容缺口"},
        {"id": "out.table5_black_swan_stress", "domain_id": "output_reports", "name": "table5_black_swan_stress", "display_name_cn": "表5：双黑天鹅极端压测账", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/table5_black_swan_stress.csv", "owner_dept": "系统自动输出", "primary_key": ["压测类型", "评估对象"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "量化主力星座发射延期6个月及宇航芯片交期翻倍+连续返工冲击下的现金滞压与交期韧性"},
        {"id": "out.pareto_frontier", "domain_id": "output_reports", "name": "pareto_frontier", "display_name_cn": "缓冲点数—资金—交期帕累托前沿表", "object_kind": "output_csv", "template_scope": "aerospace", "relative_path": "output/aerospace_eval/pareto_frontier.csv", "owner_dept": "系统自动输出", "primary_key": ["缓冲点数上限K"], "code_binding": "src.strategy_eval.run_full_dual_strategy_evaluation", "consumption_status": "active", "description": "扫描缓冲点预算上限得到的资金与交期缺口边际权衡曲线"},
    ]


def _f(
    obj_id: str,
    name: str,
    cn: str,
    meaning: str,
    detail: str,
    dtype: str,
    unit: str,
    req: bool,
    dept: str,
    role: str,
    consumed: list[str],
    *,
    nullable: bool | None = None,
    default: str = "",
    example: str = "",
    min_v: float | None = None,
    max_v: float | None = None,
    enum_ref: str | None = None,
    fk: dict[str, str] | None = None,
    erp: str = "",
    math_sym: str = "",
    formula: str = "",
    upstream: list[str] | None = None,
    aliases: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": f"{obj_id}.{name}",
        "object_id": obj_id,
        "field_name": name,
        "display_name_cn": cn,
        "business_meaning": meaning,
        "detailed_explanation": detail,
        "data_type": dtype,
        "unit_code": unit,
        "required": req,
        "nullable": (not req) if nullable is None else nullable,
        "default_value": default,
        "example_value": example,
        "min_value": min_v,
        "max_value": max_v,
        "enum_ref": enum_ref,
        "foreign_key": fk,
        "owner_dept": dept,
        "erp_plm_source": erp,
        "math_symbol": math_sym,
        "implementation_role": role,
        "calculation_formula": formula,
        "consumed_by": consumed,
        "upstream_field_ids": upstream or [],
        "deprecated_aliases": aliases or [],
        "status": "active",
        "superseded_by": None,
        "version": "1.0.0",
        "effective_from": "2026-12-07",
        "updated_at": "",
    }


def _load_sample_examples() -> dict[tuple[str, str], str]:
    """从现有 CSV 样板抽取各字段的真实首个非空示例值。"""
    examples: dict[tuple[str, str], str] = {}
    mappings = [
        ("aero", REPO_ROOT / "assets/aerospace_templates"),
        ("gen", REPO_ROOT / "assets/data_templates"),
        ("out", REPO_ROOT / "output/aerospace_eval"),
    ]
    for prefix, folder in mappings:
        if not folder.exists():
            continue
        for p in sorted(folder.glob("*.csv")):
            oid = f"{prefix}.{p.stem}"
            df = pd.read_csv(p, dtype=str, keep_default_na=False)
            for col in df.columns:
                non_empty = [v for v in df[col].tolist() if str(v).strip() != ""]
                examples[(oid, col)] = str(non_empty[0]) if non_empty else ""
    return examples


def _build_aero_input_fields() -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []

    # 1. aero.01_items_master (44 列)
    o = "aero.01_items_master"
    fields.extend([
        _f(o, "item_id", "物料编码", "全套表唯一物料主键", "全套10张表保持完全一致、区分大小写；不同质量等级若不可混用必须拆成不同编码。", "string", "NONE", True, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], erp="ERP 物料主档 (MARA-MATNR)"),
        _f(o, "item_name", "物料名称", "用于报表与界面展示的物料中文描述", "便于管理层和业务部门核对清单。", "string", "NONE", True, "供应链计划部", "report_audit", ["src/schema.py", "src/strategy_eval.py"], erp="ERP 物料描述"),
        _f(o, "item_type", "物料层级类型", "区分最终成品 FG、半成品 INT 与采购件 RAW", "决定 BOM 展开终端（FG）以及直接采购单价累加起点（RAW）。", "enum", "NONE", True, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], enum_ref="enum.item_type", erp="ERP 物料类型"),
        _f(o, "business_track", "所属业务轨道", "标记商业星座批产、高可靠定制或跨轨共用", "情景 A 评估时仅保留非 CUSTOM_HIGH_REL 成品及其上游BOM；AIT 队列据此拆分快慢车。", "enum", "NONE", True, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py", "src/queue_scenarios.py", "src/validator_des.py"], default="BATCH_CONSTELLATION", enum_ref="enum.business_track"),
        _f(o, "product_family", "产品大类", "按产品系列归类的分组标识", "如 OBC_星务机、STR_星敏感器或 COMMON_电子，用于汇总与分析。", "string", "NONE", True, "供应链计划部", "report_audit", ["src/schema.py"]),
        _f(o, "quality_grade", "质量与抗辐射等级", "区分宇航级、军品级与COTS筛选级", "用于质量等级防火墙审计，并在黑天鹅2压测中识别 SPACE_RADHARD 芯片交期翻倍。", "enum", "NONE", True, "质量保证部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="STD", enum_ref="enum.quality_grade"),
        _f(o, "qualification_group", "认证兼容组", "质量等级防火墙唯一隔离键", "严禁 SPACE_RADHARD 与 COTS_SCREENED 共用同一认证组，违反将在加载期立即报错阻断。", "string", "NONE", True, "质量保证部", "preprocess_derived", ["src/schema.py"]),
        _f(o, "fulfillment_mode", "交付策略模式", "成品需填 MTS / MTO / ETO，非成品填 NA", "MTS 强制在成品端设库；MTO/ETO 强制进零库存轨并受 CTT 交期承诺约束。", "enum", "NONE", True, "供应链计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="NA", enum_ref="enum.fulfillment_mode"),
        _f(o, "uom", "基础计量单位", "本料号跨全部表的统一计量基准", "单耗、MOQ、单价、占容必须严格统一换算至此基础单位。", "string", "NONE", True, "供应链计划部", "report_audit", ["src/schema.py"], default="PCS"),
        _f(o, "is_eligible_buffer", "物理是否允许设库", "1=可物理存储，0=不可落地在线中间态", "如涂胶未固化中间态填 0，强制零库存；瓶颈反查时可穿透连续 WIP 向上游寻找可存子件。", "boolean_01", "NONE", True, "生产/工艺部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="1", min_v=0, max_v=1),
        _f(o, "design_freeze_status", "技术状态冻结标志", "FROZEN=已冻结，PENDING_ECN=仍在改版", "PENDING_ECN 物料自动判入 ZERO_STOCK_ETO，绝不在未定型设计上囤积昂贵单机。", "enum", "NONE", True, "研发/总体部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="FROZEN", enum_ref="enum.design_freeze_status"),
        _f(o, "is_critical_buffer", "是否人工强制设缓冲", "1=人工必保件（强入 V^crit），0=由模型决定", "与瓶颈设备自动反查出的必保件合并构成强制设库集合。", "boolean_01", "NONE", True, "供应链计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, max_v=1),
        _f(o, "is_single_source", "是否单源独家供应", "预留标记：1=单源供应（当前未参与求解强制设库）", "仅由 schema.py 读入对象属性，未直接触发 V^crit；如需强制保供请设 is_critical_buffer=1。", "boolean_01", "NONE", False, "采购部", "reserved_unused", [], default="0", min_v=0, max_v=1),
        _f(o, "export_control_flag", "是否受出口管制", "预留标记：1=受出口管制/需进口许可（当前未直接参与约束）", "仅作物料主数据档案属性保留，交期影响通过 04a 许可审批天数体现。", "boolean_01", "NONE", False, "采购部", "reserved_unused", [], default="0", min_v=0, max_v=1),
        _f(o, "regime_override", "三轨分流覆盖开关", "默认 AUTO 自动分流，可人工强制指定某轨道", "除 AUTO 外可直接锁定 FLOW_FDU / DISCRETE_RESERVE / ZERO_STOCK_ETO。", "enum", "NONE", True, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="AUTO", enum_ref="enum.regime_override"),
        _f(o, "discrete_wave_protect_count", "离散储备保护波次数", "轨道2（离散储备）最低保护的下游波次倍数", "仅 DISCRETE_RESERVE 生效，参与计算最低整数可用储备量 q_res_min。", "integer", "UNITS_COUNT", False, "供应链计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="1", min_v=1, math_sym="N_i^{wave}"),
        _f(o, "discrete_reserve_qty_override", "离散储备人工指定件数", "选填：人工覆盖轨道2的最低整数储备量", "若留空，系统按波次保护与内生尾部交期需求自动计算。", "integer", "BASE_UOM", False, "供应链计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "purchase_price", "直接采购单价", "底层采购件标准净现金采购单价（元/基础单位）", "注意单位为【元】！仅 RAW 填写，自制件填 0 由 BOM 自底向上累加。", "float", "CNY_YUAN", False, "财务部 / 采购部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="p_i"),
        _f(o, "unit_screening_var_cost", "单件变动筛选测试费", "按件发生的老炼/二次筛选外部变动支出（元/件）", "与 purchase_price 相加形成底层原料直接现金流出。", "float", "CNY_YUAN", False, "质量/财务部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="c_i^{screen,var}"),
        _f(o, "external_var_cost", "本层直接变动外协费", "自制本工序外协加工等纯变动现金（元/件）", "严禁摊入厂房折旧与固定人工工资。", "float", "CNY_YUAN", False, "财务部 / 生产部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="c_j^{ext}"),
        _f(o, "obsolescence_risk_rate", "年度 ECN 呆滞折损率", "反映技术改版与长尾呆滞的年化贬值费率（0~1）", "与 WACC 相加构成基础年化持有费率 h_base_yr，引导远离高层定制囤货。", "float", "RATIO_0_1", True, "财务部 / 研发部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/strategy_eval.py"], default="0.03", min_v=0, max_v=1.0, math_sym="r_i^{obs}"),
        _f(o, "moq", "最小批量 / 起订量", "最小采购起订量或生产换产批量", "若存在 fixed_dpa_sample_qty，净可用批量按 (moq - dpa)+ 折算。", "float", "BASE_UOM", True, "采购部 / 生产部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], default="0", min_v=0, math_sym="MOQ_i"),
        _f(o, "order_cycle_days", "期望最小订货/排产周期", "DDMRP 绿区批量计算的期望周期 OC（自然日）", "流量轨绿区下界之一为 FDU * OC。", "float", "CALENDAR_DAYS", True, "供应链计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], default="0", min_v=0, math_sym="OC_i"),
        _f(o, "fixed_dpa_sample_qty", "批次固定 DPA 抽检件数", "每采购一批入厂固定破坏抽检的件数（件/批）", "严禁按比例混入 BOM 单耗；单独扣减净可用批量并核算年化批检增量成本。", "integer", "BASE_UOM", False, "质量保证部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="n_i^{DPA}"),
        _f(o, "dpa_test_fee_per_lot", "单批 DPA 固定检测费", "每次触发批次破坏物理分析的固定劳务与设备费（元/批）", "与破坏样本直接材料价值之和构成单批 DPA 成本。", "float", "CNY_YUAN", False, "质量/财务部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="F_i^{DPA}"),
        _f(o, "nominal_lt_days", "ERP 静态标称提前期", "现有系统维护的单层参考提前期（自然日）", "用于三轨自动分流阈值判定（>=180天）、版本退市截断及基线 DPA 批量估算。", "float", "CALENDAR_DAYS", True, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="1", min_v=0),
        _f(o, "lt_category", "提前期分档类别", "用于 FIXED_TIER 模式查表映射 DDMRP LTF", "当表 7 ltf_mode=FIXED_TIER 且未覆盖 ltf_override 时生效。", "enum", "NONE", True, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="MEDIUM", enum_ref="enum.lt_category"),
        _f(o, "ltf_override", "人工指定 LTF 系数", "选填：覆盖系统按 lt_category 映射的 LTF（0~1）", "一旦填写非空值，在 FIXED_TIER 及 SOS2 模式下均直接采用该固定系数。", "float", "RATIO_0_1", False, "供应链计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], min_v=0.01, max_v=1.0),
        _f(o, "supply_variability_tier", "供应稳定性评级", "结合准交率与良率评估的供应波动等级", "与聚合需求 CV 加权组合映射为 DDMRP 变异性系数 VF。", "enum", "NONE", True, "采购部 / 生产部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="MEDIUM", enum_ref="enum.supply_variability_tier"),
        _f(o, "setup_mgmt_cost_yr", "单点年化管理门槛费", "设库点年度运维/盘点/管理门槛成本 λ（元/年）", "留空时取表 7 default_lambda_yr_cost；驱动求解器自动剔除冗余低收益缓冲点。", "float", "CNY_YUAN", False, "供应链计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0, math_sym="\\lambda_i^{yr}"),
        _f(o, "warehouse_zone_id", "所属特种库区编码", "关联表 5 库容约束的存储库区", "决定本物料峰值库存占用哪类受控库容。", "string", "NONE", False, "仓储物流部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], fk={"object_id": "aero.05_warehouse_zones", "field_name": "warehouse_zone_id"}),
        _f(o, "unit_storage_cap", "单件占用库容", "每 1 基础单位物料占用对应库区的容量单位", "必须与所属库区 capacity_uom（如柜格位/洁净架位/托）一致。", "float", "STORAGE_UOM", False, "仓储物流部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], default="0", min_v=0, math_sym="a_i^{cap}"),
        _f(o, "expiry_action", "效期到期处置方式", "区分无效期 NONE、硬报废 SCRAP 与复验延寿 RETEST", "SCRAP 走硬库龄约束；RETEST 走 FIFO 慢周转复验计费 + 装星 Date Code 上限。", "enum", "NONE", True, "质量保证部 / 仓储部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="NONE", enum_ref="enum.expiry_action"),
        _f(o, "shelf_life_days", "物理保质期", "从出厂到物理解体/失效的总寿命（自然日）", "无效期件填 9999；仅 expiry_action==SCRAP 时参与计算可用最大库龄。", "float", "CALENDAR_DAYS", True, "质量保证部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="9999", min_v=1, math_sym="SL_i"),
        _f(o, "min_remaining_shelf_life_days", "最低剩余效期（允收红线）", "交付下道工序或客户时必须剩余的最低寿命（自然日）", "仅 SCRAP 时从物理保质期扣减得到净可用库龄。", "float", "CALENDAR_DAYS", True, "质量保证部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="SL_i^{min}"),
        _f(o, "shelf_life_safety_ratio", "FIFO 库龄安全系数", "考虑先进先出执行偏差的折扣系数（0~1）", "默认 0.85；与净可用保质期相乘得到最终可用库龄上限。", "float", "RATIO_0_1", False, "仓储物流部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0.85", min_v=0.1, max_v=1.0, math_sym="\\beta_i^{FIFO}"),
        _f(o, "retest_cycle_days", "超期复验周期", "可复验器件（RETEST）两次复验之间的间隔天数", "决定免复验 FIFO 安全周转阈值及年化复验摊销分母。", "float", "CALENDAR_DAYS", False, "质量保证部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="T_i^{retest}"),
        _f(o, "retest_cost_per_unit", "单件单次复验费", "每次复验平摊到单件物料的检测费（元/件·次）", "仅对超出 FIFO 免复验安全周转期的慢周转库存计提。", "float", "CNY_YUAN", False, "质量/财务部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0),
        _f(o, "retest_lt_days", "复验占用周期", "预留字段：单次超期复验耗时（当前未并入交期抽样）", "仅作静态档案记录，复验经济代价通过 retest_cost_per_unit 体现。", "float", "CALENDAR_DAYS", False, "质量保证部", "reserved_unused", [], default="0", min_v=0),
        _f(o, "max_date_code_years", "装星最大出厂年限", "装星交付允许的最大器件出厂年限（年）", "当 expiry_action==RETEST 且 <50 时，作为可复验器件峰值覆盖天数的绝对天花板。", "float", "YEARS", False, "质量保证部 / 总体部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="99", min_v=0.1, math_sym="T_i^{dc,max}"),
        _f(o, "drum_resource_id", "经过的瓶颈设备编码", "若本物料加工/测试经过 AIT 瓶颈，填入表 6 编码", "触发：(1) 自动推导下游/上游必保喂料子件；(2) 在场景生成与 DES 中加入该设备排队等待。", "string", "NONE", False, "生产部 / AIT中心", "des_param", ["src/schema.py", "src/preprocess.py", "src/queue_scenarios.py", "src/validator_des.py"], fk={"object_id": "aero.06_ait_drum_resources", "field_name": "drum_resource_id"}),
        _f(o, "supplier_or_line_group", "供应商/共享产线分组码", "同组物料在随机交期抽样时共享相关性冲击因子", "同家芯片代理商或同条试验线的物料填相同组码，捕捉同步延期联动。", "string", "NONE", False, "采购部 / 生产部", "des_param", ["src/schema.py", "src/queue_scenarios.py"]),
        _f(o, "is_current_buffered", "现状是否已建常规库存", "1=企业当前已有常规备库，0=当前未设库", "用于在样本外评估报告中对比“优化方案 vs 现状基线”的节现与准时率提升。", "boolean_01", "NONE", False, "供应链计划部", "report_audit", ["src/schema.py", "src/validator_des.py"], default="0", min_v=0, max_v=1),
        _f(o, "notes", "业务备注说明", "人工补充说明文字", "供各业务部门记录工艺限制、采购特例或数据采集口径补充说明，仅供审计追溯，不参与数学求解。", "string", "NONE", False, "供应链计划部", "report_audit", ["src/schema.py"]),
    ])

    # 2. aero.02_bom_edges (8 列)
    o = "aero.02_bom_edges"
    fields.extend([
        _f(o, "parent_item_id", "父件编码", "下游装配件或成品编码", "必须存在于物料主数据表，且不得构成有向环路。", "string", "NONE", True, "研发/工艺部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], fk={"object_id": "aero.01_items_master", "field_name": "item_id"}),
        _f(o, "child_item_id", "子件编码", "上游原材料或半成品编码", "必须存在于物料主数据表。", "string", "NONE", True, "研发/工艺部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], fk={"object_id": "aero.01_items_master", "field_name": "item_id"}),
        _f(o, "qty_per_parent", "净单耗用量", "生产1基础单位父件所需子件的图纸净数量", "严格大于 0；必须按主数据表的双方基础单位换算后填写。", "float", "DIMENSIONLESS", True, "研发/工艺部", "preprocess_derived", ["src/schema.py"], min_v=1e-6, math_sym="q_{ij}"),
        _f(o, "scrap_rate", "标准装配工艺损耗率", "装配或加工过程中的正常损耗比例（小数）", "如 2% 损耗填 0.02；按 (1 + scrap_rate) 放大毛需求。", "float", "RATIO_0_1", True, "工艺/IE部", "preprocess_derived", ["src/schema.py"], default="0", min_v=0, max_v=0.95, math_sym="scrap_{ij}"),
        _f(o, "screening_yield", "入厂筛选一次通过率", "装机前的二次筛选/老炼一次合格率（0~1）", "通过除以 screening_yield 计算有效毛单耗，不包含批次固定 DPA 抽检。", "float", "RATIO_0_1", True, "质量保证部", "preprocess_derived", ["src/schema.py"], default="1.0", min_v=0.05, max_v=1.0, math_sym="y_{ij}^{screen}"),
        _f(o, "alt_item_group", "可互替物料组码", "预留字段：标识国产化或二供可替代关系组", "⚠️ 当前代码仅读取，尚未在 MILP 中自动执行多源替代寻优。", "string", "NONE", False, "研发/采购部", "reserved_unused", []),
        _f(o, "lot_matching_rule", "批号一致性要求", "预留字段：同批/异批配套规则", "⚠️ 当前代码仅读取，未对求解批号绑定产生约束。", "enum", "NONE", False, "质量保证部", "reserved_unused", [], default="ANY", enum_ref="enum.lot_matching_rule"),
        _f(o, "bom_level_hint", "参考 BOM 层级", "预留参考列：仅作人工阅读层级提示", "程序会自动按 Kahn 拓扑排序重算严格层级，不依赖本列。", "integer", "UNITS_COUNT", False, "研发/工艺部", "reserved_unused", [], min_v=1),
    ])

    # 3. aero.03a_fg_plan_and_economics (17 列)
    o = "aero.03a_fg_plan_and_economics"
    fields.extend([
        _f(o, "item_id", "成品编码", "对应表 1 中 item_type == FG 的最终成品", "每个 FG 成品必须在表 3A 中存在唯一一行。", "string", "NONE", True, "市场/计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], fk={"object_id": "aero.01_items_master", "field_name": "item_id"}),
        _f(o, "business_track", "成品业务轨道", "标记批量星座或高可靠定制", "须与物料主数据表 01_items_master 中的 business_track 完全对齐；情景 A 评估自动剔除 CUSTOM_HIGH_REL 轨道成品。", "enum", "NONE", True, "市场/计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], enum_ref="enum.business_track"),
        _f(o, "horizon_days", "前瞻计划视界", "滚动前瞻计划覆盖的总自然日天数", "建议 >= max(补货DLT, 主发射波次周期) 防止空窗期。", "float", "CALENDAR_DAYS", True, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="365", min_v=1, math_sym="H_k"),
        _f(o, "planned_horizon_qty", "前瞻视界计划交付总量", "未来 horizon_days 内的滚动主计划交付总套数", "经退市截断与兑现率校准后除以 horizon_days 得成品 FDU。", "float", "SETS", True, "市场/项目管理部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], min_v=0, math_sym="Q_k^{plan}"),
        _f(o, "wave_cycle_days", "主发射/交付波次周期", "单次典型交付波次之间的日历间隔天数", "将波次误差折算至日均口径，破解日脉冲 0/N 标准差虚高陷阱。", "float", "CALENDAR_DAYS", True, "市场/项目管理部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="30", min_v=1, math_sym="T_k^{wave}"),
        _f(o, "typical_wave_qty", "单波次典型交付套数", "每次集中发射或整星齐套发运的典型套数", "用于防单波次集中领料击穿下界及核定离散储备规模。", "float", "SETS", True, "市场/项目管理部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0, math_sym="q_k^{wave}"),
        _f(o, "plan_fulfillment_gamma", "历史计划兑现校准系数", "实际交付量 / 滚动计划量的历史折算比例", "用于 GAMMA_CALIBRATED 模式防止前端计划过于乐观导致缓冲虚胖。", "float", "DIMENSIONLESS", True, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="1.0", min_v=0.05, max_v=1.5, math_sym="\\gamma_k"),
        _f(o, "past_adu_ref", "过往历史日均销量参考", "历史平均日出库速率（套/天）", "仅当全局 fdu_calibration_mode == BLENDED 时参与加权融合。", "float", "BASE_UOM_PER_DAY", False, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="ADU_k^{past}"),
        _f(o, "wave_error_std_qty", "主波次计划误差标准差", "单个发射波次内实际交付偏离计划量的标准差（套/波次）", "⚠️ 严禁对原始日度 0/N 脉冲求标准差；除以波次周期后经相关性叠加核算风险池化。", "float", "SETS", True, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="\\sigma_k^{wave}"),
        _f(o, "eol_days_remaining", "距版本退市剩余天数", "距离当前型号停产切换新版本的自然日天数", "无换代计划填 9999；当 <= 本层交期时自动触发清库归零。", "float", "CALENDAR_DAYS", False, "研发/产品经理", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="9999", min_v=0, math_sym="T_k^{eol}"),
        _f(o, "ctt_days", "客户容忍交期 (CTT)", "MTO/ETO 成品从接单到交付的最大可接受自然日", "受目标置信度下 CVaR 尾部交期硬约束检验。", "float", "CALENDAR_DAYS", True, "市场/销售部", "solver_constraint", ["src/schema.py", "src/milp_solver.py", "src/validator_des.py", "src/strategy_eval.py"], default="0", min_v=0, math_sym="CTT_k"),
        _f(o, "target_confidence_alpha", "交期承诺目标置信度", "如 0.90（批产）或 0.95（高可靠定制）", "留空时按全局 default_alpha_batch / default_alpha_custom 补齐。", "float", "RATIO_0_1", False, "市场/供应链负责人", "solver_constraint", ["src/schema.py", "src/milp_solver.py", "src/validator_des.py"], min_v=0.5, max_v=0.99, math_sym="\\alpha_k"),
        _f(o, "late_penalty_per_day", "超期诊断每日惩罚权重", "交期超出 CTT 时用于诊断物理死结的软惩罚（元/天）", "⚠️ 注意单位为【元/天】！留空则使用表 7 全局惩罚权重。", "float", "CNY_YUAN", False, "财务/项目管理部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], min_v=0, math_sym="\\rho_k^{late}"),
        _f(o, "demand_corr_group", "需求相关性分组码", "关联表 3C 相关性矩阵的星座或任务分组编码", "同星座/同火箭绑定填同一组码；不同独立商业星座填不同组码。", "string", "NONE", True, "市场部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"]),
        _f(o, "unit_selling_price", "单套含税/不含税售价", "每交付 1 套成品对应的营业收入（万元/套）", "⚠️ 注意本列单位为【万元/套】（非元）！用于表 1 每亿元营收资金效率归一化。", "float", "CNY_WAN", True, "财务部 / 市场部", "report_audit", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "unit_gross_margin", "单套账面毛利", "每交付 1 套成品的直接销售毛利额（万元/套）", "⚠️ 注意本列单位为【万元/套】！用于表 3 测算定制业务增量净贡献与保本点。", "float", "CNY_WAN", True, "财务部", "report_audit", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "notes", "计划与定价备注", "说明市场假设与客户条款", "仅作留存，不参与计算。", "string", "NONE", False, "市场部", "report_audit", ["src/schema.py"]),
    ])

    # 4. aero.03b_mission_launch_schedule (8 列 - reference_only)
    o = "aero.03b_mission_launch_schedule"
    fields.extend([
        _f(o, "mission_id", "任务/发射波次编号", "发射任务唯一标识", "当前仅供发射台账留存与人工核对，优化与 DES 仿真基于 03a 波次自动生成节拍，暂不自动读入本列。", "string", "NONE", True, "项目管理部", "reserved_unused", []),
        _f(o, "item_id", "交付成品编码", "关联表 1 FG 成品编码", "对应表 1 中 item_type == FG 的最终成品编码，仅供跨表发射任务台账对齐与人工核查。", "string", "NONE", True, "项目管理部", "reserved_unused", [], fk={"object_id": "aero.01_items_master", "field_name": "item_id"}),
        _f(o, "unit_purpose", "单机交付用途", "FM正样/QM鉴定/EM电性/SPARE备份", "标识发射单机的任务性质（正样/鉴定/电性/备份件），预留供未来按优先级分队列仿真使用，当前模型暂未读入。", "enum", "NONE", False, "型号总师办", "reserved_unused", [], enum_ref="enum.unit_purpose"),
        _f(o, "qty", "任务需求套数", "本发射波次需要的成品套数", "记录单次发射任务对应的最终成品需求套数，汇总合计应当与表 3A 前瞻规划量互相印证，当前模型未直接读入。", "float", "SETS", True, "项目管理部", "reserved_unused", [], min_v=0),
        _f(o, "required_delivery_date", "要求齐套交付日期", "总装前要求交付日期 (YYYY-MM-DD)", "合同要求进入星箭总装对接前的齐套交付日历日期，仅供人工校准表 3A 的 CTT 与波次节奏。", "date", "NONE", True, "项目管理部", "reserved_unused", []),
        _f(o, "launch_window_date", "火箭发射窗口日期", "不可延迟的发射窗口红线 (YYYY-MM-DD)", "运载火箭发射窗口硬日期节点，仅供项目办对比表 3A 客户容忍交期 (CTT) 合理性，当前代码未自动读入。", "date", "NONE", False, "型号总师办", "reserved_unused", []),
        _f(o, "constellation_or_customer", "所属星座或客户", "如 CONST_A / CUSTOM_GOV", "标明任务归属星座或科研用户名称，用于核对表 3C 相关性分组（如 CONST_A / CUSTOM_GOV），当前未直接进入约束。", "string", "NONE", False, "市场部", "reserved_unused", []),
        _f(o, "is_locked_contract", "是否合同锁定", "1=已签合同不可变更，0=意向排期", "区分已签约锁定刚性发射任务（1）与滚动意向预测需求（0），仅供辅助校验表 3A 兑现率假设，代码暂未消费。", "boolean_01", "NONE", False, "市场部", "reserved_unused", [], min_v=0, max_v=1),
    ])

    # 5. aero.03c_demand_correlation (4 列)
    o = "aero.03c_demand_correlation"
    fields.extend([
        _f(o, "corr_group_a", "相关性组 A", "引用表 3A demand_corr_group", "无向对称填写即可。", "string", "NONE", True, "市场部", "preprocess_derived", ["src/schema.py"]),
        _f(o, "corr_group_b", "相关性组 B", "引用表 3A demand_corr_group", "同组对角线恒为 1.0。", "string", "NONE", True, "市场部", "preprocess_derived", ["src/schema.py"]),
        _f(o, "correlation_rho", "需求波动相关系数", "两组间计划偏差相关系数 [-1, 1]", "低相关跨星座享池化折扣，同箭发射强正相关无池化红利；加载时自动检查 PSD。", "float", "DIMENSIONLESS", True, "市场部 / 顾问", "preprocess_derived", ["src/schema.py"], min_v=-1.0, max_v=1.0, math_sym="\\rho_{kk'}"),
        _f(o, "rationale", "相关性标定依据", "记录相关系数假设原因", "记录同星座复用、同箭共发或客户互斥等相关性系数标定依据，便于审计与管理层质询时追溯参数来源。", "string", "NONE", False, "市场部 / 顾问", "report_audit", []),
    ])

    # 6. aero.04a_leadtime_bimodal_params (11 列)
    o = "aero.04a_leadtime_bimodal_params"
    fields.extend([
        _f(o, "item_id", "物料编码", "必须覆盖表 1 中的全部物料", "一对一绑定物料随机交期生成器。", "string", "NONE", True, "采购部 / AIT部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], fk={"object_id": "aero.01_items_master", "field_name": "item_id"}),
        _f(o, "admin_license_lt_p50", "商务审批与许可证周期", "招采审批或进口许可证中位天数（自然日）", "如进口抗辐射芯片许可耗时；抽样时叠加 0.85~1.25 轻度波动。", "float", "CALENDAR_DAYS", True, "采购部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="0", min_v=0, math_sym="t_i^{admin}"),
        _f(o, "mfg_or_sup_lt_p50", "净制造/采购周期中位数", "剥离缺料等待后的常规交期 P50（自然日）", "注意：若节点经过 AIT 瓶颈，此周期含正常试验时间但不含罐门口排队等待。", "float", "CALENDAR_DAYS", True, "采购部 / 生产部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.1, math_sym="t_i^{p50}"),
        _f(o, "mfg_or_sup_lt_p90", "净制造/采购周期 90 分位", "交期偏慢时的 P90 天数（自然日）", "须 >= P50，用来反推右偏分布离散程度。", "float", "CALENDAR_DAYS", True, "采购部 / 生产部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.1, math_sym="t_i^{p90}"),
        _f(o, "dpa_screening_lt_p50", "入厂复验/筛选中位周期", "入厂二次筛选、老炼或复检占用天数", "宇航器件动辄 25~40 天，纳入场景交期累加。", "float", "CALENDAR_DAYS", True, "质量/测试部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="0", min_v=0, math_sym="t_i^{screen}"),
        _f(o, "dist_type", "基础周期拟合分布类型", "LOGNORMAL / GAMMA / TRIANGULAR", "三类均为严格非负偏态/有界分布，绝不用正态分布。", "enum", "NONE", True, "算法/计划部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="LOGNORMAL", enum_ref="enum.dist_type"),
        _f(o, "batch_reject_or_rework_prob", "整批拒收或试验返工概率", "触发阶梯跳跃延误的伯努利概率（0~1）", "一旦触发将在本场景直接叠加 [jump_min, jump_max] 天长尾延误。", "float", "RATIO_0_1", True, "质量部 / AIT部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="0", min_v=0, max_v=0.95, math_sym="p_i^{rej}"),
        _f(o, "jump_extra_lt_min_days", "跳跃延误最小天数", "触发拒收/返工后额外增加的最少天数", "须 <= jump_extra_lt_max_days。", "float", "CALENDAR_DAYS", True, "采购部 / AIT部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="0", min_v=0),
        _f(o, "jump_extra_lt_max_days", "跳跃延误最大天数", "触发拒收/返工后额外增加的最多天数", "生成双峰长尾场景的核心边界参数。", "float", "CALENDAR_DAYS", True, "采购部 / AIT部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="0", min_v=0),
        _f(o, "supplier_corr_rho", "同源联动相关系数", "与同供应商/同产线组的交期波动相关性", "通过高斯隐变量因子耦合使同供应商料号同步延期。", "float", "RATIO_0_1", False, "采购部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="0.4", min_v=0, max_v=0.99),
        _f(o, "notes", "参数标定说明", "记录访谈标定背景", "记录制造或采购提前期分位数、返工概率及长尾天数对应的历史统计区间或专家访谈口径说明，不参与求解。", "string", "NONE", False, "采购部 / AIT部", "report_audit", ["src/schema.py"]),
    ])

    # 7. aero.04b_leadtime_history_log (10 列 - 全部如实标为 reserved_unused)
    o = "aero.04b_leadtime_history_log"
    fields.extend([
        _f(o, "record_id", "工单/PO记录号", "参考日志主键（当前代码未自动读取）", "仅供线下清洗并人工总结填入 04a_leadtime_bimodal_params。", "string", "NONE", True, "采购/生产部", "reserved_unused", []),
        _f(o, "item_id", "物料编码", "关联主数据物料编码", "参考日志字段，代码未读。", "string", "NONE", True, "采购/生产部", "reserved_unused", [], fk={"object_id": "aero.01_items_master", "field_name": "item_id"}),
        _f(o, "order_date", "下单/开工日期", "工单或采购单下达日期", "参考日志字段，代码未读。", "date", "NONE", True, "采购/生产部", "reserved_unused", []),
        _f(o, "admin_days", "实绩审批天数", "历史审批耗时", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", False, "采购部", "reserved_unused", [], min_v=0),
        _f(o, "mfg_or_sup_days", "实绩加工/采购天数", "剥离缺料等待后的净加工采购周期", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", True, "生产/采购部", "reserved_unused", [], min_v=0),
        _f(o, "shortage_wait_days", "缺料停工等待天数", "因上游未齐套造成的停线干等天数（须剥离）", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", False, "生产部", "reserved_unused", [], min_v=0),
        _f(o, "dpa_screen_days", "实绩筛选天数", "历史入厂复验耗时", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", False, "质量部", "reserved_unused", [], min_v=0),
        _f(o, "rework_days", "实绩返工天数", "试验失败或拒收引发的额外返工天数", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", False, "AIT测试部", "reserved_unused", [], min_v=0),
        _f(o, "is_rework_or_reject", "是否发生返工/拒收", "1=发生异常返工或整批拒收，0=一次通过", "参考日志字段，代码未读。", "boolean_01", "NONE", False, "AIT/质量部", "reserved_unused", [], min_v=0, max_v=1),
        _f(o, "data_quality_flag", "日志清洗质量标记", "CLEAN / CONTAINS_SHORTAGE_WAIT / ANOMALY_EXCLUDE", "参考日志字段，代码未读。", "enum", "NONE", False, "计划部", "reserved_unused", [], enum_ref="enum.data_quality_flag"),
    ])

    # 8. aero.05_warehouse_zones (9 列)
    o = "aero.05_warehouse_zones"
    fields.extend([
        _f(o, "warehouse_zone_id", "库区编码", "特种受控库区主键", "被表 1 warehouse_zone_id 引用。", "string", "NONE", True, "仓储物流部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"]),
        _f(o, "warehouse_zone_name", "库区名称", "中文库区名称", "直接展示在表 4C 报告中。", "string", "NONE", True, "仓储物流部", "report_audit", ["src/schema.py", "src/strategy_eval.py"]),
        _f(o, "env_spec", "温湿度洁净环境等级", "存储环境指标说明", "仅作为物理库房档案描述，不直接参与数学约束。", "string", "NONE", False, "仓储物流部", "report_audit", ["src/schema.py"]),
        _f(o, "capacity_uom", "库容计量单位", "PALLET / CABINET_SLOT / CLEAN_SHELF / SHOCK_CASE", "必须与该库区下物料的 unit_storage_cap 单位严格匹配。", "string", "NONE", True, "仓储物流部", "report_audit", ["src/schema.py", "src/strategy_eval.py"]),
        _f(o, "total_capacity", "物理总容量", "库房物理设计最大总货位/柜位/托盘数", "与 max_utilization 相乘得到有效可用上限。", "float", "STORAGE_UOM", True, "仓储物流部", "solver_constraint", ["src/schema.py"], min_v=0, math_sym="Cap_z^{total}"),
        _f(o, "max_utilization", "安全满仓利用率", "预留周转巷道后的最大安全利用系数（0~1）", "通常取 0.80~0.85；有效库容 = total_capacity * max_utilization。", "float", "RATIO_0_1", True, "仓储物流部", "solver_constraint", ["src/schema.py"], default="0.85", min_v=0.1, max_v=1.0, math_sym="util_z^{max}"),
        _f(o, "sizing_basis", "库容核算水位口径", "PEAK_OH / TOG / AOH", "决定库容约束左侧按峰值在手、绿区顶还是平均在手求和。", "enum", "NONE", True, "仓储物流部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], default="PEAK_OH", enum_ref="enum.sizing_basis"),
        _f(o, "overflow_annual_cost_per_unit", "超容外租/扩建年化单价", "每超出 1 库容单位所需的年化外租或折旧代价（元/单位·年）", "⚠️ 注意单位为【元】！作为超容诊断松弛变量 s_z^cap 的目标惩罚权重。", "float", "CNY_YUAN", True, "财务/仓储部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], min_v=0, math_sym="\\kappa_z^{yr}"),
        _f(o, "notes", "库区备注说明", "库区特征补充描述", "记录库区物理位置、温湿度管控条件或超容外租可行方案的补充说明，供报告审计参照，不参与约束计算。", "string", "NONE", False, "仓储物流部", "report_audit", ["src/schema.py"]),
    ])

    # 9. aero.06_ait_drum_resources (22 列)
    o = "aero.06_ait_drum_resources"
    fields.extend([
        _f(o, "drum_resource_id", "瓶颈设备编码", "AIT 试验中心核心瓶颈设备主键", "被表 1 drum_resource_id 引用。", "string", "NONE", True, "AIT试验中心", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/queue_scenarios.py", "src/validator_des.py"]),
        _f(o, "drum_resource_name", "瓶颈设备名称", "设备中文名称", "用于报表及诊断展示。", "string", "NONE", True, "AIT试验中心", "report_audit", ["src/schema.py"]),
        _f(o, "workshop", "所属车间/实验室", "物理所在车间或实验室名称", "标明 AIT 试验设备所属厂房或环境实验室名称，仅供现场排产核对与报表分组展示。", "string", "NONE", False, "AIT试验中心", "report_audit", ["src/schema.py"]),
        _f(o, "protection_policy", "瓶颈保护策略", "PROTECT_DIRECT_INPUTS 或 CAP_FEEDING_LT", "前者自动强制所有可存直供物料建库；后者用 CVaR 封顶来料透传时间。", "enum", "NONE", True, "生产/IE部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="PROTECT_DIRECT_INPUTS", enum_ref="enum.protection_policy"),
        _f(o, "max_feeding_lt_days", "最大允许喂料等待时间", "仅 CAP_FEEDING_LT 生效：直接子件尾部穿透等待上限", "选择 PROTECT_DIRECT_INPUTS 时可填 0。", "float", "CALENDAR_DAYS", True, "生产/IE部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0, math_sym="LT_r^{feed,max}"),
        _f(o, "booking_lead_days", "试验档期提前预约天数", "预留字段：外部或内部实验室提前锁档期天数", "⚠️ 当前仅读入属性，未直接增加排队等待天数。", "float", "CALENDAR_DAYS", False, "AIT试验中心", "reserved_unused", [], default="0", min_v=0),
        _f(o, "batch_capacity_units", "批产单次同测拼罐容量", "单台设备单炉次可同时容纳的批产件数", "决定批产炉次到达率与 DES 拼罐凑批阈值（如 TVAC 同烤 4 台）。", "integer", "UNITS_COUNT", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], default="1", min_v=1, math_sym="b_{r,B}"),
        _f(o, "custom_capacity_units", "定制单次同测容量", "单台设备单炉次可容纳的高可靠定制件数", "通常因任务大纲独立独占 1 台。", "integer", "UNITS_COUNT", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="1", min_v=1, math_sym="b_{r,C}"),
        _f(o, "batch_run_days_mean", "批产单炉试验均值时长", "批产任务进罐/上台连续不可中断测试平均天数", "驱动情景 A/B1/B2 设备负荷率与服务时间均值。", "float", "CALENDAR_DAYS", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.1, math_sym="\\bar{S}_{r,B}"),
        _f(o, "batch_run_days_std", "批产单炉试验标准差", "批产试验单炉耗时波动标准差", "参与混合分布方差与 DES Gamma 抽样。", "float", "CALENDAR_DAYS", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.01, math_sym="\\sigma_{r,B}"),
        _f(o, "batch_fpy", "批产一次试验通过率", "批产任务初次试验合格无需重测的概率（0~1）", "返工重入率为 1/batch_fpy；影响设备真实负荷与 DES 重入。", "float", "RATIO_0_1", True, "AIT/质量部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.1, max_v=1.0, math_sym="FPY_{r,B}"),
        _f(o, "custom_run_days_mean", "定制单炉试验均值时长", "高可靠定制件进罐/上台平均测试天数", "通常远长于批产快车，混线时拉高服务均值与方差。", "float", "CALENDAR_DAYS", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.1, math_sym="\\bar{S}_{r,C}"),
        _f(o, "custom_run_days_std", "定制单炉试验标准差", "定制试验时长离散标准差", "混线方差暴涨的关键驱动源之一。", "float", "CALENDAR_DAYS", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.01, math_sym="\\sigma_{r,C}"),
        _f(o, "custom_fpy", "定制一次试验通过率", "高可靠定制件一次通过率（0~1）", "首件低 FPY 导致返工重入并加剧插队抢罐冲突。", "float", "RATIO_0_1", True, "AIT/质量部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], min_v=0.1, max_v=1.0, math_sym="FPY_{r,C}"),
        _f(o, "mixed_preempt_factor", "混线返工插队放大系数", "情景 B1 定制高优插队引起的批产排队修正系数（>=1）", "仅在 B1 混线场景对 Sakasegawa 排队时间放大。", "float", "DIMENSIONLESS", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py"], default="1.0", min_v=1.0, math_sym="\\psi_r^{preempt}"),
        _f(o, "avail_days_per_year", "设备年有效可用天数", "扣除例行定检标定后的全年有效运行自然日", "将年需求量折算为日设备负荷率的分母。", "float", "CALENDAR_DAYS", True, "AIT试验中心", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], default="300", min_v=1),
        _f(o, "units_count_scen_A", "情景A配置设备台数", "纯商业星座批产情景下投入的设备台数", "决定情景 A 并行服务台数 c_r。", "float", "UNITS_COUNT", True, "规划/制造部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], default="1.0", min_v=0),
        _f(o, "units_count_scen_B1", "情景B1混线共享台数", "批产与定制混用同一批设备的总台数", "情景 B1 共享队列服务台数。", "float", "UNITS_COUNT", True, "规划/制造部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], default="1.0", min_v=0),
        _f(o, "units_count_scen_B2_batch", "情景B2批产专用台数", "物理隔离方案中划归批产绿道专用的设备台数", "彻底隔绝定制慢车干扰。", "float", "UNITS_COUNT", True, "规划/制造部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], default="1.0", min_v=0),
        _f(o, "units_count_scen_B2_custom", "情景B2定制专用/外协等效台数", "物理隔离方案中定制蓝道独享或外协折算台数", "小数（如 0.6）表示外协租赁 60% 有效档期，0 表示该资源不服务定制。", "float", "UNITS_COUNT", True, "规划/制造部", "des_param", ["src/schema.py", "src/queue_scenarios.py", "src/validator_des.py"], default="0.0", min_v=0),
        _f(o, "isolation_annual_capex_opex_B2", "情景B2隔离新增设备/外协年费", "为实现物理隔离而新增购设备折旧或外协保底年费（万元/年）", "⚠️ 注意本列单位为【万元/年】（非元）！与 B1 混线复杂度税直接对账。", "float", "CNY_WAN", True, "财务部 / 规划部", "report_audit", ["src/schema.py", "src/strategy_eval.py"], default="0", min_v=0, math_sym="\\Delta C_{AIT}^{iso}"),
        _f(o, "notes", "瓶颈与隔离方案备注", "记录设备工艺与外协条件说明", "记录 AIT 试验台架排班班制、拼罐工艺限制及情景 B2 外协合作资源假设说明，仅供审计追溯，不参与计算。", "string", "NONE", False, "AIT试验中心", "report_audit", ["src/schema.py"]),
    ])

    # 10. aero.07_global_policy_and_stress (KV表物理4列)
    o = "aero.07_global_policy_and_stress"
    fields.extend([
        _f(o, "param_key", "全局策略参数键名", "策略键名主键（详细条目见策略参数中心）", "对应 parse_policy_table 解析字典键。", "string", "NONE", True, "供应链负责人", "preprocess_derived", ["src/schema.py"]),
        _f(o, "param_value", "参数设定值", "策略取值文本（数值、枚举或留空）", "按 param_key 自动转换数据类型与校验。", "string", "NONE", False, "供应链负责人", "preprocess_derived", ["src/schema.py"]),
        _f(o, "unit_or_enum", "单位或可选枚举提示", "供业务填写核对参考", "标明对应 param_key 期望填报的计量单位（如元/自然日/小数比例）或允许枚举集合，避免填错量纲；仅作参考，校验以字典为准。", "string", "NONE", False, "咨询顾问", "report_audit", []),
        _f(o, "description", "策略中文含义说明", "对应策略业务作用解释", "简要描述该全局策略参数在建模优化、预处理折算或黑天鹅压测中的业务含义与典型调参方向，不参与程序计算。", "string", "NONE", False, "咨询顾问", "report_audit", []),
    ])
    return fields


def _build_generic_input_fields() -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []

    # 1. gen.01_items_master (26 列)
    o = "gen.01_items_master"
    fields.extend([
        _f(o, "item_id", "物料编码", "全表唯一物料编码主键", "保持 9 张通用表完全一致。", "string", "NONE", True, "计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"]),
        _f(o, "item_name", "物料名称", "物料中文描述", "用于清单核对与报表。", "string", "NONE", True, "计划部", "report_audit", ["src/schema.py"]),
        _f(o, "item_type", "物料层级类型", "FG / INT / RAW", "区分成品、中间品与底层采购原料。", "enum", "NONE", True, "计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], enum_ref="enum.item_type"),
        _f(o, "product_family", "产品大类", "产品系列分组标识", "用于业务归集展示。", "string", "NONE", True, "计划部", "report_audit", ["src/schema.py"]),
        _f(o, "fulfillment_mode", "交付策略模式", "MTS / MTO / NA", "MTO 成品自动强制进入零库存轨，MTS 强制成品端建库。", "enum", "NONE", True, "计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], enum_ref="enum.fulfillment_mode"),
        _f(o, "uom", "基础计量单位", "全表统一计数基准单位", "避免箱/件/kg混填。", "string", "NONE", True, "计划部", "report_audit", ["src/schema.py"]),
        _f(o, "is_eligible_buffer", "物理是否允许设库", "1=可存储，0=不可落地工艺态", "填 0 自动禁囤。", "boolean_01", "NONE", True, "工艺/生产部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0, max_v=1),
        _f(o, "is_critical_buffer", "是否人工强制设缓冲", "1=强制设库必保，0=模型优化决定", "与 Drum 保护合并进 V^crit。", "boolean_01", "NONE", True, "计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0, max_v=1),
        _f(o, "purchase_price", "直接采购单价", "外购原材料标准净现金单价（元/基础单位）", "注意单位为【元】。", "float", "CNY_YUAN", False, "采购/财务部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0),
        _f(o, "external_var_cost", "本层直接变动外协费", "自制本层直接变动现金（元/基础单位）", "剔除固定折旧与固定人工分摊。", "float", "CNY_YUAN", False, "财务部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0),
        _f(o, "moq", "最小批量/起订量", "MOQ（基础单位）", "驱动绿区最小批量下界。", "float", "BASE_UOM", True, "采购/生产部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], min_v=0),
        _f(o, "order_cycle_days", "期望订货周期 (OC)", "订货/排产最小间隔天数（自然日）", "绿区下界 FDU*OC。", "float", "CALENDAR_DAYS", True, "计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], min_v=0),
        _f(o, "nominal_lt_days", "ERP 标称提前期", "ERP 中的静态单层周期（自然日）", "参考与兜底交期。", "float", "CALENDAR_DAYS", True, "计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "lt_category", "提前期分档类别", "SHORT / MEDIUM / LONG", "用于固定模式映射 LTF。", "enum", "NONE", True, "计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], enum_ref="enum.lt_category"),
        _f(o, "ltf_override", "人工覆盖 LTF", "选填：0~1 小数", "留空按分档或 SOS2 计算。", "float", "RATIO_0_1", False, "计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], min_v=0.01, max_v=1.0),
        _f(o, "supply_variability_tier", "供应稳定性评级", "LOW / MEDIUM / HIGH", "与需求 CV 联合映射 VF。", "enum", "NONE", True, "采购/生产部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], enum_ref="enum.supply_variability_tier"),
        _f(o, "setup_mgmt_cost", "单点管理门槛费", "单个缓冲点年化运维门槛费用（元/年）", "留空取表 7 default_lambda_cost。", "float", "CNY_YUAN", False, "计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "warehouse_zone_id", "所属库区编码", "关联表 5 库区编码", "不可存节点可留空。", "string", "NONE", False, "仓储部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], fk={"object_id": "gen.05_warehouse_zones", "field_name": "warehouse_zone_id"}),
        _f(o, "unit_storage_cap", "单件占用库容", "每 1 单位占库区单位数", "与表 5 库容单位一致。", "float", "STORAGE_UOM", False, "仓储部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], default="0", min_v=0),
        _f(o, "shelf_life_days", "物理保质期", "自然日（无保质期限制填 9999）", "<9000 时自动按 SCRAP 模式开启效期覆盖天数红线。", "float", "CALENDAR_DAYS", True, "质量部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="9999", min_v=1),
        _f(o, "min_remaining_shelf_life_days", "最低剩余效期", "交付客户/下道最低剩余天数", "从物理保质期扣除。", "float", "CALENDAR_DAYS", True, "质量部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0", min_v=0),
        _f(o, "shelf_life_safety_ratio", "库龄安全系数", "FIFO 折扣系数（0~1）", "默认 0.85。", "float", "RATIO_0_1", False, "仓储部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], default="0.85", min_v=0.1, max_v=1.0),
        _f(o, "drum_resource_id", "经过瓶颈设备编码", "关联表 6 瓶颈编码", "触发瓶颈上游喂料自动保护。", "string", "NONE", False, "生产/IE部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], fk={"object_id": "gen.06_drum_resources", "field_name": "drum_resource_id"}),
        _f(o, "supplier_or_line_group", "供应商/产线联动组", "同组物料共享交期随机冲击", "用于场景抽样相关性。", "string", "NONE", False, "采购/生产部", "des_param", ["src/schema.py", "src/queue_scenarios.py"]),
        _f(o, "is_current_buffered", "现状是否已备库", "1=现行设库，0=现行未设", "用于计算相对现状基线节现。", "boolean_01", "NONE", False, "计划部", "report_audit", ["src/schema.py", "src/validator_des.py"], min_v=0, max_v=1),
        _f(o, "notes", "备注", "物料补充说明", "记录通用物料主数据补充特征或数据来源说明，仅供清单核对，不进入优化计算。", "string", "NONE", False, "计划部", "report_audit", ["src/schema.py"]),
    ])

    # 2. gen.02_bom_edges (5 列)
    o = "gen.02_bom_edges"
    fields.extend([
        _f(o, "parent_item_id", "父件编码", "装配件编码", "对应表 01_items_master 中的父层装配件或成品编码，必须存在且不得构成 BOM 有向环路。", "string", "NONE", True, "研发/工程部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], fk={"object_id": "gen.01_items_master", "field_name": "item_id"}),
        _f(o, "child_item_id", "子件编码", "子件编码", "对应表 01_items_master 中的下层原材料或半成品编码，用于沿 BOM 展开计算毛需求与直接材料成本。", "string", "NONE", True, "研发/工程部", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], fk={"object_id": "gen.01_items_master", "field_name": "item_id"}),
        _f(o, "qty_per_parent", "单耗净用量", "每 1 父件消耗子件数量", "填写生产 1 基础单位父件所需的图纸净消耗量（严格 > 0），双方单位需先统一。", "float", "DIMENSIONLESS", True, "研发/工程部", "preprocess_derived", ["src/schema.py"], min_v=1e-6),
        _f(o, "scrap_rate", "标准工艺损耗率", "小数损耗率（如 0.02）", "装配或加工正常工艺损耗比例（如 2% 填 0.02），系统按 (1 + scrap_rate) 放大有效单耗。", "float", "RATIO_0_1", True, "工艺/IE部", "preprocess_derived", ["src/schema.py"], min_v=0, max_v=0.95),
        _f(o, "bom_level_hint", "参考层级", "预留人工参考层级", "系统自动重新拓扑排序，未直接消费本列。", "integer", "UNITS_COUNT", False, "研发/工程部", "reserved_unused", [], min_v=1),
    ])

    # 3. gen.03a_fg_demand_summary (7 列)
    o = "gen.03a_fg_demand_summary"
    fields.extend([
        _f(o, "item_id", "成品编码", "必须为表 1 FG 成品", "唯一键。", "string", "NONE", True, "需求计划部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], fk={"object_id": "gen.01_items_master", "field_name": "item_id"}),
        _f(o, "avg_daily_demand", "平均日需求", "成品日均需求均值（基础单位/自然日）", "按 365 天换算进年度总需求。", "float", "BASE_UOM_PER_DAY", True, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "std_daily_demand", "日需求标准差", "成品日需求波动标准差", "用于风险池化 CV 计算。", "float", "BASE_UOM_PER_DAY", True, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "ctt_days", "客户容忍时间 (CTT)", "MTO 交期上限（MTS 填 0）", "CVaR / VaR 交期硬约束门槛。", "float", "CALENDAR_DAYS", True, "销售部", "solver_constraint", ["src/schema.py", "src/milp_solver.py", "src/validator_des.py"], min_v=0),
        _f(o, "late_penalty_per_day", "超期诊断每日惩罚", "元/天（选填，留空用表 7 默认）", "用于识别物理不可行 SKU。", "float", "CNY_YUAN", False, "销售/财务部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], min_v=0),
        _f(o, "demand_corr_group", "需求相关性分组", "当无 03b 历史明细时的相关性分组", "构建需求相关矩阵索引。", "string", "NONE", False, "需求计划部", "preprocess_derived", ["src/schema.py", "src/preprocess.py"]),
        _f(o, "notes", "备注", "说明文字", "记录成品日均需求口径、节假日折算说明或客户交付特殊备注，仅作档案留存，不参与计算。", "string", "NONE", False, "需求计划部", "report_audit", ["src/schema.py"]),
    ])

    # 4. gen.03b_fg_demand_history (3 列)
    o = "gen.03b_fg_demand_history"
    fields.extend([
        _f(o, "date", "需求日期", "历史订单需求日期 (YYYY-MM-DD)", "由 load_generic_dataset 透视统计成品间相关性。", "date", "NONE", True, "S&OP/订单中心", "preprocess_derived", ["src/schema.py"]),
        _f(o, "item_id", "成品编码", "对应 FG 成品编码", "必须为 FG。", "string", "NONE", True, "S&OP/订单中心", "preprocess_derived", ["src/schema.py"], fk={"object_id": "gen.01_items_master", "field_name": "item_id"}),
        _f(o, "demand_qty", "当日客户原始需求量", "日需求数量（含 0 需求日）", "计算成品间相关系数并做 PSD 投影。", "float", "BASE_UOM", True, "S&OP/订单中心", "preprocess_derived", ["src/schema.py"], min_v=0),
    ])

    # 5. gen.04a_leadtime_history (8 列 - reference_only)
    o = "gen.04a_leadtime_history"
    fields.extend([
        _f(o, "record_id", "工单/采购单号", "参考日志主键（当前代码未读）", "仅供线下清洗统计后填入 04b。", "string", "NONE", True, "MES/SRM", "reserved_unused", []),
        _f(o, "item_id", "物料编码", "关联表 1", "参考日志字段，代码未读。", "string", "NONE", True, "MES/SRM", "reserved_unused", [], fk={"object_id": "gen.01_items_master", "field_name": "item_id"}),
        _f(o, "order_date", "下单日期", "下达日期", "参考日志字段，代码未读。", "date", "NONE", True, "MES/SRM", "reserved_unused", []),
        _f(o, "actual_total_lt_days", "实际总耗时", "未扣减等料的总耗时", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", True, "MES/SRM", "reserved_unused", [], min_v=0),
        _f(o, "material_shortage_wait_days", "缺料停工等待天数", "应剥离的上游缺料等待", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", True, "MES", "reserved_unused", [], min_v=0),
        _f(o, "clean_lt_days", "清洗后净提前期", "actual - shortage_wait", "参考日志字段，代码未读。", "float", "CALENDAR_DAYS", True, "计划部", "reserved_unused", [], min_v=0.01),
        _f(o, "data_quality_flag", "数据质量标记", "CLEAN / CONTAINS_SHORTAGE_WAIT / ANOMALY_EXCLUDE", "参考日志字段，代码未读。", "enum", "NONE", False, "计划部", "reserved_unused", [], enum_ref="enum.data_quality_flag"),
        _f(o, "notes", "清洗备注", "补充说明", "参考日志字段，代码未读。", "string", "NONE", False, "计划部", "reserved_unused", []),
    ])

    # 6. gen.04b_leadtime_params (7 列)
    o = "gen.04b_leadtime_params"
    fields.extend([
        _f(o, "item_id", "物料编码", "关联表 1 全部物料", "一对一绑定交期分布。", "string", "NONE", True, "采购/计划部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], fk={"object_id": "gen.01_items_master", "field_name": "item_id"}),
        _f(o, "lt_min_days", "最快提前期估计", "预留参考极小天数（当前代码未直接消费）", "⚠️ load_generic_dataset 仅取 lt_p50 与 lt_p90 拟合分布，未读 lt_min_days。", "float", "CALENDAR_DAYS", False, "采购/计划部", "reserved_unused", [], min_v=0),
        _f(o, "lt_p50_days", "中位提前期 P50", "常规中位自然日天数", "映射到 mfg_or_sup_lt_p50 参与分布抽样。", "float", "CALENDAR_DAYS", True, "采购/计划部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], min_v=0.1),
        _f(o, "lt_p90_days", "90 分位提前期 P90", "偏慢情况下 90% 分位自然日", "映射到 mfg_or_sup_lt_p90，须 >= P50。", "float", "CALENDAR_DAYS", True, "采购/计划部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], min_v=0.1),
        _f(o, "lt_max_days", "最慢极限提前期", "预留参考极大天数（当前代码未直接消费）", "⚠️ 代码未读 lt_max_days，右尾由 P50/P90 拟合分布决定。", "float", "CALENDAR_DAYS", False, "采购/计划部", "reserved_unused", [], min_v=0.1),
        _f(o, "dist_type", "分布类型", "LOGNORMAL / GAMMA / TRIANGULAR", "指定抽样分布族。", "enum", "NONE", True, "计划部", "des_param", ["src/schema.py", "src/queue_scenarios.py"], enum_ref="enum.dist_type"),
        _f(o, "notes", "备注", "参数来源说明", "记录通用交期分位数统计样本周期或分布拟合调整原因，不参与数学求解。", "string", "NONE", False, "计划部", "report_audit", ["src/schema.py"]),
    ])

    # 7. gen.05_warehouse_zones (8 列)
    o = "gen.05_warehouse_zones"
    fields.extend([
        _f(o, "warehouse_zone_id", "库区编码", "库区唯一键", "被表 01_items_master.warehouse_zone_id 引用的库区编码唯一主键，用于汇总核对各物理库区总占用。", "string", "NONE", True, "仓储部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"]),
        _f(o, "warehouse_zone_name", "库区名称", "中文库区名", "库区中文名称，用于体检报告与库容超容结果清单直观展示。", "string", "NONE", True, "仓储部", "report_audit", ["src/schema.py"]),
        _f(o, "capacity_uom", "库容单位", "PALLET / CBM / SQM / KG", "标明该库区的物理计量基准，必须与挂靠物料的 unit_storage_cap 口径一致。", "string", "NONE", True, "仓储部", "report_audit", ["src/schema.py"]),
        _f(o, "total_capacity", "物理总容量", "物理库容上限", "物理库房总货位数或面积上限，与 max_utilization 相乘计算可用库容红线。", "float", "STORAGE_UOM", True, "仓储部", "solver_constraint", ["src/schema.py"], min_v=0),
        _f(o, "max_utilization", "安全满仓率", "默认 0.85", "扣除拣选通道与安全作业空间后的最大可允许库容利用率系数（默认 0.85）。", "float", "RATIO_0_1", True, "仓储部", "solver_constraint", ["src/schema.py"], min_v=0.1, max_v=1.0),
        _f(o, "sizing_basis", "库容核算水位", "PEAK_OH / TOG / AOH", "选择求解约束按峰值在手、绿区顶还是平均在手口径累计占用库容（默认 PEAK_OH）。", "enum", "NONE", True, "仓储部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], enum_ref="enum.sizing_basis"),
        _f(o, "overflow_cost_per_unit", "超容外租惩罚单价", "元/单位·年", "⚠️ 注意单位为【元】！作为超出可用库容时的外部租赁或扩建年化折算惩罚单价。", "float", "CNY_YUAN", True, "仓储/财务部", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], min_v=0),
        _f(o, "notes", "备注", "库区说明", "记录通用库区存放条件、温湿度要求或外租替代备选方案，不参与计算。", "string", "NONE", False, "仓储部", "report_audit", ["src/schema.py"]),
    ])

    # 8. gen.06_drum_resources (7 列)
    o = "gen.06_drum_resources"
    fields.extend([
        _f(o, "drum_resource_id", "瓶颈编码", "瓶颈资源主键", "被表 01_items_master.drum_resource_id 引用的瓶颈工段或关键设备编码主键。", "string", "NONE", True, "生产/IE部", "solver_constraint", ["src/schema.py", "src/preprocess.py"]),
        _f(o, "drum_resource_name", "瓶颈名称", "中文名称", "瓶颈工段或关键设备中文名称，用于管理报表展示与现场定位。", "string", "NONE", True, "生产/IE部", "report_audit", ["src/schema.py"]),
        _f(o, "workshop", "所属车间", "车间名", "标识瓶颈设备所在物理车间名称，仅供现场协同与报表分组核对。", "string", "NONE", False, "生产/IE部", "report_audit", ["src/schema.py"]),
        _f(o, "avg_utilization", "参考平均产能利用率", "预留参考列：当前通用加载器未读取本列", "⚠️ load_generic_dataset 未消费该字段。", "float", "RATIO_0_1", False, "生产/IE部", "reserved_unused", [], min_v=0, max_v=1.0),
        _f(o, "protection_policy", "保护策略", "PROTECT_DIRECT_INPUTS / CAP_FEEDING_LT", "决定瓶颈前必设缓冲或时间封顶。", "enum", "NONE", True, "生产/IE部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], enum_ref="enum.protection_policy"),
        _f(o, "max_feeding_lt_days", "最大允许喂料等待", "CAP_FEEDING_LT 下的上限天数", "选直供保护填 0。", "float", "CALENDAR_DAYS", True, "生产/IE部", "solver_constraint", ["src/schema.py", "src/preprocess.py"], min_v=0),
        _f(o, "notes", "保护说明", "工艺补充说明", "记录瓶颈资源所在车间、设备换型或保护策略选取原因的补充文字，不参与数学求解。", "string", "NONE", False, "生产/IE部", "report_audit", ["src/schema.py"]),
    ])

    # 9. gen.07_global_policy_params (4 列)
    o = "gen.07_global_policy_params"
    fields.extend([
        _f(o, "param_key", "策略键名", "通用策略表参数键", "对应 parse_policy_table。", "string", "NONE", True, "供应链管理者", "preprocess_derived", ["src/schema.py"]),
        _f(o, "param_value", "参数值", "配置值", "按 key 转换。", "string", "NONE", False, "供应链管理者", "preprocess_derived", ["src/schema.py"]),
        _f(o, "unit_or_enum", "单位或枚举", "填写参考", "列出该策略参数对应的计量单位或受控枚举范围提示，方便填报人员核对；不参与代码参数解析。", "string", "NONE", False, "供应链管理者", "report_audit", []),
        _f(o, "description", "说明", "策略解释", "描述该通用策略参数的业务解释与调控方向说明文字，仅供查阅，不参与优化计算。", "string", "NONE", False, "供应链管理者", "report_audit", []),
    ])
    return fields


def _build_derived_fields() -> list[dict[str, Any]]:
    o = "derived.node_metrics"
    return [
        _f(o, "effective_ratio", "有效毛单耗系数", "计入工艺损耗与筛选良率后的边折算单耗", "不含批次固定 DPA 抽检。", "float", "DIMENSIONLESS", True, "算法引擎", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], math_sym="r_{ij}", formula="qty_per_parent * (1 + scrap_rate) / screening_yield", upstream=["aero.02_bom_edges.qty_per_parent", "aero.02_bom_edges.scrap_rate", "aero.02_bom_edges.screening_yield"]),
        _f(o, "phi_ik", "全展开总用量系数", "生产 1 套成品 k 需消耗跨层子件 i 的累计毛数量", "逆拓扑序沿 BOM 树逐层累加得出。", "float", "DIMENSIONLESS", True, "算法引擎", "preprocess_derived", ["src/preprocess.py"], math_sym="\\phi_{ik}", formula="\\phi_{kk}=1; \\phi_{ik} = \\sum_{j \\in S(i)} r_{ij} \\phi_{jk}", upstream=["derived.node_metrics.effective_ratio"]),
        _f(o, "FDU", "聚合前瞻日均用量", "经兑现校准并沿兼容 BOM 聚合的预期日消耗率", "严格在质量兼容成品集合内求和，绝不跨等级混池。", "float", "BASE_UOM_PER_DAY", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py", "src/queue_scenarios.py", "src/validator_des.py"], math_sym="FDU_i", formula="\\sum_k \\phi_{ik} * (gamma_k * Q_k^{plan} / H_k)", upstream=["derived.node_metrics.phi_ik", "aero.03a_fg_plan_and_economics.planned_horizon_qty", "aero.03a_fg_plan_and_economics.horizon_days", "aero.03a_fg_plan_and_economics.plan_fulfillment_gamma", "aero.03a_fg_plan_and_economics.eol_days_remaining"]),
        _f(o, "fdu_std", "聚合前瞻波动标准差", "经波次误差与半正定相关性矩阵合并后的日波动标准差", "区分跨星座真池化与同箭发射伪池化。", "float", "BASE_UOM_PER_DAY", True, "算法引擎", "preprocess_derived", ["src/preprocess.py"], math_sym="\\sigma_i^{FDU}", formula="\\sqrt{\\phi_i^T \\Sigma^{FDU} \\phi_i}", upstream=["derived.node_metrics.phi_ik", "aero.03a_fg_plan_and_economics.wave_error_std_qty", "aero.03a_fg_plan_and_economics.wave_cycle_days", "aero.03c_demand_correlation.correlation_rho"]),
        _f(o, "pooled_cv", "风险池化后变异系数", "聚合波动率与聚合 FDU 之比", "复用度高且低相关时显著低于单一成品 CV。", "float", "DIMENSIONLESS", True, "算法引擎", "preprocess_derived", ["src/preprocess.py"], math_sym="CV_i^{FDU}", formula="fdu_std / FDU_i", upstream=["derived.node_metrics.fdu_std", "derived.node_metrics.FDU"]),
        _f(o, "mapped_vf", "映射变异性系数 (VF)", "结合池化 CV 与供应稳定性映射的 DDMRP 波动乘数", "用于决定红区安全库存厚度。", "float", "RATIO_0_1", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="v_i", formula="0.6*score(pooled_cv) + 0.4*score(supply_variability_tier) -> vf_low/med/high", upstream=["derived.node_metrics.pooled_cv", "aero.01_items_master.supply_variability_tier"]),
        _f(o, "mapped_ltf", "映射提前期系数 (LTF)", "按物料交期分档或人工指定映射的 DDMRP LTF", "固定分档模式下与 design_dlt 相乘得有效提前期 w_i。", "float", "RATIO_0_1", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="\\ell_i", formula="ltf_override 或 lt_category 查表", upstream=["aero.01_items_master.lt_category", "aero.01_items_master.ltf_override"]),
        _f(o, "direct_material_cost", "单位直接材料变动现金", "自底向上累计的净直接现金流出（元/基础单位）", "剔除固定设备折旧与固定人工分摊。", "float", "CNY_YUAN", True, "算法引擎", "preprocess_derived", ["src/preprocess.py", "src/milp_solver.py", "src/validator_des.py"], math_sym="c_i^{DM}", formula="RAW: purchase_price + unit_screening_var_cost; INT/FG: external_var_cost + \\sum r_{ij} c_j^{DM}", upstream=["aero.01_items_master.purchase_price", "aero.01_items_master.unit_screening_var_cost", "aero.01_items_master.external_var_cost", "derived.node_metrics.effective_ratio"]),
        _f(o, "h_base_yr", "年化基础综合持有费率", "单件库存持有一年的资金利息与呆滞风险成本", "统一将存量现金和年度损益置于元/年同一尺度。", "float", "CNY_YUAN", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="h_i^{base}", formula="direct_material_cost * (wacc_annual_rate + obsolescence_risk_rate)", upstream=["derived.node_metrics.direct_material_cost", "aero.01_items_master.obsolescence_risk_rate"]),
        _f(o, "retest_free_qty", "FIFO 免复验安全周转阈值", "在复验周期前靠正常领料可消耗掉的安全库存上限", "超出此阈值的慢周转库存才计提年化复验费。", "float", "BASE_UOM", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="Q_i^{retest\\_free}", formula="fifo_retest_safe_ratio * FDU_i * retest_cycle_days", upstream=["derived.node_metrics.FDU", "aero.01_items_master.retest_cycle_days"]),
        _f(o, "dpa_delta_yr", "设库年化批次 DPA 增量成本", "因设库改变采购批量而导致的年化 DPA 拆检费用差额", "设库合单批量增大时通常为负值（节约批检费）。", "float", "CNY_YUAN", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="\\Delta C_i^{DPA,yr}", formula="365 * FDU_i * (dpa_fee + n_DPA * c_DM) * (1/Q_{1,net} - 1/Q_{0,net})", upstream=["derived.node_metrics.FDU", "derived.node_metrics.direct_material_cost", "aero.01_items_master.fixed_dpa_sample_qty", "aero.01_items_master.dpa_test_fee_per_lot"]),
        _f(o, "net_moq", "扣减固定 DPA 后的净起订量", "每批扣除破坏样本后实际入库可用的最小批量", "若 MOQ <= DPA 则净可用归零并在加载期预警。", "float", "BASE_UOM", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="(MOQ_i - n_i^{DPA})^+", formula="max(0, moq - fixed_dpa_sample_qty)", upstream=["aero.01_items_master.moq", "aero.01_items_master.fixed_dpa_sample_qty"]),
        _f(o, "q_wave_spike", "单波次最大同步齐套领料量", "同一星座/任务波次同期开装触发的最大脉冲领料峰值", "用于流式轨绿区顶防波次击穿约束。", "float", "BASE_UOM", True, "算法引擎", "solver_constraint", ["src/preprocess.py", "src/milp_solver.py"], math_sym="q_i^{wave}", formula="max_{corr_group} \\sum_{k \\in group} \\phi_{ik} * typical_wave_qty_k", upstream=["derived.node_metrics.phi_ik", "aero.03a_fg_plan_and_economics.typical_wave_qty", "aero.03a_fg_plan_and_economics.demand_corr_group"]),
        _f(o, "design_dlt", "置信度设计解耦提前期", "经尾部 CVaR 核定的缓冲点稳健补货周期", "兼顾并行分支飘移，抑制假解耦。", "float", "CALENDAR_DAYS", True, "优化求解器", "solver_constraint", ["src/milp_solver.py", "src/strategy_eval.py"], math_sym="\\hat{d}_i", formula="CVaR_{alpha}(d_i^{(omega)})", upstream=["aero.04a_leadtime_bimodal_params.mfg_or_sup_lt_p50", "aero.04a_leadtime_bimodal_params.mfg_or_sup_lt_p90", "aero.06_ait_drum_resources.batch_run_days_mean"]),
        _f(o, "RZ", "红区缓冲量 (TOR)", "缓冲池底线安全垫库存", "含 Red Base 与 Red Safety 两部分。", "float", "BASE_UOM", True, "优化求解器", "solver_constraint", ["src/milp_solver.py", "src/strategy_eval.py"], math_sym="RZ_i", formula="FLOW: FDU_i * (1 + VF_i) * w_i; DISCRETE: Q_i^{res}", upstream=["derived.node_metrics.FDU", "derived.node_metrics.mapped_vf", "derived.node_metrics.mapped_ltf", "derived.node_metrics.design_dlt"]),
        _f(o, "GZ", "绿区缓冲量", "决定合理下单经济批量与下单频率", "取净MOQ、订货周期批量与有效周期消耗三者最大。", "float", "BASE_UOM", True, "优化求解器", "solver_constraint", ["src/milp_solver.py", "src/strategy_eval.py"], math_sym="GZ_i", formula="max(net_moq, FDU_i * OC_i, FDU_i * w_i)", upstream=["derived.node_metrics.net_moq", "derived.node_metrics.FDU", "aero.01_items_master.order_cycle_days", "derived.node_metrics.mapped_ltf", "derived.node_metrics.design_dlt"]),
        _f(o, "AOH", "稳态平均在手库存", "用于核算营运资金占用与年化持有成本的在库均值", "不包含对应在途订单的黄区（YZ）。", "float", "BASE_UOM", True, "优化求解器", "solver_constraint", ["src/milp_solver.py", "src/strategy_eval.py"], math_sym="AOH_i", formula="FLOW: RZ_i + 0.5 * GZ_i; DISCRETE: Q_i^{res}", upstream=["derived.node_metrics.RZ", "derived.node_metrics.GZ"]),
        _f(o, "PEAK_OH", "峰值在手库存水位", "用于校验库区防爆仓与保质期不超龄的波峰水位", "对应刚收货入库时的最大在手数量。", "float", "BASE_UOM", True, "优化求解器", "solver_constraint", ["src/milp_solver.py", "src/strategy_eval.py"], math_sym="PEAK\\_OH_i", formula="FLOW: RZ_i + GZ_i; DISCRETE: Q_i^{res}", upstream=["derived.node_metrics.RZ", "derived.node_metrics.GZ"]),
    ]


def _build_output_fields() -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    # 1. out.table1_financial_efficiency (19 列)
    o = "out.table1_financial_efficiency"
    t1_specs = [
        ("情景", "评估战略情景", "A / B1 / B2", "string", "NONE", "", []),
        ("年营收_万元", "年化总营收", "活跃成品有效年交付量乘以单套售价（万元）", "float", "CNY_WAN", "\\sum 365 * FDU_k * unit_selling_price_k", ["derived.node_metrics.FDU", "aero.03a_fg_plan_and_economics.unit_selling_price"]),
        ("账面毛利_万元", "年化账面毛利", "活跃成品有效年交付量乘以单套毛利（万元）", "float", "CNY_WAN", "\\sum 365 * FDU_k * unit_gross_margin_k", ["derived.node_metrics.FDU", "aero.03a_fg_plan_and_economics.unit_gross_margin"]),
        ("激活缓冲点数", "激活缓冲点总数", "x_i == 1 的物料节点总数", "integer", "UNITS_COUNT", "\\sum_i x_i", ["derived.node_metrics.RZ"]),
        ("库存营运资金_万元", "全链路库存营运资金", "各设库节点稳态在手库存按直接材料单价折算的现金总额", "float", "CNY_WAN", "(\\sum_i AOH_i * direct_material_cost_i) / 10000", ["derived.node_metrics.AOH", "derived.node_metrics.direct_material_cost"]),
        ("每亿元营收占用资金_万元", "归一化资金效率", "剔除营收盘子差异后的核心可比效率标尺", "float", "CNY_WAN", "库存营运资金_万元 / (年营收_万元 / 10000)", ["out.table1_financial_efficiency.库存营运资金_万元", "out.table1_financial_efficiency.年营收_万元"]),
        ("库存周转天数_DIO", "全链路库存周转天数", "平均在手现金相对于成品年化直接材料流出的周转天数", "float", "CALENDAR_DAYS", "365 * total_aoh_cash_yuan / annual_fg_dm_outflow_yuan", ["derived.node_metrics.AOH", "derived.node_metrics.direct_material_cost"]),
        ("资金呆滞年费_万元", "年化资金与ECN呆滞成本", "包含 WACC 资金利息与改版呆滞贬值风险", "float", "CNY_WAN", "(\\sum_i AOH_i * h_base_yr_i) / 10000", ["derived.node_metrics.AOH", "derived.node_metrics.h_base_yr"]),
        ("超限复验与DPA增量_万元", "年化复验与批次DPA差额", "慢周转超限复验费用加上设库引起的高低频 DPA 抽检差额", "float", "CNY_WAN", "(annual_retest_yuan + annual_dpa_delta_yuan) / 10000", ["derived.node_metrics.retest_free_qty", "derived.node_metrics.dpa_delta_yr"]),
        ("管理门槛与库容外租_万元", "缓冲点运维与超容外租年费", "单个缓冲点管理门槛费叠加库区超容扩建年费", "float", "CNY_WAN", "(\\sum_i lambda_yr_i x_i + \\sum_z kappa_z s_z^{cap}) / 10000", ["aero.01_items_master.setup_mgmt_cost_yr", "aero.05_warehouse_zones.overflow_annual_cost_per_unit"]),
        ("隔离设备年折旧外协_万元", "B2隔离新增设备/外协年费", "仅情景 B2 计入的独立瓶颈设备年折旧与外协租赁费", "float", "CNY_WAN", "\\sum_r isolation_annual_capex_opex_B2_r", ["aero.06_ait_drum_resources.isolation_annual_capex_opex_B2"]),
        ("全口径年化供应链成本_万元", "全口径年化供应链总成本", "资金呆滞 + 复验DPA增量 + 运维外租 + B2隔离设备年费之和", "float", "CNY_WAN", "资金呆滞 + 超限复验与DPA + 管理门槛与库容 + 隔离设备", ["out.table1_financial_efficiency.资金呆滞年费_万元", "out.table1_financial_efficiency.超限复验与DPA增量_万元", "out.table1_financial_efficiency.管理门槛与库容外租_万元", "out.table1_financial_efficiency.隔离设备年折旧外协_万元"]),
        ("供应链成本占营收比_%", "供应链成本占年营收比", "衡量供应链对利润表的直接侵蚀率", "float", "PERCENT_0_100", "100 * 全口径年化供应链成本_万元 / 年营收_万元", ["out.table1_financial_efficiency.全口径年化供应链成本_万元", "out.table1_financial_efficiency.年营收_万元"]),
        ("交期违约诊断罚金_万元", "交期缺口软诊断罚金", "优化模型内部用于定位不可行交期的惩罚项（非真实现金支出）", "float", "CNY_WAN", "\\sum_k late_penalty_k * s_k^{late} / 10000", ["aero.03a_fg_plan_and_economics.late_penalty_per_day", "out.table4_delivery_diagnostics.优化超期诊断缺口_天"]),
        ("批产准时率_%", "商业星座批产样本外准时率", "2,000 次独立随机盲测中批产成品在 CTT 内交付的概率", "float", "PERCENT_0_100", "mean_{k in Batch}(P(u_k <= CTT_k)) * 100", ["aero.03a_fg_plan_and_economics.ctt_days"]),
        ("定制准时率_%", "高可靠定制样本外准时率", "2,000 次独立盲测中定制成品满足 CTT 的概率（情景 A 为空）", "float", "PERCENT_0_100", "mean_{k in Custom}(P(u_k <= CTT_k)) * 100", ["aero.03a_fg_plan_and_economics.ctt_days"]),
        ("平均假解耦率FDR_%", "缓冲区平均假解耦发生率", "未缓冲平行分支反超导致补货实际周期 > 设计DLT 的平均概率", "float", "PERCENT_0_100", "mean_{x_i=1} P(d_i^{(omega)} > d_hat_i) * 100", ["derived.node_metrics.design_dlt"]),
        ("基线平均准时率_%", "现行原材料备库基线准时率", "仅保留 is_current_buffered==1 节点时的交期准时率基线", "float", "PERCENT_0_100", "baseline ontime mean", ["aero.01_items_master.is_current_buffered"]),
        ("相对现状基线节现_万元", "相对现行基线净节现额", "基线营运资金减去优化营运资金（负值代表为拉高准时率净追加投资）", "float", "CNY_WAN", "baseline_cash_wan - 库存营运资金_万元", ["aero.01_items_master.is_current_buffered", "out.table1_financial_efficiency.库存营运资金_万元"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t1_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 2. out.table2_complexity_tax (4 列)
    o = "out.table2_complexity_tax"
    t2_specs = [
        ("维度", "复杂性税拆解指标项", "对比资金、年化成本、违约惩罚、TVAC排队、批产准时率与FDR", "string", "NONE", "", []),
        ("B1_混线并重", "情景 B1 实测数值", "批产与定制共用产线及 AIT 设备的表现", "float", "DIMENSIONLESS", "提取 B1 优化与 DES 指标", ["out.table1_financial_efficiency.库存营运资金_万元"]),
        ("B2_双模隔离", "情景 B2 实测数值", "物理与外协隔离后的表现", "float", "DIMENSIONLESS", "提取 B2 优化与 DES 指标", ["out.table1_financial_efficiency.库存营运资金_万元", "aero.06_ait_drum_resources.isolation_annual_capex_opex_B2"]),
        ("混线复杂度税_B1减B2", "混线额外付出的代价 (B1-B2)", "正数表示混线多花了钱/时间，准时率负数表示混线损失准时率", "float", "DIMENSIONLESS", "B1_混线并重 - B2_双模隔离", ["out.table2_complexity_tax.B1_混线并重", "out.table2_complexity_tax.B2_双模隔离"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t2_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 3. out.table3_custom_incremental_roi (8 列)
    o = "out.table3_custom_incremental_roi"
    t3_specs = [
        ("对比维度", "方案增量对比名称", "B1 vs A / B2 vs A", "string", "NONE", "", []),
        ("定制营收增量_万元", "引入定制带来的年营收增量", "情景 B 年营收减去情景 A 年营收", "float", "CNY_WAN", "Rev(B) - Rev(A)", ["out.table1_financial_efficiency.年营收_万元"]),
        ("定制账面毛利增量_万元", "定制业务账面毛利增量", "情景 B 账面毛利减去情景 A 账面毛利", "float", "CNY_WAN", "GM(B) - GM(A)", ["out.table1_financial_efficiency.账面毛利_万元"]),
        ("新增营运资金占用_万元", "定制导致的新增营运资金", "情景 B 库存资金减去情景 A 库存资金", "float", "CNY_WAN", "Cash(B) - Cash(A)", ["out.table1_financial_efficiency.库存营运资金_万元"]),
        ("全口径供应链增量成本_万元", "定制引发的供应链增量年费", "含新增呆滞、复验、运维、隔离年费全部增量", "float", "CNY_WAN", "TotalCost(B) - TotalCost(A)", ["out.table1_financial_efficiency.全口径年化供应链成本_万元"]),
        ("扣除供应链增量后净贡献_万元", "真实扣除供应链成本后的净贡献", "毛利增量减去供应链增量年费", "float", "CNY_WAN", "定制账面毛利增量 - 全口径供应链增量成本", ["out.table3_custom_incremental_roi.定制账面毛利增量_万元", "out.table3_custom_incremental_roi.全口径供应链增量成本_万元"]),
        ("含交付违约风险后净值_万元", "计入交付惩罚诊断后的净价值", "提示交期失约导致的隐性商业声誉或违约折损", "float", "CNY_WAN", "净贡献 - (LatePen(B) - LatePen(A))", ["out.table3_custom_incremental_roi.扣除供应链增量后净贡献_万元", "out.table1_financial_efficiency.交期违约诊断罚金_万元"]),
        ("定制保本临界毛利率_%", "覆盖供应链成本的最低临界毛利率", "低于此毛利率时引入定制业务反而亏损", "float", "PERCENT_0_100", "100 * 全口径供应链增量成本 / 定制营收增量", ["out.table3_custom_incremental_roi.全口径供应链增量成本_万元", "out.table3_custom_incremental_roi.定制营收增量_万元"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t3_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 4. out.table4_delivery_diagnostics (10 列)
    o = "out.table4_delivery_diagnostics"
    t4_specs = [
        ("情景", "战略情景代码", "A / B1 / B2", "string", "NONE", "", []),
        ("成品编码", "按单/按发射成品编码", "MTO/ETO 成品唯一编码", "string", "NONE", "", ["aero.03a_fg_plan_and_economics.item_id"]),
        ("成品名称", "成品中文名", "展示用", "string", "NONE", "", ["aero.01_items_master.item_name"]),
        ("业务轨道", "成品所属轨道", "BATCH_CONSTELLATION / CUSTOM_HIGH_REL", "string", "NONE", "", ["aero.03a_fg_plan_and_economics.business_track"]),
        ("CTT容忍天", "客户交期容忍时间", "输入表 3A CTT 基准", "float", "CALENDAR_DAYS", "", ["aero.03a_fg_plan_and_economics.ctt_days"]),
        ("样本外准时率_%", "2,000场景盲测准时达成率", "P(实际累计交期 <= CTT)", "float", "PERCENT_0_100", "mean(u_k <= CTT_k) * 100", ["aero.03a_fg_plan_and_economics.ctt_days", "derived.node_metrics.design_dlt"]),
        ("样本外均值天", "样本外实际平均交付周期", "所有测试场景均值", "float", "CALENDAR_DAYS", "mean(u_k^{(omega)})", ["aero.04a_leadtime_bimodal_params.mfg_or_sup_lt_p50"]),
        ("样本外P90天", "样本外 90 分位交付周期", "90% 情况下能在该天数内交货", "float", "CALENDAR_DAYS", "quantile_{0.90}(u_k^{(omega)})", ["aero.04a_leadtime_bimodal_params.mfg_or_sup_lt_p90"]),
        ("样本外CVaR天", "样本外尾部均值周期", "最差 (1-alpha) 尾部场景平均交付天数", "float", "CALENDAR_DAYS", "weighted_cvar(u_k, alpha_k)", ["aero.03a_fg_plan_and_economics.target_confidence_alpha"]),
        ("优化超期诊断缺口_天", "求解器报告的超期死结天数", "大于 0 表示即便全力设库仍超出 CTT 的天数", "float", "CALENDAR_DAYS", "s_k^{late}", ["aero.03a_fg_plan_and_economics.ctt_days"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t4_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 5. out.table4b_buffer_plan_detail (17 列)
    o = "out.table4b_buffer_plan_detail"
    t4b_specs = [
        ("情景", "战略情景代码", "A / B1 / B2", "string", "NONE", "", []),
        ("物料编码", "物料唯一编码", "对应表 1 主键", "string", "NONE", "", ["aero.01_items_master.item_id"]),
        ("物料名称", "物料中文名称", "对应表 1", "string", "NONE", "", ["aero.01_items_master.item_name"]),
        ("轨道", "自动分流所属轨道", "FLOW_FDU / DISCRETE_RESERVE / ZERO_STOCK_ETO", "string", "NONE", "", ["aero.01_items_master.regime_override"]),
        ("是否设库x", "解耦决策开关 (1/0)", "1=设立库存防波堤，0=透传不囤货", "boolean_01", "NONE", "MILP 0-1 最优决策变量 x_i", ["aero.01_items_master.is_eligible_buffer", "aero.01_items_master.design_freeze_status"]),
        ("必保原因", "强制设库触发原因", "如 DRUM_DRUM_TVAC 或 MANUAL_CRIT", "string", "NONE", "", ["aero.01_items_master.drum_resource_id", "aero.01_items_master.is_critical_buffer"]),
        ("聚合FDU", "聚合前瞻日均用量", "经 BOM 展开与兑现校准后的日均消耗", "float", "BASE_UOM_PER_DAY", "FDU_i", ["derived.node_metrics.FDU"]),
        ("池化CV", "跨品池化后变异系数", "越低代表共用平抑波动效果越明显", "float", "DIMENSIONLESS", "pooled_cv", ["derived.node_metrics.pooled_cv"]),
        ("映射VF", "DDMRP 变异性系数", "映射后的安全垫波动比例", "float", "RATIO_0_1", "mapped_vf", ["derived.node_metrics.mapped_vf"]),
        ("设计DLT_天", "设计解耦提前期", "经尾部 CVaR 核定的缓冲补货天数", "float", "CALENDAR_DAYS", "design_dlt", ["derived.node_metrics.design_dlt"]),
        ("TOR_红区", "红区报警水位 (TOR)", "缓冲安全底线数量", "float", "BASE_UOM", "RZ_i", ["derived.node_metrics.RZ"]),
        ("TOY_黄顶", "黄区顶水位 (TOY)", "红区 + 有效周期消耗黄区", "float", "BASE_UOM", "RZ_i + FDU_i * design_dlt", ["derived.node_metrics.RZ", "derived.node_metrics.FDU", "derived.node_metrics.design_dlt"]),
        ("TOG_绿顶", "绿区顶最高水位 (TOG)", "红区 + 黄区 + 绿区经济批量", "float", "BASE_UOM", "RZ_i + YZ_i + GZ_i", ["derived.node_metrics.RZ", "derived.node_metrics.GZ", "derived.node_metrics.FDU"]),
        ("离散储备量", "轨道2整数战略储备套数", "仅 DISCRETE_RESERVE 非零（不含固定 DPA 样本）", "integer", "BASE_UOM", "Q_i^{res}", ["aero.01_items_master.discrete_wave_protect_count", "derived.node_metrics.design_dlt"]),
        ("AOH现金_万元", "平均在手占用现金", "按直接材料现金折算的在手资金（万元）", "float", "CNY_WAN", "AOH_i * direct_material_cost_i / 10000", ["derived.node_metrics.AOH", "derived.node_metrics.direct_material_cost"]),
        ("假解耦FDR_%", "单节点假解耦发生率", "样本外测试中实际补货耗时超出设计 DLT 的频率", "float", "PERCENT_0_100", "mean(d_i^{(omega)} > design_dlt) * 100", ["derived.node_metrics.design_dlt"]),
        ("物理效期诊断", "MOQ 与保质期冲突提醒", "当最小批量覆盖天数超可用效期时提示降 MOQ", "string", "NONE", "", ["aero.01_items_master.moq", "aero.01_items_master.shelf_life_days"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t4b_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 6. out.table4c_warehouse_zones (8 列)
    o = "out.table4c_warehouse_zones"
    t4c_specs = [
        ("情景", "战略情景代码", "A / B1 / B2", "string", "NONE", "", []),
        ("库区编码", "库区编码", "关联表 5", "string", "NONE", "", ["aero.05_warehouse_zones.warehouse_zone_id"]),
        ("库区名称", "库区中文名称", "关联表 5", "string", "NONE", "", ["aero.05_warehouse_zones.warehouse_zone_name"]),
        ("容量单位", "库容计量单位", "PALLET / CABINET_SLOT 等", "string", "NONE", "", ["aero.05_warehouse_zones.capacity_uom"]),
        ("安全有效上限", "折算满仓率后有效容量", "total_capacity * max_utilization", "float", "STORAGE_UOM", "total_capacity * max_utilization", ["aero.05_warehouse_zones.total_capacity", "aero.05_warehouse_zones.max_utilization"]),
        ("峰值占用", "优化解占用的峰值容量", "各节点 unit_storage_cap * PEAK_OH 之和", "float", "STORAGE_UOM", "\\sum a_i^{cap} * PEAK\\_OH_i", ["aero.01_items_master.unit_storage_cap", "derived.node_metrics.PEAK_OH"]),
        ("利用率_%", "安全库容峰值利用率", "接近或高于 100% 表示瓶颈库区趋紧", "float", "PERCENT_0_100", "100 * 峰值占用 / 安全有效上限", ["out.table4c_warehouse_zones.峰值占用", "out.table4c_warehouse_zones.安全有效上限"]),
        ("超容缺口", "需扩容或外租缺口", "s_z^{cap}", "float", "STORAGE_UOM", "max(0, 峰值占用 - 安全有效上限)", ["out.table4c_warehouse_zones.峰值占用", "out.table4c_warehouse_zones.安全有效上限"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t4c_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 7. out.table5_black_swan_stress (7 列)
    o = "out.table5_black_swan_stress"
    t5_specs = [
        ("压测类型", "黑天鹅冲击名称", "黑天鹅 1 星座延期 vs 黑天鹅 2 交期翻倍叠加连续返工", "string", "NONE", "", []),
        ("评估对象", "受测战略情景", "情景 A / B1 / B2", "string", "NONE", "", []),
        ("批产准时率_常态%", "常态批产基准准时率", "未加极端冲击前表现", "float", "PERCENT_0_100", "", ["out.table1_financial_efficiency.批产准时率_%"]),
        ("批产准时率_压测%", "黑天鹅压测下批产准时率", "检验混线 B1 是否被拖垮、B2 是否免疫", "float", "PERCENT_0_100", "stress evaluation ontime rate", ["out.table1_financial_efficiency.批产准时率_%"]),
        ("定制准时率_常态%", "常态定制准时率", "情景 B1/B2 常态", "float", "PERCENT_0_100", "", ["out.table1_financial_efficiency.定制准时率_%"]),
        ("定制准时率_压测%", "压测下定制准时率", "宇航芯片翻倍叠加返工后", "float", "PERCENT_0_100", "stress evaluation custom ontime rate", ["out.table1_financial_efficiency.定制准时率_%"]),
        ("关键现金滞压或风险说明", "现金滞压额与风险定性结论", "给出滞压万元数及隔离免疫对比结论", "string", "NONE", "汇总星座延期滞压资金与额外呆滞损耗", ["out.table1_financial_efficiency.库存营运资金_万元"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in t5_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    # 8. out.pareto_frontier (7 列)
    o = "out.pareto_frontier"
    pf_specs = [
        ("缓冲点数上限K", "设定的最大缓冲点预算约束", "逐点扫描 K_max", "integer", "UNITS_COUNT", "", []),
        ("实际设库点数", "该预算下最优设库数", "sum(x_i)", "integer", "UNITS_COUNT", "\\sum_i x_i", ["derived.node_metrics.RZ"]),
        ("库存营运资金_万元", "对应方案营运资金", "万元", "float", "CNY_WAN", "sum(AOH_i * c_DM_i) / 10000", ["derived.node_metrics.AOH", "derived.node_metrics.direct_material_cost"]),
        ("直接年化持有费_万元", "年化持有与复验费", "万元/年", "float", "CNY_WAN", "(annual_holding + annual_retest) / 10000", ["derived.node_metrics.h_base_yr"]),
        ("平均交期超期缺口_天", "成品平均 CTT 缺口天数", "越低越好，验证多点协同压缩交期", "float", "CALENDAR_DAYS", "mean(s_k^{late})", ["out.table4_delivery_diagnostics.优化超期诊断缺口_天"]),
        ("批产准时率_%", "批产准时交付率", "400 场景帕累托验证均值", "float", "PERCENT_0_100", "", ["out.table1_financial_efficiency.批产准时率_%"]),
        ("定制准时率_%", "定制准时交付率", "400 场景帕累托验证均值", "float", "PERCENT_0_100", "", ["out.table1_financial_efficiency.定制准时率_%"]),
    ]
    for nm, cn, mean, dt, uc, fm, up in pf_specs:
        fields.append(_f(o, nm, cn, mean, mean, dt, uc, True, "系统自动输出", "report_audit", ["src/strategy_eval.py"], formula=fm, upstream=up))

    return fields


def _build_policy_params() -> list[dict[str, Any]]:
    """如实登记航天 23 项 + 通用 16 项策略参数。"""
    aero_defs = [
        ("time_calendar_basis", "统一时间日历口径", "控制全局天数口径（建议自然日）", "enum", "NONE", "enum.time_calendar_basis", None, None, "CALENDAR_DAYS", "preprocess_derived", ["src/schema.py"], []),
        ("fdu_calibration_mode", "FDU 前瞻校准口径", "选择纯前瞻、计划兑现校准或混合闭环模式", "enum", "NONE", "enum.fdu_calibration_mode", None, None, "GAMMA_CALIBRATED", "preprocess_derived", ["src/preprocess.py"], []),
        ("blended_forward_weight_theta", "混合模式未来计划权重", "仅 BLENDED 模式下未来滚动计划所占权重 (0~1)", "float", "RATIO_0_1", None, 0.0, 1.0, "0.70", "preprocess_derived", ["src/preprocess.py"], []),
        ("flow_min_horizon_qty_threshold", "流量轨最小视界数量门槛", "低于此视界有效总量时自动切换至离散储备轨", "float", "BASE_UOM", None, 1.0, 10000.0, "12", "preprocess_derived", ["src/preprocess.py"], []),
        ("wacc_annual_rate", "企业加权资金成本率 (WACC)", "用于折算存量库存的年度资金机会成本", "float", "RATIO_0_1", None, 0.0, 0.5, "0.08", "solver_constraint", ["src/preprocess.py", "src/strategy_eval.py"], []),
        ("default_lambda_yr_cost", "默认单点年化管理门槛费", "未在主数据单独指定时每个缓冲点默认运维门槛 (元/年)", "float", "CNY_YUAN", None, 0.0, None, "8000", "solver_constraint", ["src/schema.py", "src/preprocess.py"], ["default_lambda_cost"]),
        ("max_total_buffers_kmax", "全系统最大缓冲点数预算", "留空表示不限制总设点数；填正整数即加总预算约束", "integer", "UNITS_COUNT", None, 1.0, None, "", "solver_constraint", ["src/schema.py", "src/preprocess.py", "src/milp_solver.py"], []),
        ("default_alpha_batch", "商业批产默认尾部置信度", "核定批产缓冲设计 DLT 及批产 CTT 的 CVaR 置信度", "float", "RATIO_0_1", None, 0.5, 0.99, "0.90", "solver_constraint", ["src/schema.py", "src/milp_solver.py", "src/validator_des.py"], ["confidence_level_alpha"]),
        ("default_alpha_custom", "高可靠定制默认尾部置信度", "核定高可靠定制通道的更高 CVaR 置信水平", "float", "RATIO_0_1", None, 0.5, 0.99, "0.95", "solver_constraint", ["src/schema.py", "src/milp_solver.py", "src/validator_des.py"], []),
        ("ltf_mode", "LTF 计算模式", "固定分档 FIXED_TIER 或分段连续折线 SOS2_PIECEWISE", "enum", "NONE", "enum.ltf_mode", None, None, "FIXED_TIER", "solver_constraint", ["src/milp_solver.py"], []),
        ("ltf_short_val", "SHORT 类提前期系数", "短周期默认 DDMRP LTF", "float", "RATIO_0_1", None, 0.05, 1.0, "0.70", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("ltf_medium_val", "MEDIUM 类提前期系数", "中周期默认 DDMRP LTF", "float", "RATIO_0_1", None, 0.05, 1.0, "0.50", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("ltf_long_val", "LONG 类提前期系数", "长周期默认 DDMRP LTF", "float", "RATIO_0_1", None, 0.05, 1.0, "0.30", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("ltf_ultra_long_val", "ULTRA_LONG 宇航超长提前期系数", ">180天宇航超长周期专属 LTF", "float", "RATIO_0_1", None, 0.05, 1.0, "0.15", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("vf_low_val", "低波动变异性系数 VF", "LOW 综合波动等级对应安全垫比例", "float", "RATIO_0_1", None, 0.05, 1.5, "0.25", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("vf_medium_val", "中波动变异性系数 VF", "MEDIUM 综合波动等级对应安全垫比例", "float", "RATIO_0_1", None, 0.05, 1.5, "0.50", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("vf_high_val", "高波动变异性系数 VF", "HIGH 综合波动等级对应安全垫比例", "float", "RATIO_0_1", None, 0.05, 1.5, "0.75", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("cv_threshold_low", "需求 CV 低/中分档界限", "池化 CV <= 此值判为需求低波动", "float", "DIMENSIONLESS", None, 0.0, 2.0, "0.30", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("cv_threshold_high", "需求 CV 中/高分档界限", "池化 CV > 此值判为需求高波动", "float", "DIMENSIONLESS", None, 0.0, 5.0, "0.70", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("stress1_target_constellation", "黑天鹅1冲击主力星座编码", "在情景 A 滞压测试中遭发射延期的目标星座组码", "string", "NONE", None, None, None, "CONST_A", "des_param", ["src/schema.py", "src/strategy_eval.py"], []),
        ("stress1_constellation_delay_months", "黑天鹅1发射推迟月数", "主力星座发射窗口延后月数", "float", "MONTHS", None, 0.0, 24.0, "6", "des_param", ["src/schema.py", "src/strategy_eval.py"], []),
        ("stress2_radhard_lt_multiplier", "黑天鹅2宇航芯片交期倍增系数", "进口抗辐射器件交期突发延长倍数", "float", "DIMENSIONLESS", None, 1.0, 5.0, "2.0", "des_param", ["src/schema.py", "src/strategy_eval.py"], []),
        ("stress2_custom_tvac_extra_rework_days", "黑天鹅2定制热真空连返额外天数", "定制星热真空连续返工 2 次带来的额外延长天数", "float", "CALENDAR_DAYS", None, 0.0, 365.0, "60", "des_param", ["src/schema.py", "src/strategy_eval.py"], []),
    ]

    gen_defs = [
        ("time_calendar_basis", "统一时间日历口径", "自然日或工作日口径标记", "enum", "NONE", "enum.time_calendar_basis", None, None, "CALENDAR_DAYS", "preprocess_derived", ["src/schema.py"], []),
        ("confidence_level_alpha", "全局默认置信水平", "兼容映射到 default_alpha_batch", "float", "RATIO_0_1", None, 0.5, 0.99, "0.90", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], []),
        ("risk_measure_mode", "交期风险度量开关", "CVAR 尾部均值或 EXACT_VAR 机会约束", "enum", "NONE", "enum.risk_measure_mode", None, None, "CVAR", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], []),
        ("ltf_mode", "LTF 计算模式", "FIXED_TIER 或 SOS2_PIECEWISE", "enum", "NONE", "enum.ltf_mode", None, None, "FIXED_TIER", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], []),
        ("default_lambda_cost", "默认单点管理门槛费", "兼容映射到 default_lambda_yr_cost（元/年）", "float", "CNY_YUAN", None, 0.0, None, "5000", "solver_constraint", ["src/schema.py", "src/preprocess.py"], []),
        ("max_total_buffers_kmax", "系统最大缓冲点数预算", "留空不限；填整数则约束设库总数上限", "integer", "UNITS_COUNT", None, 1.0, None, "", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], []),
        ("default_mto_late_penalty", "MTO 交期超期软惩罚权重", "元/天·年", "float", "CNY_YUAN", None, 0.0, None, "1000000", "solver_constraint", ["src/schema.py", "src/milp_solver.py"], []),
        ("shelf_life_enforce_mode", "保质期校核水位开关", "⚠️ 预留参数：通用代码固定按 PEAK_OH 校验，未消费本键", "enum", "NONE", "enum.shelf_life_enforce_mode", None, None, "PEAK_OH", "reserved_unused", [], []),
        ("ltf_short_val", "SHORT 默认 LTF", "短周期提前期系数", "float", "RATIO_0_1", None, 0.05, 1.0, "0.70", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("ltf_medium_val", "MEDIUM 默认 LTF", "中周期提前期系数", "float", "RATIO_0_1", None, 0.05, 1.0, "0.50", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("ltf_long_val", "LONG 默认 LTF", "长周期提前期系数", "float", "RATIO_0_1", None, 0.05, 1.0, "0.30", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("vf_low_val", "LOW 默认 VF", "低波动变异性系数", "float", "RATIO_0_1", None, 0.05, 1.5, "0.25", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("vf_medium_val", "MEDIUM 默认 VF", "中波动变异性系数", "float", "RATIO_0_1", None, 0.05, 1.5, "0.50", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("vf_high_val", "HIGH 默认 VF", "高波动变异性系数", "float", "RATIO_0_1", None, 0.05, 1.5, "0.75", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("cv_threshold_low", "需求 CV 低分档阈值", "用于映射 VF", "float", "DIMENSIONLESS", None, 0.0, 2.0, "0.30", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
        ("cv_threshold_high", "需求 CV 高分档阈值", "用于映射 VF", "float", "DIMENSIONLESS", None, 0.0, 5.0, "0.70", "preprocess_derived", ["src/schema.py", "src/preprocess.py"], []),
    ]

    out: list[dict[str, Any]] = []
    for oid, scope, defs in [("aero.07_global_policy_and_stress", "aerospace", aero_defs), ("gen.07_global_policy_params", "generic", gen_defs)]:
        for key, cn, desc, dt, uc, er, mn, mx, dflt, role, cons, ali in defs:
            out.append({
                "id": f"{oid}.{key}",
                "object_id": oid,
                "param_key": key,
                "display_name_cn": cn,
                "business_meaning": desc,
                "detailed_explanation": desc,
                "data_type": dt,
                "unit_code": uc,
                "enum_ref": er,
                "min_value": mn,
                "max_value": mx,
                "default_value": dflt,
                "template_scope": scope,
                "implementation_role": role,
                "consumed_by": cons,
                "deprecated_aliases": ali,
                "status": "active",
                "version": "1.0.0",
                "updated_at": "",
            })
    return out


def build_initial_dictionary() -> dict[str, Any]:
    """构建完整权威数据字典结构并执行自检。"""
    ts = now_iso_cn()
    units = _build_units()
    enums = _build_enums()
    domains = _build_domains()
    objects = _build_objects()
    cross_rules = _build_cross_rules()

    unit_codes = {u["code"] for u in units}
    enum_ids = {e["id"] for e in enums}
    object_ids = {o["id"] for o in objects}

    sample_ex = _load_sample_examples()
    raw_fields = _build_aero_input_fields() + _build_generic_input_fields() + _build_derived_fields() + _build_output_fields()

    fields: list[dict[str, Any]] = []
    for rf in raw_fields:
        ex_key = (rf["object_id"], rf["field_name"])
        if ex_key in sample_ex and sample_ex[ex_key] != "":
            rf["example_value"] = sample_ex[ex_key]
        rf["updated_at"] = ts
        fields.append(validate_field_payload(rf, unit_codes, enum_ids, object_ids))

    policy_params: list[dict[str, Any]] = []
    for rp in _build_policy_params():
        rp["updated_at"] = ts
        policy_params.append(validate_policy_payload(rp, unit_codes, enum_ids, object_ids))

    return {
        "schema_version": 1,
        "dictionary_version": "1.0.0",
        "project_name": "DDMRP 战略库存定位与商业航天双战略评估",
        "updated_at": ts,
        "units": units,
        "enums": enums,
        "domains": domains,
        "objects": objects,
        "fields": fields,
        "policy_params": policy_params,
        "cross_rules": cross_rules,
    }


def seed_dictionary(schema_dir: str | Path = DEFAULT_SCHEMA_DIR, force: bool = False) -> dict[str, Any]:
    """幂等初始化权威 dictionary.json 与创世 changelog.jsonl。"""
    store = DictionaryStore(schema_dir)
    if store.dict_path.exists() and not force:
        return store.load_dictionary()

    data = build_initial_dictionary()
    store.save_dictionary_atomic(data)

    ts = data["updated_at"]
    compact = ts[:19].replace("-", "").replace(":", "").replace("T", "_")
    genesis_event = {
        "event_id": f"evt_{compact}_{uuid.uuid4().hex[:6]}",
        "batch_id": f"batch_genesis_{compact}",
        "timestamp": ts,
        "actor": "系统初始化 (dict_seed)",
        "change_reason": "从计算引擎源码及模板表头自动抽取生成初始权威数据字典",
        "change_type": "major",
        "action": "seed",
        "entity_type": "dictionary",
        "entity_id": "dictionary.root",
        "entity_label": "权威数据字典全量初始化",
        "version_before": None,
        "version_after": data["dictionary_version"],
        "impacts_code": False,
        "diff": {
            "objects_count": {"before": 0, "after": len(data["objects"])},
            "fields_count": {"before": 0, "after": len(data["fields"])},
            "policy_params_count": {"before": 0, "after": len(data["policy_params"])},
        },
    }
    store.schema_dir.mkdir(parents=True, exist_ok=True)
    store.changelog_path.write_text(json.dumps(genesis_event, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


if __name__ == "__main__":
    d = seed_dictionary(force=True)
    print(f"Seeded schema/dictionary.json: {len(d['objects'])} objects, {len(d['fields'])} fields, {len(d['policy_params'])} policy_params")
