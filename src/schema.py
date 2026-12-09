"""数据加载、强类型解析与合规红线校验模块（支持商业航天10表模板与通用基线9表模板）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd


@dataclass
class ItemSpec:
    """单个物料节点的完整主数据定义。"""

    item_id: str
    item_name: str
    item_type: str  # FG / INT / RAW
    business_track: str  # BATCH_CONSTELLATION / CUSTOM_HIGH_REL / SHARED_PLATFORM
    product_family: str
    quality_grade: str
    qualification_group: str
    fulfillment_mode: str  # MTS / MTO / ETO / NA
    uom: str
    is_eligible_buffer: bool
    design_freeze_status: str  # FROZEN / PENDING_ECN
    is_critical_buffer: bool
    is_single_source: bool
    export_control_flag: bool
    regime_override: str  # AUTO / FLOW_FDU / DISCRETE_RESERVE / ZERO_STOCK_ETO
    discrete_wave_protect_count: int
    discrete_reserve_qty_override: Optional[int]
    purchase_price: float
    unit_screening_var_cost: float
    external_var_cost: float
    obsolescence_risk_rate: float
    moq: float
    order_cycle_days: float
    fixed_dpa_sample_qty: int
    dpa_test_fee_per_lot: float
    nominal_lt_days: float
    lt_category: str  # SHORT / MEDIUM / LONG / ULTRA_LONG
    ltf_override: Optional[float]
    supply_variability_tier: str  # LOW / MEDIUM / HIGH
    setup_mgmt_cost_yr: Optional[float]
    warehouse_zone_id: Optional[str]
    unit_storage_cap: float
    expiry_action: str  # NONE / SCRAP / RETEST
    shelf_life_days: float
    min_remaining_shelf_life_days: float
    shelf_life_safety_ratio: float
    retest_cycle_days: float
    retest_cost_per_unit: float
    retest_lt_days: float
    max_date_code_years: float
    drum_resource_id: Optional[str]
    supplier_or_line_group: str
    is_current_buffered: bool
    notes: str = ""


@dataclass
class BomEdge:
    """BOM 有向边（子件 -> 父件）。"""

    parent_item_id: str
    child_item_id: str
    qty_per_parent: float
    scrap_rate: float
    screening_yield: float
    alt_item_group: str = ""
    lot_matching_rule: str = "ANY"
    bom_level_hint: Optional[int] = None

    @property
    def effective_ratio(self) -> float:
        """含工艺损耗与入厂筛选良率的有效毛单耗（不含批次固定 DPA 样本）。"""
        return self.qty_per_parent * (1.0 + self.scrap_rate) / self.screening_yield


@dataclass
class FgPlanSpec:
    """最终成品前瞻计划、交期承诺与单套财务经济性参数。"""

    item_id: str
    business_track: str
    horizon_days: float
    planned_horizon_qty: float
    wave_cycle_days: float
    typical_wave_qty: float
    plan_fulfillment_gamma: float
    past_adu_ref: float
    wave_error_std_qty: float
    eol_days_remaining: float
    ctt_days: float
    target_confidence_alpha: Optional[float]
    late_penalty_per_day: Optional[float]
    demand_corr_group: str
    unit_selling_price: float  # 万元/套
    unit_gross_margin: float  # 万元/套
    notes: str = ""


@dataclass
class MissionSpec:
    """未来发射任务 / 交付波次排期记录。"""

    mission_id: str
    item_id: str
    unit_purpose: str
    qty: float
    required_delivery_date: str
    launch_window_date: str
    constellation_or_customer: str
    is_locked_contract: bool


@dataclass
class LeadTimeParams:
    """四段提前期与双峰拒收/返工参数。"""

    item_id: str
    admin_license_lt_p50: float
    mfg_or_sup_lt_p50: float
    mfg_or_sup_lt_p90: float
    dpa_screening_lt_p50: float
    dist_type: str  # LOGNORMAL / GAMMA / TRIANGULAR
    batch_reject_or_rework_prob: float
    jump_extra_lt_min_days: float
    jump_extra_lt_max_days: float
    supplier_corr_rho: float
    notes: str = ""


@dataclass
class WarehouseZoneSpec:
    """特种受控库区库容定义。"""

    warehouse_zone_id: str
    warehouse_zone_name: str
    env_spec: str
    capacity_uom: str
    total_capacity: float
    max_utilization: float
    sizing_basis: str  # PEAK_OH / TOG / AOH
    overflow_annual_cost_per_unit: float
    notes: str = ""

    @property
    def effective_capacity(self) -> float:
        return self.total_capacity * self.max_utilization


@dataclass
class DrumResourceSpec:
    """AIT 瓶颈设备（Drum）参数与三情景产能配置。"""

    drum_resource_id: str
    drum_resource_name: str
    workshop: str
    protection_policy: str  # PROTECT_DIRECT_INPUTS / CAP_FEEDING_LT / PROTECT_OUTPUT
    max_feeding_lt_days: float
    booking_lead_days: float
    batch_capacity_units: int
    custom_capacity_units: int
    batch_run_days_mean: float
    batch_run_days_std: float
    batch_fpy: float
    custom_run_days_mean: float
    custom_run_days_std: float
    custom_fpy: float
    mixed_preempt_factor: float
    avail_days_per_year: float
    units_count_scen_A: float
    units_count_scen_B1: float
    units_count_scen_B2_batch: float
    units_count_scen_B2_custom: float
    isolation_annual_capex_opex_B2: float  # 万元/年
    notes: str = ""


@dataclass
class SupplyChainDataset:
    """完整解析并校验后的供应链数据集容器。"""

    items: dict[str, ItemSpec]
    bom_edges: list[BomEdge]
    fg_plans: dict[str, FgPlanSpec]
    missions: list[MissionSpec]
    corr_groups: list[str]
    corr_matrix: np.ndarray
    lt_params: dict[str, LeadTimeParams]
    warehouse_zones: dict[str, WarehouseZoneSpec]
    drum_resources: dict[str, DrumResourceSpec]
    policy: dict[str, Any]
    topo_order: list[str]
    rev_topo_order: list[str]
    children_map: dict[str, list[BomEdge]]
    parents_map: dict[str, list[BomEdge]]
    warnings: list[str] = field(default_factory=list)
    dataset_mode: str = "aerospace"  # aerospace / generic
    factor_loadings: Optional[np.ndarray] = None
    idio_std: Optional[np.ndarray] = None


def _opt_str(val: Any) -> Optional[str]:
    if pd.isna(val):
        return None
    s = str(val).strip()
    return s if s else None


def _str_or(val: Any, default: str = "") -> str:
    s = _opt_str(val)
    return s if s is not None else default


def _opt_float(val: Any) -> Optional[float]:
    if pd.isna(val) or str(val).strip() == "":
        return None
    return float(val)


def _opt_int(val: Any) -> Optional[int]:
    if pd.isna(val) or str(val).strip() == "":
        return None
    return int(round(float(val)))


def _float_or(val: Any, default: float = 0.0) -> float:
    f = _opt_float(val)
    return f if f is not None else default


def _int_or(val: Any, default: int = 0) -> int:
    i = _opt_int(val)
    return i if i is not None else default


def _bool_int(val: Any, default: bool = False) -> bool:
    if pd.isna(val) or str(val).strip() == "":
        return default
    return bool(int(round(float(val))))


def parse_policy_table(df: pd.DataFrame) -> dict[str, Any]:
    """解析表 7 全局策略参数表，保留原始类型与默认值。"""
    raw: dict[str, str] = {}
    for _, row in df.iterrows():
        k = _str_or(row["param_key"])
        v = _opt_str(row["param_value"])
        if k and v is not None:
            raw[k] = v

    def get_float(key: str, default: float) -> float:
        return float(raw[key]) if key in raw else default

    def get_opt_int(key: str) -> Optional[int]:
        return int(round(float(raw[key]))) if key in raw else None

    return {
        "time_calendar_basis": raw.get("time_calendar_basis", "CALENDAR_DAYS"),
        "fdu_calibration_mode": raw.get("fdu_calibration_mode", "GAMMA_CALIBRATED"),
        "blended_forward_weight_theta": get_float("blended_forward_weight_theta", 0.70),
        "flow_min_horizon_qty_threshold": get_float("flow_min_horizon_qty_threshold", 12.0),
        "wacc_annual_rate": get_float("wacc_annual_rate", 0.08),
        "default_lambda_yr_cost": get_float("default_lambda_yr_cost", raw.get("default_lambda_cost", 8000.0))
        if "default_lambda_yr_cost" in raw
        else get_float("default_lambda_cost", 8000.0),
        "max_total_buffers_kmax": get_opt_int("max_total_buffers_kmax"),
        "default_alpha_batch": get_float("default_alpha_batch", get_float("confidence_level_alpha", 0.90)),
        "default_alpha_custom": get_float("default_alpha_custom", 0.95),
        "risk_measure_mode": raw.get("risk_measure_mode", "CVAR"),
        "ltf_mode": raw.get("ltf_mode", "FIXED_TIER"),
        "ltf_short_val": get_float("ltf_short_val", 0.70),
        "ltf_medium_val": get_float("ltf_medium_val", 0.50),
        "ltf_long_val": get_float("ltf_long_val", 0.30),
        "ltf_ultra_long_val": get_float("ltf_ultra_long_val", 0.15),
        "vf_low_val": get_float("vf_low_val", 0.25),
        "vf_medium_val": get_float("vf_medium_val", 0.50),
        "vf_high_val": get_float("vf_high_val", 0.75),
        "cv_threshold_low": get_float("cv_threshold_low", 0.30),
        "cv_threshold_high": get_float("cv_threshold_high", 0.70),
        "fifo_retest_safe_ratio": get_float("fifo_retest_safe_ratio", 0.85),
        "default_mto_late_penalty": get_float("default_mto_late_penalty", 1_000_000.0),
        "default_sl_penalty": get_float("default_sl_penalty", 500_000_000.0),
        "default_drum_penalty": get_float("default_drum_penalty", 2_000_000.0),
        "stress1_target_constellation": raw.get("stress1_target_constellation", "CONST_A"),
        "stress1_constellation_delay_months": get_float("stress1_constellation_delay_months", 6.0),
        "stress2_radhard_lt_multiplier": get_float("stress2_radhard_lt_multiplier", 2.0),
        "stress2_custom_tvac_extra_rework_days": get_float("stress2_custom_tvac_extra_rework_days", 60.0),
    }


def nearest_psd_projection(matrix: np.ndarray, min_eig: float = 1e-8) -> tuple[np.ndarray, bool]:
    """对对称矩阵执行最近半正定特征值截断投影 U max(Lambda, 0) U^T。"""
    sym = 0.5 * (matrix + matrix.T)
    eigvals, eigvecs = np.linalg.eigh(sym)
    was_adjusted = bool(np.min(eigvals) < -1e-9)
    clipped = np.maximum(eigvals, min_eig if was_adjusted else 0.0)
    proj = (eigvecs * clipped) @ eigvecs.T
    proj = 0.5 * (proj + proj.T)
    return proj, was_adjusted


def _kahn_topological_sort(
    item_ids: set[str], edges: list[BomEdge]
) -> tuple[list[str], list[str], dict[str, list[BomEdge]], dict[str, list[BomEdge]]]:
    """构建 BOM DAG 并返回正向拓扑序（RAW -> FG）及逆拓扑序（FG -> RAW）。"""
    indeg: dict[str, int] = {iid: 0 for iid in item_ids}
    children_map: dict[str, list[BomEdge]] = {iid: [] for iid in item_ids}
    parents_map: dict[str, list[BomEdge]] = {iid: [] for iid in item_ids}

    for edge in edges:
        if edge.parent_item_id not in item_ids or edge.child_item_id not in item_ids:
            raise ValueError(f"BOM 边引用了未知物料编码: {edge.child_item_id} -> {edge.parent_item_id}")
        if edge.parent_item_id == edge.child_item_id:
            raise ValueError(f"BOM 存在自环: {edge.parent_item_id}")
        children_map[edge.parent_item_id].append(edge)
        parents_map[edge.child_item_id].append(edge)
        indeg[edge.parent_item_id] += 1

    queue = sorted([iid for iid, d in indeg.items() if d == 0])
    topo: list[str] = []
    while queue:
        u = queue.pop(0)
        topo.append(u)
        for edge in parents_map[u]:
            p = edge.parent_item_id
            indeg[p] -= 1
            if indeg[p] == 0:
                queue.append(p)

    if len(topo) != len(item_ids):
        cycle_nodes = sorted(item_ids - set(topo))
        raise ValueError(f"BOM 中检测到循环依赖（非 DAG），涉及物料: {cycle_nodes[:10]}")

    return topo, list(reversed(topo)), children_map, parents_map


def load_aerospace_dataset(data_dir: str | Path, run_dict_audit: bool = False) -> SupplyChainDataset:
    """加载并严格校验商业航天 10 表模板目录。"""
    base = Path(data_dir)
    warnings: list[str] = []
    if run_dict_audit:
        from src.dict_audit import audit_dataset_directory

        audit_rep = audit_dataset_directory(base, mode="aerospace")
        if not audit_rep.passed:
            err_lines = [f"[{e.rule_id}] {e.file_name} 第{e.row_number or '-'}行 {e.field_name}: {e.message}" for e in audit_rep.errors]
            raise ValueError("数据字典体检发现阻断错误:\n" + "\n".join(err_lines))
        warnings.extend([f"[体检提醒:{w.file_name}.{w.field_name}] {w.message}" for w in audit_rep.warnings])

    items_df = pd.read_csv(base / "01_items_master.csv")
    bom_df = pd.read_csv(base / "02_bom_edges.csv")
    fg_df = pd.read_csv(base / "03a_fg_plan_and_economics.csv")
    miss_path = base / "03b_mission_launch_schedule.csv"
    missions_df = pd.read_csv(miss_path) if miss_path.exists() else pd.DataFrame()
    corr_df = pd.read_csv(base / "03c_demand_correlation.csv")
    lt_df = pd.read_csv(base / "04a_leadtime_bimodal_params.csv")
    wh_df = pd.read_csv(base / "05_warehouse_zones.csv")
    drum_df = pd.read_csv(base / "06_ait_drum_resources.csv")
    policy_df = pd.read_csv(base / "07_global_policy_and_stress.csv")

    policy = parse_policy_table(policy_df)
    if policy["time_calendar_basis"] != "CALENDAR_DAYS":
        warnings.append(f"时间口径为 {policy['time_calendar_basis']}，请确认所有提前期与需求均已统一至该口径。")

    # 1. 解析库区与瓶颈资源
    wh_zones: dict[str, WarehouseZoneSpec] = {}
    for _, row in wh_df.iterrows():
        zid = _str_or(row["warehouse_zone_id"])
        if not zid:
            continue
        wh_zones[zid] = WarehouseZoneSpec(
            warehouse_zone_id=zid,
            warehouse_zone_name=_str_or(row["warehouse_zone_name"], zid),
            env_spec=_str_or(row.get("env_spec"), ""),
            capacity_uom=_str_or(row["capacity_uom"], "UNIT"),
            total_capacity=float(row["total_capacity"]),
            max_utilization=float(row["max_utilization"]),
            sizing_basis=_str_or(row.get("sizing_basis"), "PEAK_OH"),
            overflow_annual_cost_per_unit=float(row["overflow_annual_cost_per_unit"]),
            notes=_str_or(row.get("notes"), ""),
        )

    drums: dict[str, DrumResourceSpec] = {}
    for _, row in drum_df.iterrows():
        rid = _str_or(row["drum_resource_id"])
        if not rid:
            continue
        drums[rid] = DrumResourceSpec(
            drum_resource_id=rid,
            drum_resource_name=_str_or(row["drum_resource_name"], rid),
            workshop=_str_or(row.get("workshop"), ""),
            protection_policy=_str_or(row["protection_policy"], "PROTECT_DIRECT_INPUTS"),
            max_feeding_lt_days=_float_or(row.get("max_feeding_lt_days"), 0.0),
            booking_lead_days=_float_or(row.get("booking_lead_days"), 0.0),
            batch_capacity_units=max(1, _int_or(row.get("batch_capacity_units"), 1)),
            custom_capacity_units=max(1, _int_or(row.get("custom_capacity_units"), 1)),
            batch_run_days_mean=_float_or(row.get("batch_run_days_mean"), 1.0),
            batch_run_days_std=_float_or(row.get("batch_run_days_std"), 0.2),
            batch_fpy=min(1.0, max(0.05, _float_or(row.get("batch_fpy"), 0.95))),
            custom_run_days_mean=_float_or(row.get("custom_run_days_mean"), 1.0),
            custom_run_days_std=_float_or(row.get("custom_run_days_std"), 0.2),
            custom_fpy=min(1.0, max(0.05, _float_or(row.get("custom_fpy"), 0.80))),
            mixed_preempt_factor=max(1.0, _float_or(row.get("mixed_preempt_factor"), 1.0)),
            avail_days_per_year=max(1.0, _float_or(row.get("avail_days_per_year"), 300.0)),
            units_count_scen_A=_float_or(row.get("units_count_scen_A"), 1.0),
            units_count_scen_B1=_float_or(row.get("units_count_scen_B1"), 1.0),
            units_count_scen_B2_batch=_float_or(row.get("units_count_scen_B2_batch"), 1.0),
            units_count_scen_B2_custom=_float_or(row.get("units_count_scen_B2_custom"), 1.0),
            isolation_annual_capex_opex_B2=_float_or(row.get("isolation_annual_capex_opex_B2"), 0.0),
            notes=_str_or(row.get("notes"), ""),
        )

    # 2. 解析物料主数据
    items: dict[str, ItemSpec] = {}
    for _, row in items_df.iterrows():
        iid = _str_or(row["item_id"])
        if not iid:
            continue
        if iid in items:
            raise ValueError(f"物料主表存在重复 item_id: {iid}")
        wh_id = _opt_str(row.get("warehouse_zone_id"))
        if wh_id and wh_id not in wh_zones:
            raise ValueError(f"物料 {iid} 引用了未定义库区 {wh_id}")
        drum_id = _opt_str(row.get("drum_resource_id"))
        if drum_id and drum_id not in drums:
            raise ValueError(f"物料 {iid} 引用了未定义瓶颈设备 {drum_id}")

        dpa_qty = _int_or(row.get("fixed_dpa_sample_qty"), 0)
        moq = _float_or(row.get("moq"), 0.0)
        if dpa_qty > 0 and moq > 0 and moq <= dpa_qty:
            warnings.append(
                f"物料 {iid} 的 MOQ ({moq}) <= 固定 DPA 抽检件数 ({dpa_qty})，设库净可用批量为 0，请核实采购最小批量。"
            )

        items[iid] = ItemSpec(
            item_id=iid,
            item_name=_str_or(row.get("item_name"), iid),
            item_type=_str_or(row["item_type"]).upper(),
            business_track=_str_or(row.get("business_track"), "BATCH_CONSTELLATION").upper(),
            product_family=_str_or(row.get("product_family"), "DEFAULT"),
            quality_grade=_str_or(row.get("quality_grade"), "STD").upper(),
            qualification_group=_str_or(row.get("qualification_group"), iid),
            fulfillment_mode=_str_or(row.get("fulfillment_mode"), "NA").upper(),
            uom=_str_or(row.get("uom"), "PCS"),
            is_eligible_buffer=_bool_int(row.get("is_eligible_buffer"), True),
            design_freeze_status=_str_or(row.get("design_freeze_status"), "FROZEN").upper(),
            is_critical_buffer=_bool_int(row.get("is_critical_buffer"), False),
            is_single_source=_bool_int(row.get("is_single_source"), False),
            export_control_flag=_bool_int(row.get("export_control_flag"), False),
            regime_override=_str_or(row.get("regime_override"), "AUTO").upper(),
            discrete_wave_protect_count=max(1, _int_or(row.get("discrete_wave_protect_count"), 1)),
            discrete_reserve_qty_override=_opt_int(row.get("discrete_reserve_qty_override")),
            purchase_price=_float_or(row.get("purchase_price"), 0.0),
            unit_screening_var_cost=_float_or(row.get("unit_screening_var_cost"), 0.0),
            external_var_cost=_float_or(row.get("external_var_cost"), 0.0),
            obsolescence_risk_rate=_float_or(row.get("obsolescence_risk_rate"), 0.03),
            moq=moq,
            order_cycle_days=_float_or(row.get("order_cycle_days"), 0.0),
            fixed_dpa_sample_qty=dpa_qty,
            dpa_test_fee_per_lot=_float_or(row.get("dpa_test_fee_per_lot"), 0.0),
            nominal_lt_days=max(0.0, _float_or(row.get("nominal_lt_days"), 1.0)),
            lt_category=_str_or(row.get("lt_category"), "MEDIUM").upper(),
            ltf_override=_opt_float(row.get("ltf_override")),
            supply_variability_tier=_str_or(row.get("supply_variability_tier"), "MEDIUM").upper(),
            setup_mgmt_cost_yr=_opt_float(row.get("setup_mgmt_cost_yr")),
            warehouse_zone_id=wh_id,
            unit_storage_cap=_float_or(row.get("unit_storage_cap"), 0.0),
            expiry_action=_str_or(row.get("expiry_action"), "NONE").upper(),
            shelf_life_days=_float_or(row.get("shelf_life_days"), 9999.0),
            min_remaining_shelf_life_days=_float_or(row.get("min_remaining_shelf_life_days"), 0.0),
            shelf_life_safety_ratio=_float_or(row.get("shelf_life_safety_ratio"), 0.85),
            retest_cycle_days=_float_or(row.get("retest_cycle_days"), 0.0),
            retest_cost_per_unit=_float_or(row.get("retest_cost_per_unit"), 0.0),
            retest_lt_days=_float_or(row.get("retest_lt_days"), 0.0),
            max_date_code_years=_float_or(row.get("max_date_code_years"), 99.0),
            drum_resource_id=drum_id,
            supplier_or_line_group=_str_or(row.get("supplier_or_line_group"), f"GRP_{iid}"),
            is_current_buffered=_bool_int(row.get("is_current_buffered"), False),
            notes=_str_or(row.get("notes"), ""),
        )

        if items[iid].expiry_action == "SCRAP":
            usable = (items[iid].shelf_life_days - items[iid].min_remaining_shelf_life_days) * items[iid].shelf_life_safety_ratio
            if usable <= 0:
                raise ValueError(f"硬报废物料 {iid} 可用最大库龄 <= 0，请核对保质期与最低剩余效期。")

    # 3. 质量等级防火墙校验：禁止宇航级与 COTS 级共用同一 qualification_group
    qual_grades: dict[str, set[str]] = {}
    for spec in items.values():
        qual_grades.setdefault(spec.qualification_group, set()).add(spec.quality_grade)
    for grp, grades in qual_grades.items():
        if {"SPACE_RADHARD", "COTS_SCREENED"}.issubset(grades):
            raise ValueError(f"质量等级防火墙违规：认证组 {grp} 同时包含 SPACE_RADHARD 与 COTS_SCREENED！")

    # 4. 解析 BOM 并检查 DAG
    bom_edges: list[BomEdge] = []
    for _, row in bom_df.iterrows():
        qty = float(row["qty_per_parent"])
        scrap = _float_or(row.get("scrap_rate"), 0.0)
        yield_val = _float_or(row.get("screening_yield"), 1.0)
        if qty <= 0 or scrap < 0 or not (0 < yield_val <= 1.0):
            raise ValueError(f"BOM 边参数非法: {row['child_item_id']} -> {row['parent_item_id']}")
        bom_edges.append(
            BomEdge(
                parent_item_id=_str_or(row["parent_item_id"]),
                child_item_id=_str_or(row["child_item_id"]),
                qty_per_parent=qty,
                scrap_rate=scrap,
                screening_yield=yield_val,
                alt_item_group=_str_or(row.get("alt_item_group"), ""),
                lot_matching_rule=_str_or(row.get("lot_matching_rule"), "ANY"),
                bom_level_hint=_opt_int(row.get("bom_level_hint")),
            )
        )

    item_ids = set(items.keys())
    topo_order, rev_topo_order, children_map, parents_map = _kahn_topological_sort(item_ids, bom_edges)

    # 5. 解析 FG 计划与经济性
    fg_items = {iid for iid, s in items.items() if s.item_type == "FG"}
    fg_plans: dict[str, FgPlanSpec] = {}
    for _, row in fg_df.iterrows():
        iid = _str_or(row["item_id"])
        if iid not in fg_items:
            raise ValueError(f"03a_fg_plan_and_economics.csv 中的 {iid} 不是 FG 成品！")
        fg_plans[iid] = FgPlanSpec(
            item_id=iid,
            business_track=_str_or(row.get("business_track"), items[iid].business_track).upper(),
            horizon_days=max(1.0, float(row["horizon_days"])),
            planned_horizon_qty=max(0.0, float(row["planned_horizon_qty"])),
            wave_cycle_days=max(1.0, _float_or(row.get("wave_cycle_days"), 30.0)),
            typical_wave_qty=max(0.0, _float_or(row.get("typical_wave_qty"), 1.0)),
            plan_fulfillment_gamma=min(1.5, max(0.05, _float_or(row.get("plan_fulfillment_gamma"), 1.0))),
            past_adu_ref=max(0.0, _float_or(row.get("past_adu_ref"), 0.0)),
            wave_error_std_qty=max(0.0, _float_or(row.get("wave_error_std_qty"), 0.0)),
            eol_days_remaining=_float_or(row.get("eol_days_remaining"), 9999.0),
            ctt_days=max(0.0, _float_or(row.get("ctt_days"), 0.0)),
            target_confidence_alpha=_opt_float(row.get("target_confidence_alpha")),
            late_penalty_per_day=_opt_float(row.get("late_penalty_per_day")),
            demand_corr_group=_str_or(row.get("demand_corr_group"), iid),
            unit_selling_price=max(0.0, _float_or(row.get("unit_selling_price"), 0.0)),
            unit_gross_margin=max(0.0, _float_or(row.get("unit_gross_margin"), 0.0)),
            notes=_str_or(row.get("notes"), ""),
        )
    if set(fg_plans.keys()) != fg_items:
        missing = sorted(fg_items - set(fg_plans.keys()))
        raise ValueError(f"部分 FG 成品缺少前瞻计划配置: {missing}")

    # 6. 解析发射任务表
    missions: list[MissionSpec] = []
    if not missions_df.empty:
        for _, row in missions_df.iterrows():
            iid = _str_or(row["item_id"])
            if iid not in fg_items:
                raise ValueError(f"03b_mission_launch_schedule.csv 引用非 FG 编码: {iid}")
            missions.append(
                MissionSpec(
                    mission_id=_str_or(row["mission_id"]),
                    item_id=iid,
                    unit_purpose=_str_or(row.get("unit_purpose"), "FM"),
                    qty=float(row["qty"]),
                    required_delivery_date=_str_or(row["required_delivery_date"]),
                    launch_window_date=_str_or(row["launch_window_date"]),
                    constellation_or_customer=_str_or(row.get("constellation_or_customer"), ""),
                    is_locked_contract=_bool_int(row.get("is_locked_contract"), True),
                )
            )

    # 7. 解析相关性矩阵并执行 PSD 检查与投影
    corr_groups = sorted({p.demand_corr_group for p in fg_plans.values()})
    g_idx = {g: idx for idx, g in enumerate(corr_groups)}
    n_g = len(corr_groups)
    corr_mat = np.eye(n_g, dtype=float)
    for _, row in corr_df.iterrows():
        ga = _str_or(row["corr_group_a"])
        gb = _str_or(row["corr_group_b"])
        rho = float(row["correlation_rho"])
        if ga in g_idx and gb in g_idx:
            ia, ib = g_idx[ga], g_idx[gb]
            corr_mat[ia, ib] = rho
            corr_mat[ib, ia] = rho
    np.fill_diagonal(corr_mat, 1.0)
    corr_mat_proj, was_adj = nearest_psd_projection(corr_mat, min_eig=1e-6)
    if was_adj:
        d = np.sqrt(np.maximum(np.diag(corr_mat_proj), 1e-12))
        corr_mat_proj = corr_mat_proj / np.outer(d, d)
        np.fill_diagonal(corr_mat_proj, 1.0)
        warnings.append("需求相关性矩阵存在负特征值，已自动执行最近半正定（PSD）投影校正。")

    # 8. 解析提前期双峰参数
    lt_params: dict[str, LeadTimeParams] = {}
    for _, row in lt_df.iterrows():
        iid = _str_or(row["item_id"])
        if iid not in items:
            continue
        lt_params[iid] = LeadTimeParams(
            item_id=iid,
            admin_license_lt_p50=max(0.0, _float_or(row.get("admin_license_lt_p50"), 0.0)),
            mfg_or_sup_lt_p50=max(0.1, _float_or(row.get("mfg_or_sup_lt_p50"), items[iid].nominal_lt_days)),
            mfg_or_sup_lt_p90=max(0.1, _float_or(row.get("mfg_or_sup_lt_p90"), items[iid].nominal_lt_days * 1.3)),
            dpa_screening_lt_p50=max(0.0, _float_or(row.get("dpa_screening_lt_p50"), 0.0)),
            dist_type=_str_or(row.get("dist_type"), "LOGNORMAL").upper(),
            batch_reject_or_rework_prob=min(0.95, max(0.0, _float_or(row.get("batch_reject_or_rework_prob"), 0.0))),
            jump_extra_lt_min_days=max(0.0, _float_or(row.get("jump_extra_lt_min_days"), 0.0)),
            jump_extra_lt_max_days=max(0.0, _float_or(row.get("jump_extra_lt_max_days"), 0.0)),
            supplier_corr_rho=min(0.99, max(0.0, _float_or(row.get("supplier_corr_rho"), 0.4))),
            notes=_str_or(row.get("notes"), ""),
        )
    missing_lt = sorted(item_ids - set(lt_params.keys()))
    if missing_lt:
        raise ValueError(f"04a_leadtime_bimodal_params.csv 缺少物料提前期参数: {missing_lt}")

    return SupplyChainDataset(
        items=items,
        bom_edges=bom_edges,
        fg_plans=fg_plans,
        missions=missions,
        corr_groups=corr_groups,
        corr_matrix=corr_mat_proj,
        lt_params=lt_params,
        warehouse_zones=wh_zones,
        drum_resources=drums,
        policy=policy,
        topo_order=topo_order,
        rev_topo_order=rev_topo_order,
        children_map=children_map,
        parents_map=parents_map,
        warnings=warnings,
        dataset_mode="aerospace",
    )


def load_generic_dataset(data_dir: str | Path, run_dict_audit: bool = False) -> SupplyChainDataset:
    """将通用制造 9 表模板（assets/data_templates）适配为统一 SupplyChainDataset。"""
    base = Path(data_dir)
    warnings: list[str] = []
    if run_dict_audit:
        from src.dict_audit import audit_dataset_directory

        audit_rep = audit_dataset_directory(base, mode="generic")
        if not audit_rep.passed:
            err_lines = [f"[{e.rule_id}] {e.file_name} 第{e.row_number or '-'}行 {e.field_name}: {e.message}" for e in audit_rep.errors]
            raise ValueError("数据字典体检发现阻断错误:\n" + "\n".join(err_lines))
        warnings.extend([f"[体检提醒:{w.file_name}.{w.field_name}] {w.message}" for w in audit_rep.warnings])

    items_df = pd.read_csv(base / "01_items_master.csv")
    bom_df = pd.read_csv(base / "02_bom_edges.csv")
    dem_sum_df = pd.read_csv(base / "03a_fg_demand_summary.csv")
    dem_hist_path = base / "03b_fg_demand_history.csv"
    dem_hist_df = pd.read_csv(dem_hist_path) if dem_hist_path.exists() else pd.DataFrame()
    lt_param_df = pd.read_csv(base / "04b_leadtime_params.csv")
    wh_df = pd.read_csv(base / "05_warehouse_zones.csv")
    drum_df = pd.read_csv(base / "06_drum_resources.csv")
    policy_df = pd.read_csv(base / "07_global_policy_params.csv")

    policy = parse_policy_table(policy_df)

    wh_zones: dict[str, WarehouseZoneSpec] = {}
    for _, row in wh_df.iterrows():
        zid = _str_or(row["warehouse_zone_id"])
        if zid:
            wh_zones[zid] = WarehouseZoneSpec(
                warehouse_zone_id=zid,
                warehouse_zone_name=_str_or(row["warehouse_zone_name"], zid),
                env_spec="STD",
                capacity_uom=_str_or(row["capacity_uom"], "PALLET"),
                total_capacity=float(row["total_capacity"]),
                max_utilization=float(row["max_utilization"]),
                sizing_basis=_str_or(row.get("sizing_basis"), "PEAK_OH"),
                overflow_annual_cost_per_unit=float(row["overflow_cost_per_unit"]),
            )

    drums: dict[str, DrumResourceSpec] = {}
    for _, row in drum_df.iterrows():
        rid = _str_or(row["drum_resource_id"])
        if rid:
            drums[rid] = DrumResourceSpec(
                drum_resource_id=rid,
                drum_resource_name=_str_or(row["drum_resource_name"], rid),
                workshop=_str_or(row.get("workshop"), ""),
                protection_policy=_str_or(row["protection_policy"], "PROTECT_DIRECT_INPUTS"),
                max_feeding_lt_days=_float_or(row.get("max_feeding_lt_days"), 0.0),
                booking_lead_days=0.0,
                batch_capacity_units=1,
                custom_capacity_units=1,
                batch_run_days_mean=1.0,
                batch_run_days_std=0.1,
                batch_fpy=1.0,
                custom_run_days_mean=1.0,
                custom_run_days_std=0.1,
                custom_fpy=1.0,
                mixed_preempt_factor=1.0,
                avail_days_per_year=365.0,
                units_count_scen_A=1.0,
                units_count_scen_B1=1.0,
                units_count_scen_B2_batch=1.0,
                units_count_scen_B2_custom=1.0,
                isolation_annual_capex_opex_B2=0.0,
            )

    items: dict[str, ItemSpec] = {}
    for _, row in items_df.iterrows():
        iid = _str_or(row["item_id"])
        if not iid:
            continue
        sl = _float_or(row.get("shelf_life_days"), 9999.0)
        items[iid] = ItemSpec(
            item_id=iid,
            item_name=_str_or(row.get("item_name"), iid),
            item_type=_str_or(row["item_type"]).upper(),
            business_track="BATCH_CONSTELLATION",
            product_family=_str_or(row.get("product_family"), "DEFAULT"),
            quality_grade="STD",
            qualification_group="STD",
            fulfillment_mode=_str_or(row.get("fulfillment_mode"), "NA").upper(),
            uom=_str_or(row.get("uom"), "PCS"),
            is_eligible_buffer=_bool_int(row.get("is_eligible_buffer"), True),
            design_freeze_status="FROZEN",
            is_critical_buffer=_bool_int(row.get("is_critical_buffer"), False),
            is_single_source=False,
            export_control_flag=False,
            regime_override="ZERO_STOCK_ETO" if _str_or(row.get("fulfillment_mode"), "NA").upper() == "MTO" else "AUTO",
            discrete_wave_protect_count=1,
            discrete_reserve_qty_override=None,
            purchase_price=_float_or(row.get("purchase_price"), 0.0),
            unit_screening_var_cost=0.0,
            external_var_cost=_float_or(row.get("external_var_cost"), 0.0),
            obsolescence_risk_rate=0.02,
            moq=_float_or(row.get("moq"), 0.0),
            order_cycle_days=_float_or(row.get("order_cycle_days"), 0.0),
            fixed_dpa_sample_qty=0,
            dpa_test_fee_per_lot=0.0,
            nominal_lt_days=max(0.1, _float_or(row.get("nominal_lt_days"), 1.0)),
            lt_category=_str_or(row.get("lt_category"), "MEDIUM").upper(),
            ltf_override=_opt_float(row.get("ltf_override")),
            supply_variability_tier=_str_or(row.get("supply_variability_tier"), "MEDIUM").upper(),
            setup_mgmt_cost_yr=_opt_float(row.get("setup_mgmt_cost")),
            warehouse_zone_id=_opt_str(row.get("warehouse_zone_id")),
            unit_storage_cap=_float_or(row.get("unit_storage_cap"), 0.0),
            expiry_action="SCRAP" if sl < 9000 else "NONE",
            shelf_life_days=sl,
            min_remaining_shelf_life_days=_float_or(row.get("min_remaining_shelf_life_days"), 0.0),
            shelf_life_safety_ratio=_float_or(row.get("shelf_life_safety_ratio"), 0.85),
            retest_cycle_days=0.0,
            retest_cost_per_unit=0.0,
            retest_lt_days=0.0,
            max_date_code_years=99.0,
            drum_resource_id=_opt_str(row.get("drum_resource_id")),
            supplier_or_line_group=_str_or(row.get("supplier_or_line_group"), f"GRP_{iid}"),
            is_current_buffered=_bool_int(row.get("is_current_buffered"), False),
        )

    bom_edges = [
        BomEdge(
            parent_item_id=_str_or(r["parent_item_id"]),
            child_item_id=_str_or(r["child_item_id"]),
            qty_per_parent=float(r["qty_per_parent"]),
            scrap_rate=_float_or(r.get("scrap_rate"), 0.0),
            screening_yield=1.0,
        )
        for _, r in bom_df.iterrows()
    ]
    topo_order, rev_topo_order, children_map, parents_map = _kahn_topological_sort(set(items.keys()), bom_edges)

    fg_plans: dict[str, FgPlanSpec] = {}
    for _, r in dem_sum_df.iterrows():
        iid = _str_or(r["item_id"])
        adu = float(r["avg_daily_demand"])
        std_d = float(r["std_daily_demand"])
        fg_plans[iid] = FgPlanSpec(
            item_id=iid,
            business_track="BATCH_CONSTELLATION",
            horizon_days=365.0,
            planned_horizon_qty=adu * 365.0,
            wave_cycle_days=1.0,
            typical_wave_qty=0.0,  # 通用连续需求无脉冲波次下界
            plan_fulfillment_gamma=1.0,
            past_adu_ref=adu,
            wave_error_std_qty=std_d,
            eol_days_remaining=9999.0,
            ctt_days=_float_or(r.get("ctt_days"), 0.0),
            target_confidence_alpha=None,
            late_penalty_per_day=_opt_float(r.get("late_penalty_per_day")),
            demand_corr_group=_str_or(r.get("demand_corr_group"), iid),
            unit_selling_price=0.0,
            unit_gross_margin=0.0,
        )

    corr_groups = sorted({p.demand_corr_group for p in fg_plans.values()})
    corr_mat = np.eye(len(corr_groups), dtype=float)
    if not dem_hist_df.empty and len(corr_groups) > 1:
        piv = dem_hist_df.pivot_table(index="date", columns="item_id", values="demand_qty", fill_value=0.0)
        fg_list = sorted(fg_plans.keys())
        if set(fg_list).issubset(set(piv.columns)) and len(piv) >= 3:
            c_df = piv[fg_list].corr().fillna(0.0)
            g_idx = {fg_plans[k].demand_corr_group: idx for idx, k in enumerate(fg_list)}
            for k1 in fg_list:
                for k2 in fg_list:
                    corr_mat[g_idx[fg_plans[k1].demand_corr_group], g_idx[fg_plans[k2].demand_corr_group]] = float(
                        c_df.loc[k1, k2]
                    )
            np.fill_diagonal(corr_mat, 1.0)
            corr_mat, was_adj = nearest_psd_projection(corr_mat, min_eig=1e-6)
            if was_adj:
                warnings.append("由日度历史需求估算的相关性矩阵已完成最近 PSD 投影。")

    lt_params: dict[str, LeadTimeParams] = {}
    for _, r in lt_param_df.iterrows():
        iid = _str_or(r["item_id"])
        lt_params[iid] = LeadTimeParams(
            item_id=iid,
            admin_license_lt_p50=0.0,
            mfg_or_sup_lt_p50=float(r["lt_p50_days"]),
            mfg_or_sup_lt_p90=float(r["lt_p90_days"]),
            dpa_screening_lt_p50=0.0,
            dist_type=_str_or(r.get("dist_type"), "LOGNORMAL").upper(),
            batch_reject_or_rework_prob=0.0,
            jump_extra_lt_min_days=0.0,
            jump_extra_lt_max_days=0.0,
            supplier_corr_rho=0.4,
        )

    return SupplyChainDataset(
        items=items,
        bom_edges=bom_edges,
        fg_plans=fg_plans,
        missions=[],
        corr_groups=corr_groups,
        corr_matrix=corr_mat,
        lt_params=lt_params,
        warehouse_zones=wh_zones,
        drum_resources=drums,
        policy=policy,
        topo_order=topo_order,
        rev_topo_order=rev_topo_order,
        children_map=children_map,
        parents_map=parents_map,
        warnings=warnings,
        dataset_mode="generic",
    )
